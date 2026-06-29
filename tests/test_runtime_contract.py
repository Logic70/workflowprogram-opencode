#!/usr/bin/env python3
"""Regression checks for runtime stage and package contract evidence."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "package"
RUNTIME_DIR = PACKAGE_ROOT / ".workflowprogram" / "runtime"
ENTRY = RUNTIME_DIR / "workflow-entry.py"
PACKAGE_DEPLOY = RUNTIME_DIR / "package-deploy.py"
PKG_VALIDATOR = RUNTIME_DIR / "validators" / "package_contract_validator.py"
TGT_VALIDATOR = RUNTIME_DIR / "validators" / "target_bundle_validator.py"
SPEC_VALIDATOR = RUNTIME_DIR / "validators" / "workflow_spec_validator.py"

if str(RUNTIME_DIR) not in sys.path:
    sys.path.insert(0, str(RUNTIME_DIR))

from runtime_common import (  # noqa: E402
    PRODUCT_INTENT_CONTRACT,
    contract_fingerprint,
    read_yaml,
    stage_sequence_for_intent,
    write_yaml,
)


def run_json(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None, expect_code: int = 0) -> dict[str, Any]:
    process_env = os.environ.copy()
    if env:
        process_env.update(env)
    completed = subprocess.run(command, cwd=str(cwd), text=True, capture_output=True, env=process_env)
    if completed.returncode != expect_code:
        raise AssertionError(
            f"expected exit {expect_code}, got {completed.returncode}\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}"
        )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"command did not return JSON: {exc}\n{completed.stdout}") from exc


def assert_intent_stage_contracts_are_explicit() -> None:
    representative = ("develop", "validate", "audit", "orchestrate")
    signatures: dict[str, tuple[tuple[str, str], ...]] = {}
    for intent, contract in PRODUCT_INTENT_CONTRACT.items():
        sequence = stage_sequence_for_intent(intent)
        if not sequence:
            raise AssertionError(f"{intent} missing stage_sequence")
        signature = tuple((stage.get("slot", ""), stage.get("id", "")) for stage in sequence)
        if len(signature) != len(set(signature)):
            raise AssertionError(f"{intent} has duplicate stage entries: {signature}")
        if any(not stage.get("purpose") for stage in sequence):
            raise AssertionError(f"{intent} has a stage without purpose: {sequence}")
        if signature != tuple((stage.get("slot", ""), stage.get("id", "")) for stage in contract["stage_sequence"]):
            raise AssertionError(f"{intent} helper does not match contract source")
        signatures[intent] = signature
    if len({signatures[intent] for intent in representative}) != len(representative):
        raise AssertionError(f"representative intents must not share one fixed stage sequence: {signatures}")


def assert_run_state_records_stage_contract() -> None:
    with tempfile.TemporaryDirectory(prefix="wp-stage-contract-") as tmp:
        target = Path(tmp)
        result = run_json(
            [
                sys.executable,
                str(ENTRY),
                "develop",
                "--package-root",
                str(PACKAGE_ROOT),
                "--target-root",
                str(target),
                "--user-arguments",
                "Design a file triage workflow --emit-target-command --command-name file-triage --complexity M",
                "--confirmed",
                "--allow-template-fallback",
                "--json",
            ],
            env={
                "OPENCODE_CONFIG_DIR": str(target / ".test-opencode-config"),
                "WORKFLOWPROGRAM_ALLOW_TEMPLATE_FALLBACK_FIXTURE": "1",
            },
        )
        if result["validation"]["verdict"] != "PASS":
            raise AssertionError(f"develop validation did not pass: {result}")
        run_root = Path(result["run_root"])
        stage_contract = json.loads((run_root / "outputs" / "stage-contract.json").read_text(encoding="utf-8"))
        if stage_contract.get("intent") != "develop":
            raise AssertionError(f"wrong stage contract intent: {stage_contract}")
        if stage_contract.get("stage_sequence") != stage_sequence_for_intent("develop"):
            raise AssertionError(f"stage contract sequence drifted: {stage_contract}")
        if stage_contract.get("contract_fingerprint") != contract_fingerprint():
            raise AssertionError(f"stage contract fingerprint drifted: {stage_contract}")
        run_state_checks = result["validation"]["layers"]["run_state"]["checks"]
        passed = {check["id"] for check in run_state_checks if check["passed"]}
        if "RUN-16" not in passed:
            raise AssertionError(f"run-state did not validate stage contract: {run_state_checks}")


def assert_project_local_package_root_is_normalized_and_progress_is_visible() -> None:
    with tempfile.TemporaryDirectory(prefix="wp-project-local-package-root-") as tmp:
        target = Path(tmp)
        install_result = run_json(
            [
                sys.executable,
                str(PACKAGE_DEPLOY),
                "install",
                "--mode",
                "project-local",
                "--source-package-root",
                str(PACKAGE_ROOT),
                "--target-root",
                str(target),
                "--json",
            ],
        )
        if install_result["verdict"] != "PASS":
            raise AssertionError(f"install did not pass: {install_result}")
        entry = target / ".workflowprogram" / "package" / "runtime" / "workflow-entry.py"
        wrong_package_root = target / ".workflowprogram" / "package"
        env = os.environ.copy()
        env.update(
            {
                "OPENCODE_CONFIG_DIR": str(target / ".test-opencode-config"),
                "WORKFLOWPROGRAM_ALLOW_TEMPLATE_FALLBACK_FIXTURE": "1",
            }
        )
        completed = subprocess.run(
            [
                sys.executable,
                str(entry),
                "develop",
                "--package-root",
                str(wrong_package_root),
                "--target-root",
                str(target),
                "--user-arguments",
                "Design a file triage workflow --emit-target-command --command-name file-triage --complexity M",
                "--confirmed",
                "--allow-template-fallback",
            ],
            cwd=str(target),
            text=True,
            capture_output=True,
            env=env,
        )
        if completed.returncode != 0:
            raise AssertionError(f"project-local develop failed\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}")
        if "[S1/6 clarify] PASS" not in completed.stdout or "[S5/6 validate] PASS" not in completed.stdout:
            raise AssertionError(f"stage progress was not visible:\n{completed.stdout}")
        match = re.search(r"run_root=([^\r\n]+)", completed.stdout)
        if not match:
            raise AssertionError(f"run_root was not printed:\n{completed.stdout}")
        run_root = Path(match.group(1).strip())
        context = json.loads((run_root / "context.json").read_text(encoding="utf-8"))
        if Path(context["package"]["package_root"]) != target:
            raise AssertionError(f"package root was not normalised to target root: {context['package']}")

        validation = run_json(
            [
                sys.executable,
                str(TGT_VALIDATOR),
                "--target-root",
                str(target),
                "--json",
            ],
        )
        passed = {check["id"] for check in validation["checks"] if check["passed"]}
        if "TGT-12" not in passed:
            raise AssertionError(f"spec-driven target runtime was not accepted: {validation}")

        target_entry = target / ".workflowprogram" / "runtime" / "workflow-entry.py"
        target_run = subprocess.run(
            [sys.executable, str(target_entry), "--target-root", str(target), "--json"],
            cwd=str(target),
            text=True,
            capture_output=True,
        )
        if target_run.returncode != 0:
            raise AssertionError(f"generated target runtime did not run\nSTDOUT:\n{target_run.stdout}\nSTDERR:\n{target_run.stderr}")
        target_payload = json.loads(target_run.stdout)
        if target_payload.get("runtime_kind") != "spec-driven-v1" or target_payload.get("verdict") != "PASS":
            raise AssertionError(f"generated target runtime did not produce a usable dry-run payload: {target_payload}")
        if target_payload.get("implementation_strategy", {}).get("kind") != "state_machine":
            raise AssertionError(f"generated target runtime did not expose state-machine strategy: {target_payload}")
        run_payload = run_json(
            [
                sys.executable,
                str(target_entry),
                "--target-root",
                str(target),
                "--mode",
                "run",
                "--json",
            ],
            cwd=target,
        )
        if run_payload.get("verdict") != "PASS" or run_payload.get("executed_node_count", 0) <= 0:
            raise AssertionError(f"generated state-machine runtime did not execute node actions: {run_payload}")
        runner_source = (target / ".workflowprogram" / "runtime" / "workflow-runner.py").read_text(encoding="utf-8")
        if "dry-run-ready" in runner_source or "def run_target_workflow" not in runner_source:
            raise AssertionError("generated target runner is still a dry-run stub")
        bad_spec = read_yaml(target / ".workflowprogram" / "design" / "workflow-spec.yaml")
        bad_spec["generated_runtime_contract"].pop("implementation_strategy", None)
        bad_spec_path = target / "missing-implementation-strategy.yaml"
        write_yaml(bad_spec_path, bad_spec)
        bad_spec_validation = run_json(
            [
                sys.executable,
                str(SPEC_VALIDATOR),
                "--spec",
                str(bad_spec_path),
                "--json",
            ],
            expect_code=1,
        )
        failed_spec_checks = {check["id"] for check in bad_spec_validation["checks"] if not check["passed"]}
        if "SPEC-06" not in failed_spec_checks or "SPEC-20" not in failed_spec_checks:
            raise AssertionError(f"missing implementation_strategy was not rejected: {bad_spec_validation}")

        placeholder_entry = target / ".workflowprogram" / "runtime" / "workflow-entry.py"
        placeholder_entry.write_text(
            "print('Generated target runtime entry is reachable.')\n",
            encoding="utf-8",
        )
        placeholder_validation = run_json(
            [
                sys.executable,
                str(TGT_VALIDATOR),
                "--target-root",
                str(target),
                "--json",
            ],
            expect_code=1,
        )
        failed = {check["id"] for check in placeholder_validation["checks"] if not check["passed"]}
        if "TGT-12" not in failed:
            raise AssertionError(f"placeholder target runtime was not rejected: {placeholder_validation}")


def assert_disk_cleanup_target_runtime_scans_and_executes_selection() -> None:
    with tempfile.TemporaryDirectory(prefix="wp-disk-cleanup-runtime-") as tmp:
        target = Path(tmp)
        install_result = run_json(
            [
                sys.executable,
                str(PACKAGE_DEPLOY),
                "install",
                "--mode",
                "project-local",
                "--source-package-root",
                str(PACKAGE_ROOT),
                "--target-root",
                str(target),
                "--json",
            ],
        )
        if install_result["verdict"] != "PASS":
            raise AssertionError(f"install did not pass: {install_result}")
        entry = target / ".workflowprogram" / "package" / "runtime" / "workflow-entry.py"
        env = {
            "OPENCODE_CONFIG_DIR": str(target / ".test-opencode-config"),
            "WORKFLOWPROGRAM_ALLOW_TEMPLATE_FALLBACK_FIXTURE": "1",
        }
        develop_result = run_json(
            [
                sys.executable,
                str(entry),
                "develop",
                "--package-root",
                str(target),
                "--target-root",
                str(target),
                "--user-arguments",
                "Create a disk cleanup workflow --emit-target-command --command-name disk-cleanup --complexity M",
                "--confirmed",
                "--allow-template-fallback",
                "--json",
            ],
            cwd=target,
            env=env,
        )
        if develop_result["exit_code"] != 0:
            raise AssertionError(f"disk cleanup develop did not pass: {develop_result}")
        validation = run_json(
            [
                sys.executable,
                str(TGT_VALIDATOR),
                "--target-root",
                str(target),
                "--json",
            ],
        )
        failed = [check for check in validation["checks"] if not check["passed"]]
        if failed:
            raise AssertionError(f"disk cleanup target bundle failed validation: {validation}")

        scan_root = target / "cleanup-targets"
        scan_root.mkdir()
        stale_tmp = scan_root / "stale.tmp"
        stale_log = scan_root / "stale.log"
        keep_file = scan_root / "keep.txt"
        stale_tmp.write_text("temporary", encoding="utf-8")
        stale_log.write_text("log", encoding="utf-8")
        keep_file.write_text("keep", encoding="utf-8")

        target_entry = target / ".workflowprogram" / "runtime" / "workflow-entry.py"
        scan_payload = run_json(
            [
                sys.executable,
                str(target_entry),
                "--target-root",
                str(target),
                "--mode",
                "scan",
                "--scan-root",
                str(scan_root),
                "--json",
            ],
            cwd=target,
        )
        if (
            scan_payload.get("verdict") != "PASS"
            or scan_payload.get("implementation_profile") != "disk_cleanup"
            or scan_payload.get("implementation_strategy", {}).get("kind") != "profile"
        ):
            raise AssertionError(f"disk cleanup scan did not use the real profile: {scan_payload}")
        candidates = json.loads(Path(scan_payload["scan_report"]).read_text(encoding="utf-8"))["candidates"]
        by_name = {Path(candidate["path"]).name: candidate for candidate in candidates}
        if "stale.tmp" not in by_name or "stale.log" not in by_name or "keep.txt" in by_name:
            raise AssertionError(f"scan candidates are wrong: {candidates}")

        selection_file = target / ".workflowprogram" / "cleanup-selection.json"
        selection_file.parent.mkdir(parents=True, exist_ok=True)
        selection_file.write_text(
            json.dumps({"selected_ids": [by_name["stale.tmp"]["id"]]}, ensure_ascii=True),
            encoding="utf-8",
        )
        execute_payload = run_json(
            [
                sys.executable,
                str(target_entry),
                "--target-root",
                str(target),
                "--mode",
                "execute",
                "--scan-root",
                str(scan_root),
                "--selection-file",
                str(selection_file),
                "--confirm-cleanup",
                "--json",
            ],
            cwd=target,
        )
        if execute_payload.get("verdict") != "PASS" or execute_payload.get("deleted_count") != 1:
            raise AssertionError(f"disk cleanup execute did not delete the selected candidate: {execute_payload}")
        if stale_tmp.exists() or not stale_log.exists() or not keep_file.exists():
            raise AssertionError("disk cleanup execution deleted the wrong files")


def assert_install_manifest_contract_drift_is_reported() -> None:
    with tempfile.TemporaryDirectory(prefix="wp-contract-drift-") as tmp:
        target = Path(tmp)
        install_result = run_json(
            [
                sys.executable,
                str(PACKAGE_DEPLOY),
                "install",
                "--mode",
                "project-local",
                "--source-package-root",
                str(PACKAGE_ROOT),
                "--target-root",
                str(target),
                "--json",
            ],
        )
        if install_result["verdict"] != "PASS":
            raise AssertionError(f"install did not pass: {install_result}")
        manifest_path = target / ".workflowprogram" / "package" / "install-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("contract_fingerprint") != contract_fingerprint():
            raise AssertionError(f"install manifest did not record current contract fingerprint: {manifest}")
        manifest["contract_fingerprint"] = "stale-contract"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        status = run_json(
            [
                sys.executable,
                str(PACKAGE_DEPLOY),
                "status",
                "--mode",
                "project-local",
                "--target-root",
                str(target),
                "--json",
            ],
        )
        if status["verdict"] != "WARN" or status.get("contract_drift") is not True:
            raise AssertionError(f"status did not report contract drift: {status}")

        validation = run_json(
            [
                sys.executable,
                str(PKG_VALIDATOR),
                "--package-root",
                str(target),
                "--json",
            ],
            expect_code=1,
        )
        failed = {check["id"] for check in validation["checks"] if not check["passed"]}
        if "PKG-14" not in failed:
            raise AssertionError(f"package validator did not fail stale contract fingerprint: {validation}")

        manifest.pop("contract_fingerprint", None)
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        missing_status = run_json(
            [
                sys.executable,
                str(PACKAGE_DEPLOY),
                "status",
                "--mode",
                "project-local",
                "--target-root",
                str(target),
                "--json",
            ],
        )
        if missing_status["verdict"] != "WARN" or missing_status.get("contract_drift") is not True:
            raise AssertionError(f"status did not report missing contract fingerprint: {missing_status}")

        missing_validation = run_json(
            [
                sys.executable,
                str(PKG_VALIDATOR),
                "--package-root",
                str(target),
                "--json",
            ],
            expect_code=1,
        )
        missing_failed = {check["id"] for check in missing_validation["checks"] if not check["passed"]}
        if "PKG-14" not in missing_failed:
            raise AssertionError(f"package validator did not fail missing contract fingerprint: {missing_validation}")


def main() -> int:
    assert_intent_stage_contracts_are_explicit()
    assert_run_state_records_stage_contract()
    assert_project_local_package_root_is_normalized_and_progress_is_visible()
    assert_disk_cleanup_target_runtime_scans_and_executes_selection()
    assert_install_manifest_contract_drift_is_reported()
    print("runtime contract regression checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
