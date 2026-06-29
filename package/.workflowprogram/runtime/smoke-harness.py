#!/usr/bin/env python3
"""Minimal end-to-end smoke harness for WorkflowProgram OpenCode package."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


MAX_CAPTURE_CHARS = 1000


def truncate_output(text: str, limit: int = MAX_CAPTURE_CHARS) -> tuple[str, bool, int]:
    length = len(text)
    if length <= limit:
        return text, False, length
    return text[:limit] + f"\n... <truncated {length - limit} chars>", True, length


def parse_result_summary(stdout: str) -> dict[str, object]:
    try:
        payload = json.loads(stdout)
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    summary: dict[str, object] = {}
    for key in ("validator", "intent", "provider", "verdict", "summary", "ready", "available"):
        if key in payload:
            summary[key] = payload[key]
    return summary


def run_cmd(cmd: list[str], *, timeout_seconds: int = 60) -> dict[str, object]:
    show_progress = os.environ.get("WORKFLOWPROGRAM_SMOKE_PROGRESS") == "1"
    if show_progress:
        print("+ " + " ".join(cmd), file=sys.stderr, flush=True)
    started_at = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        elapsed = time.time() - started_at
        if show_progress:
            print(f"= timeout ({elapsed:.2f}s)", file=sys.stderr, flush=True)
        stdout, stdout_truncated, stdout_length = truncate_output(str(exc.stdout or ""))
        stderr, stderr_truncated, stderr_length = truncate_output(str(exc.stderr or f"timed out after {timeout_seconds}s"))
        return {
            "command": cmd,
            "exit_code": 124,
            "stdout": stdout,
            "stderr": stderr,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
            "stdout_length": stdout_length,
            "stderr_length": stderr_length,
            "timeout_seconds": timeout_seconds,
        }
    elapsed = max(0.0, time.time() - started_at)
    if show_progress:
        print(f"= exit {proc.returncode} ({elapsed:.2f}s)", file=sys.stderr, flush=True)
    success_limit = 200 if proc.returncode == 0 else MAX_CAPTURE_CHARS
    stdout, stdout_truncated, stdout_length = truncate_output(proc.stdout, success_limit)
    stderr, stderr_truncated, stderr_length = truncate_output(proc.stderr, success_limit)
    result: dict[str, object] = {
        "command": cmd if proc.returncode != 0 else [cmd[0], cmd[1] if len(cmd) > 1 else ""],
        "exit_code": proc.returncode,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
        "stdout_length": stdout_length,
        "stderr_length": stderr_length,
        "parsed": parse_result_summary(proc.stdout),
    }
    if proc.returncode != 0:
        result["stdout"] = stdout
        result["stderr"] = stderr
    return result


def report_result(result: dict[str, object]) -> dict[str, object]:
    report: dict[str, object] = {
        "exit_code": result.get("exit_code"),
    }
    parsed = result.get("parsed")
    if isinstance(parsed, dict):
        report.update(parsed)
    if result.get("exit_code") not in {0, None}:
        report["stdout_length"] = result.get("stdout_length", 0)
        report["stderr_length"] = result.get("stderr_length", 0)
        report["command"] = result.get("command")
        report["stdout"] = result.get("stdout", "")
        report["stderr"] = result.get("stderr", "")
    return report


def iter_target_files(root: Path) -> list[str]:
    skip_dirs = {"__pycache__", ".pytest_cache", "node_modules", ".git", ".venv"}
    files: list[str] = []
    for current_root, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in skip_dirs]
        current = Path(current_root)
        for filename in filenames:
            path = current / filename
            if path.suffix == ".pyc":
                continue
            files.append(str(path.relative_to(root)))
    return sorted(files)


def main() -> int:
    parser = argparse.ArgumentParser(description="WorkflowProgram smoke harness")
    parser.add_argument("--package-root", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    package_root = Path(args.package_root).resolve()
    runtime_root = package_root / ".workflowprogram" / "runtime"
    runtime_entry = runtime_root / "workflow-entry.py"
    runtime_host = runtime_root / "runtime_host.py"
    host_integration_smoke = runtime_root / "host-integration-smoke.py"
    provider_judge_regression = runtime_root / "provider-judge-regression.py"
    package_validator = runtime_root / "validators" / "package_contract_validator.py"
    deploy_script = runtime_root / "package-deploy.py"
    python_executable = sys.executable or "python3"

    temp_parent = Path("/tmp") if Path("/tmp").is_dir() else None
    temp_dir = tempfile.mkdtemp(prefix="workflowprogram-smoke-", dir=str(temp_parent) if temp_parent else None)
    try:
        install_root = Path(temp_dir) / "project"
        install_root.mkdir(parents=True, exist_ok=True)
        bootstrap_global_root = Path(temp_dir) / "global-opencode"
        bootstrap_cache_root = Path(temp_dir) / "cache"
        bootstrap_project_root = Path(temp_dir) / "bootstrap-project"
        bootstrap_project_root.mkdir(parents=True, exist_ok=True)
        previous_env = {
            "OPENCODE_CONFIG_DIR": os.environ.get("OPENCODE_CONFIG_DIR"),
            "WORKFLOWPROGRAM_ALLOW_TEMPLATE_FALLBACK_FIXTURE": os.environ.get(
                "WORKFLOWPROGRAM_ALLOW_TEMPLATE_FALLBACK_FIXTURE"
            ),
            "WORKFLOWPROGRAM_DISABLE_NATIVE_HOST_SMOKE": os.environ.get("WORKFLOWPROGRAM_DISABLE_NATIVE_HOST_SMOKE"),
        }
        os.environ["OPENCODE_CONFIG_DIR"] = str(Path(temp_dir) / "opencode-config")
        os.environ["WORKFLOWPROGRAM_ALLOW_TEMPLATE_FALLBACK_FIXTURE"] = "1"
        os.environ["WORKFLOWPROGRAM_DISABLE_NATIVE_HOST_SMOKE"] = "1"

        package_result = run_cmd(
            [python_executable, str(package_validator), "--package-root", str(package_root), "--json"]
        )
        fixture_probe_result = run_cmd(
            [
                python_executable,
                str(runtime_host),
                "probe",
                "--provider",
                "fixture_host",
                "--json",
            ]
        )
        opencode_probe_result = run_cmd(
            [
                python_executable,
                str(runtime_host),
                "probe",
                "--provider",
                "opencode_native",
                "--json",
            ]
        )
        provider_judge_regression_result = run_cmd(
            [
                python_executable,
                str(provider_judge_regression),
                "--json",
            ]
        )
        install_result = run_cmd(
            [
                python_executable,
                str(deploy_script),
                "install",
                "--source-package-root",
                str(package_root),
                "--mode",
                "project-local",
                "--target-root",
                str(install_root),
                "--json",
            ]
        )
        status_result = run_cmd(
            [
                python_executable,
                str(deploy_script),
                "status",
                "--mode",
                "project-local",
                "--target-root",
                str(install_root),
                "--json",
            ]
        )
        reinstall_result = run_cmd(
            [
                python_executable,
                str(deploy_script),
                "install",
                "--source-package-root",
                str(package_root),
                "--mode",
                "project-local",
                "--target-root",
                str(install_root),
                "--json",
            ]
        )
        install_bootstrap_result = run_cmd(
            [
                python_executable,
                str(deploy_script),
                "install-bootstrap",
                "--source-package-root",
                str(package_root),
                "--target-root",
                str(bootstrap_global_root),
                "--cache-root",
                str(bootstrap_cache_root),
                "--version",
                "smoke",
                "--json",
            ]
        )
        bootstrap_status_result = run_cmd(
            [
                python_executable,
                str(deploy_script),
                "bootstrap-status",
                "--target-root",
                str(bootstrap_global_root),
                "--json",
            ]
        )
        bootstrap_runtime = bootstrap_global_root / ".workflowprogram" / "bootstrap" / "bootstrap-runtime.py"
        bootstrap_project_install_result = run_cmd(
            [
                python_executable,
                str(bootstrap_runtime),
                "--global-root",
                str(bootstrap_global_root),
                "install",
                "--target-root",
                str(bootstrap_project_root),
                "--json",
            ]
        )
        bootstrap_project_status_result = run_cmd(
            [
                python_executable,
                str(bootstrap_runtime),
                "--global-root",
                str(bootstrap_global_root),
                "status",
                "--target-root",
                str(bootstrap_project_root),
                "--json",
            ]
        )
        deployed_runtime_root = install_root / ".workflowprogram" / "package" / "runtime"
        deployed_runtime_entry = deployed_runtime_root / "workflow-entry.py"
        deployed_package_validator = deployed_runtime_root / "validators" / "package_contract_validator.py"
        deployed_package_result = run_cmd(
            [python_executable, str(deployed_package_validator), "--package-root", str(install_root), "--json"]
        )
        doctor_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_root / "doctor.py"),
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--json",
            ]
        )
        develop_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "develop",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "smoke target workflow --emit-target-command --emit-target-plugin",
                "--confirmed",
                "--allow-template-fallback",
                "--json",
            ]
        )
        preflight_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "preflight",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "smoke readiness check",
                "--json",
            ]
        )
        hotfix_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "hotfix",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "smoke hotfix update --emit-target-command --emit-target-plugin --confirmed",
                "--confirmed",
                "--json",
            ]
        )
        iterate_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "iterate",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "smoke iterate update --emit-target-command --emit-target-plugin --confirmed",
                "--confirmed",
                "--json",
            ]
        )
        audit_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "audit",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "smoke audit",
                "--json",
            ]
        )
        evolve_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "evolve",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "smoke evolve update --emit-target-command --emit-target-plugin --confirmed",
                "--confirmed",
                "--json",
            ]
        )
        orchestrate_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "orchestrate",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "please audit this workflow",
                "--json",
            ]
        )
        ship_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "ship",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--user-arguments",
                "smoke ship readiness",
                "--json",
            ]
        )
        validate_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_entry),
                "validate",
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--json",
            ]
        )
        host_integration_result = run_cmd(
            [
                python_executable,
                str(host_integration_smoke),
                "--package-root",
                str(install_root),
                "--target-root",
                str(install_root),
                "--timeout-seconds",
                "15",
                "--json",
            ]
        )
        target_host_result = run_cmd(
            [
                python_executable,
                str(deployed_runtime_root / "target-host-smoke.py"),
                "--target-root",
                str(install_root),
                "--timeout-seconds",
                "15",
                "--json",
            ]
        )

        target_files = iter_target_files(install_root)
        summary = {
            "package": report_result(package_result),
            "runtime_host_fixture_probe": report_result(fixture_probe_result),
            "runtime_host_opencode_probe": report_result(opencode_probe_result),
            "provider_judge_regression": report_result(provider_judge_regression_result),
            "install": report_result(install_result),
            "status": report_result(status_result),
            "reinstall": report_result(reinstall_result),
            "install_bootstrap": report_result(install_bootstrap_result),
            "bootstrap_status": report_result(bootstrap_status_result),
            "bootstrap_project_install": report_result(bootstrap_project_install_result),
            "bootstrap_project_status": report_result(bootstrap_project_status_result),
            "deployed_package": report_result(deployed_package_result),
            "doctor": report_result(doctor_result),
            "develop": report_result(develop_result),
            "preflight": report_result(preflight_result),
            "hotfix": report_result(hotfix_result),
            "iterate": report_result(iterate_result),
            "audit": report_result(audit_result),
            "evolve": report_result(evolve_result),
            "orchestrate": report_result(orchestrate_result),
            "ship": report_result(ship_result),
            "validate": report_result(validate_result),
            "host_integration": report_result(host_integration_result),
            "target_host": report_result(target_host_result),
            "target_root": str(install_root),
            "target_file_count": len(target_files),
            "target_files_sample": target_files[:8],
        }

        if args.json:
            print(json.dumps(summary, ensure_ascii=True, separators=(",", ":")))
        else:
            print(json.dumps(summary, indent=2, ensure_ascii=True))

        ok = (
            package_result["exit_code"] == 0
            and fixture_probe_result["exit_code"] == 0
            and provider_judge_regression_result["exit_code"] == 0
            and install_result["exit_code"] == 0
            and status_result["exit_code"] == 0
            and reinstall_result["exit_code"] == 0
            and install_bootstrap_result["exit_code"] == 0
            and bootstrap_status_result["exit_code"] == 0
            and bootstrap_project_install_result["exit_code"] == 0
            and bootstrap_project_status_result["exit_code"] == 0
            and deployed_package_result["exit_code"] == 0
            and doctor_result["exit_code"] == 0
            and develop_result["exit_code"] == 0
            and preflight_result["exit_code"] == 0
            and hotfix_result["exit_code"] == 0
            and iterate_result["exit_code"] == 0
            and audit_result["exit_code"] == 0
            and evolve_result["exit_code"] == 0
            and orchestrate_result["exit_code"] == 0
            and ship_result["exit_code"] == 0
            and validate_result["exit_code"] == 0
            and host_integration_result["exit_code"] == 0
            and target_host_result["exit_code"] == 0
        )
        return 0 if ok else 1
    finally:
        if "previous_env" in locals():
            for key, value in previous_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
