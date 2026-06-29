#!/usr/bin/env python3
"""Run local CI checks for WorkflowProgram OpenCode."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def run(cmd: list[str], cwd: Path) -> int:
    print("+", " ".join(cmd))
    if len(cmd) > 1 and Path(str(cmd[1])).name == "smoke-harness.py":
        smoke_stdout = Path(tempfile.gettempdir()) / "workflowprogram-opencode-smoke.out"
        smoke_stderr = Path(tempfile.gettempdir()) / "workflowprogram-opencode-smoke.err"
        with smoke_stdout.open("w", encoding="utf-8") as out, smoke_stderr.open("w", encoding="utf-8") as err:
            code = subprocess.run(cmd, cwd=str(cwd), stdout=out, stderr=err).returncode
        if code != 0:
            print(smoke_stdout.read_text(encoding="utf-8", errors="replace")[-4000:])
            print(smoke_stderr.read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
        else:
            print(f"smoke output: {smoke_stdout}")
        return code
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)
    if proc.returncode != 0:
        print((proc.stdout or "")[-4000:])
        print((proc.stderr or "")[-4000:], file=sys.stderr)
        return proc.returncode
    output = (proc.stdout or "").strip()
    if output:
        try:
            payload = json.loads(output)
        except Exception:
            print(output[:300])
        else:
            summary = {
                key: payload[key]
                for key in ("validator", "action", "verdict", "summary", "exit_code", "output_root")
                if key in payload
            }
            print(summary or "ok")
    return proc.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Run WorkflowProgram OpenCode CI checks")
    parser.add_argument("--skip-smoke", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    python = sys.executable
    dist_root = Path(tempfile.gettempdir()) / "workflowprogram-opencode-ci-dist"
    commands = [
        [python, "-m", "py_compile", *[str(path) for path in sorted((root / "package" / ".workflowprogram" / "runtime").glob("*.py"))], *[str(path) for path in sorted((root / "package" / ".workflowprogram" / "runtime" / "validators").glob("*.py"))], "tools/build_package.py", "tools/ci_check.py"],
        [python, "package/.workflowprogram/runtime/validators/package_contract_validator.py", "--package-root", "package", "--json"],
        [python, "tests/test_design_flow_runtime.py"],
        [python, "tests/test_doctor_host_inventory.py"],
        [python, "tests/test_change_policy.py"],
        [python, "tests/test_runtime_contract.py"],
        [python, "tools/build_package.py", "--source-package-root", "package", "--output-root", str(dist_root), "--clean", "--json"],
        [python, str(dist_root / ".workflowprogram" / "runtime" / "validators" / "package_contract_validator.py"), "--package-root", str(dist_root), "--json"],
    ]
    if not args.skip_smoke:
        commands.append([python, "package/.workflowprogram/runtime/smoke-harness.py", "--package-root", "package", "--json"])
    for cmd in commands:
        code = run(cmd, root)
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
