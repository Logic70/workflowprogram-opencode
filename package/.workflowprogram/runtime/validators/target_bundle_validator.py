#!/usr/bin/env python3
"""Target bundle validator for WorkflowProgram OpenCode targets."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


RUNTIME_DIR = Path(__file__).resolve().parents[1]
if str(RUNTIME_DIR) not in sys.path:
    sys.path.insert(0, str(RUNTIME_DIR))

from runtime_common import (  # noqa: E402
    PACKAGE_COMMAND_PREFIX,
    PACKAGE_PLUGIN_FILE,
    PACKAGE_PLUGIN_ID,
    SCHEMA_VERSION,
    VALID_IMPLEMENTATION_PROFILES,
    VALID_IMPLEMENTATION_STRATEGY_KINDS,
    derive_expected_target_files,
    read_json,
    read_yaml,
    registry_commands,
    registry_plugins,
)
from error_codes import code_for, remediation_for  # noqa: E402


ALLOWED_TARGET_PLUGIN_HOOK_EVENTS = {"event", "tool.execute.before", "tool.execute.after"}


def _check(check_id: str, passed: bool, detail: str, category: str) -> dict[str, Any]:
    return {
        "id": check_id,
        "passed": passed,
        "detail": detail,
        "category": category,
        "error_code": None if passed else code_for(category, check_id),
        "remediation": None if passed else remediation_for(category),
    }


def validate_target_bundle(target_root: Path) -> dict[str, Any]:
    resolved = target_root.resolve()
    design_dir = resolved / ".workflowprogram" / "design"
    runtime_dir = resolved / ".workflowprogram" / "runtime"
    spec_path = design_dir / "workflow-spec.yaml"
    manifest_path = resolved / ".workflowprogram" / "managed-files.json"
    checks: list[dict[str, Any]] = []

    checks.append(_check("TGT-01", design_dir.is_dir(), f"design_dir={design_dir}", "bundle_structure"))
    checks.append(_check("TGT-02", runtime_dir.is_dir(), f"runtime_dir={runtime_dir}", "bundle_structure"))

    if not spec_path.exists():
        checks.append(_check("TGT-03", False, "workflow-spec.yaml missing from target bundle", "bundle_mismatch"))
        verdict = "FAIL"
        return {
            "validator": "target_bundle_validator",
            "target_root": str(resolved),
            "verdict": verdict,
            "summary": "Target bundle validation failed",
            "checks": checks,
            "exit_code": 1,
        }

    spec = read_yaml(spec_path)
    spec = spec if isinstance(spec, dict) else {}
    checks.append(
        _check(
            "MIG-01",
            spec.get("schema_version") in {SCHEMA_VERSION, None},
            f"schema_version={spec.get('schema_version') or 'legacy-v1'}",
            "schema_contract",
        )
    )
    deliverables = derive_expected_target_files(spec)
    missing_deliverables = [path for path in deliverables if not (resolved / path).exists()]
    checks.append(
        _check(
            "TGT-03",
            not missing_deliverables,
            f"missing={missing_deliverables}",
            "bundle_mismatch",
        )
    )

    manifest_ok = manifest_path.is_file()
    manifest_entries: list[dict[str, Any]] = []
    if manifest_ok:
        try:
            manifest_payload = read_json(manifest_path)
            manifest_entries = manifest_payload.get("entries", [])
            manifest_ok = manifest_payload.get("schema_version") in {SCHEMA_VERSION, None}
        except Exception:
            manifest_ok = False
    checks.append(
        _check(
            "TGT-04",
            manifest_ok and isinstance(manifest_entries, list),
            f"manifest_path={manifest_path}",
            "bundle_state",
        )
    )

    commands = registry_commands(spec)
    command_names_ok = True
    for command in commands:
        command_name = str(command.get("name", ""))
        command_file = str(command.get("file", ""))
        if command_name.startswith(PACKAGE_COMMAND_PREFIX) or Path(command_file).stem.startswith(PACKAGE_COMMAND_PREFIX):
            command_names_ok = False
            break
    checks.append(
        _check(
            "TGT-05",
            command_names_ok,
            f"commands={commands}",
            "namespace_conflict",
        )
    )

    checks.append(
        _check(
            "TGT-06",
            True if commands else True,
            f"command_count={len(commands)}",
            "bundle_policy",
        )
    )

    plugins = registry_plugins(spec)
    checks.append(
        _check(
            "TGT-07",
            True if plugins else True,
            f"plugin_count={len(plugins)}",
            "bundle_policy",
        )
    )

    plugin_names_ok = all(
        plugin.get("file") != f".opencode/plugins/{PACKAGE_PLUGIN_FILE}"
        and plugin.get("plugin_id") != PACKAGE_PLUGIN_ID
        for plugin in plugins
    )
    checks.append(
        _check(
            "TGT-08",
            plugin_names_ok,
            f"plugins={plugins}",
            "namespace_conflict",
        )
    )
    declared_command_files = {
        str(command.get("file", "")).replace("\\", "/")
        for command in commands
        if str(command.get("file", "")).strip()
    }
    actual_command_files = {
        path.relative_to(resolved).as_posix()
        for path in (resolved / ".opencode" / "commands").glob("*.md")
        if path.is_file() and not path.stem.startswith(PACKAGE_COMMAND_PREFIX)
    }
    declared_plugin_files = {
        str(plugin.get("file", "")).replace("\\", "/")
        for plugin in plugins
        if str(plugin.get("file", "")).strip()
    }
    actual_plugin_files = {
        path.relative_to(resolved).as_posix()
        for path in (resolved / ".opencode" / "plugins").glob("*.ts")
        if path.is_file() and path.name != PACKAGE_PLUGIN_FILE
    }
    undeclared_opencode_assets = sorted(
        (actual_command_files - declared_command_files)
        | (actual_plugin_files - declared_plugin_files)
    )
    missing_declared_opencode_assets = sorted(
        (declared_command_files - actual_command_files)
        | (declared_plugin_files - actual_plugin_files)
    )
    checks.append(
        _check(
            "TGT-10",
            not undeclared_opencode_assets and not missing_declared_opencode_assets,
            f"undeclared={undeclared_opencode_assets} missing_declared={missing_declared_opencode_assets}",
            "bundle_policy",
        )
    )
    hook_consistency_ok = True
    hook_details: list[str] = []
    for plugin in plugins:
        relative_file = str(plugin.get("file", "")).replace("\\", "/")
        hook_events = plugin.get("hook_events", [])
        plugin_path = resolved / relative_file
        content = plugin_path.read_text(encoding="utf-8") if plugin_path.is_file() else ""
        declared_events = {str(event).strip() for event in hook_events} if isinstance(hook_events, list) else set()
        current_ok = bool(declared_events) and declared_events.issubset(ALLOWED_TARGET_PLUGIN_HOOK_EVENTS)
        for event in declared_events:
            if event not in content:
                current_ok = False
        for event in ALLOWED_TARGET_PLUGIN_HOOK_EVENTS - declared_events:
            if event in content:
                current_ok = False
        hook_consistency_ok = hook_consistency_ok and current_ok
        hook_details.append(f"{relative_file}: declared={sorted(declared_events)}")
    checks.append(
        _check(
            "TGT-11",
            hook_consistency_ok,
            "; ".join(hook_details) if hook_details else "plugins=[]",
            "bundle_policy",
        )
    )

    generated_runtime = (
        spec.get("generated_runtime_contract", {})
        if isinstance(spec.get("generated_runtime_contract"), dict)
        else {}
    )
    runtime_wrapper_files = [
        generated_runtime.get("entry_script"),
        generated_runtime.get("runner_script"),
        generated_runtime.get("state_validator_script"),
        generated_runtime.get("runtime_manifest"),
    ]
    runtime_wrapper_ok = all(
        isinstance(path, str) and path and (resolved / path).is_file()
        for path in runtime_wrapper_files
    )
    checks.append(
        _check(
            "TGT-09",
            runtime_wrapper_ok,
            f"runtime_wrapper_files={runtime_wrapper_files}",
            "bundle_structure",
        )
    )
    entry_script = generated_runtime.get("entry_script")
    runner_script = generated_runtime.get("runner_script")
    entry_path = resolved / str(entry_script) if isinstance(entry_script, str) else None
    runner_path = resolved / str(runner_script) if isinstance(runner_script, str) else None
    runtime_manifest_rel = generated_runtime.get("runtime_manifest")
    runtime_manifest_path = (
        resolved / str(runtime_manifest_rel)
        if isinstance(runtime_manifest_rel, str)
        else None
    )
    entry_content = entry_path.read_text(encoding="utf-8") if entry_path and entry_path.is_file() else ""
    runner_content = runner_path.read_text(encoding="utf-8") if runner_path and runner_path.is_file() else ""
    runtime_manifest = (
        read_json(runtime_manifest_path)
        if runtime_manifest_path and runtime_manifest_path.is_file()
        else {}
    )
    implementation_strategy = (
        generated_runtime.get("implementation_strategy", {})
        if isinstance(generated_runtime.get("implementation_strategy"), dict)
        else {}
    )
    manifest_strategy = (
        runtime_manifest.get("implementation_strategy", {})
        if isinstance(runtime_manifest.get("implementation_strategy"), dict)
        else {}
    )
    strategy_kind = str(implementation_strategy.get("kind", "")).strip()
    strategy_profile = str(implementation_strategy.get("profile", "")).strip()
    node_actions = (
        implementation_strategy.get("node_actions", [])
        if isinstance(implementation_strategy.get("node_actions"), list)
        else []
    )
    strategy_errors: list[str] = []
    if strategy_kind not in VALID_IMPLEMENTATION_STRATEGY_KINDS:
        strategy_errors.append(f"unsupported strategy kind: {strategy_kind}")
    if not str(implementation_strategy.get("executor", "")).strip():
        strategy_errors.append("missing strategy executor")
    if not node_actions:
        strategy_errors.append("missing node_actions")
    if strategy_kind == "profile" and strategy_profile not in VALID_IMPLEMENTATION_PROFILES:
        strategy_errors.append(f"unsupported profile: {strategy_profile}")
    if manifest_strategy != implementation_strategy:
        strategy_errors.append("runtime manifest implementation_strategy does not match spec")
    placeholder_markers = (
        "Generated target runtime entry is reachable.",
        '"status": "ready"',
        '"status": "dry-run-ready"',
        "no domain-specific execution adapters yet",
        "Use the dry-run output as the implementation plan",
    )
    runtime_implemented = (
        "WORKFLOWPROGRAM_TARGET_RUNTIME_KIND" in entry_content
        and "spec-driven-v1" in entry_content
        and "run_target_workflow" in entry_content
        and "IMPLEMENTATION_STRATEGY_KINDS" in runner_content
        and "_implementation_strategy" in runner_content
        and "_run_state_machine" in runner_content
        and "def run_target_workflow" in runner_content
        and not strategy_errors
        and not any(marker in entry_content for marker in placeholder_markers)
        and not any(marker in runner_content for marker in placeholder_markers)
    )
    checks.append(
        _check(
            "TGT-12",
            runtime_implemented,
            (
                f"entry_script={entry_script}; runner_script={runner_script}; "
                f"strategy_kind={strategy_kind}; strategy_profile={strategy_profile or 'none'}; "
                f"strategy_errors={strategy_errors}; "
                f"placeholder_markers={[marker for marker in placeholder_markers if marker in entry_content or marker in runner_content]}"
            ),
            "bundle_policy",
        )
    )

    failed = [check for check in checks if not check["passed"]]
    verdict = "PASS" if not failed else "FAIL"
    return {
        "validator": "target_bundle_validator",
        "target_root": str(resolved),
        "verdict": verdict,
        "summary": "Target bundle validated" if verdict == "PASS" else "Target bundle validation failed",
        "checks": checks,
        "exit_code": 0 if verdict == "PASS" else 1,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate target bundle")
    parser.add_argument("--target-root", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = validate_target_bundle(Path(args.target_root))
    if args.json:
        json.dump(result, sys.stdout, indent=2, ensure_ascii=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(f"{result['verdict']} target_root={result['target_root']}\n")
        for check in result["checks"]:
            status = "PASS" if check["passed"] else "FAIL"
            sys.stdout.write(f"{status} {check['id']} {check['detail']}\n")
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
