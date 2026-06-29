#!/usr/bin/env python3
"""Regression checks for doctor host inventory degradation."""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "package"
RUNTIME_DIR = PACKAGE_ROOT / ".workflowprogram" / "runtime"
VALIDATORS_DIR = RUNTIME_DIR / "validators"
DOCTOR = RUNTIME_DIR / "doctor.py"


def load_doctor() -> ModuleType:
    for path in (str(RUNTIME_DIR), str(VALIDATORS_DIR)):
        if path not in sys.path:
            sys.path.insert(0, path)
    spec = importlib.util.spec_from_file_location("workflowprogram_doctor_test", DOCTOR)
    if spec is None or spec.loader is None:
        raise AssertionError(f"could not load doctor module from {DOCTOR}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assert_unreadable_global_config_is_reported() -> None:
    doctor = load_doctor()
    if not hasattr(doctor, "_safe_exists"):
        raise AssertionError("doctor must use _safe_exists before checking host inventory paths")

    with tempfile.TemporaryDirectory(prefix="wp-doctor-host-") as tmp:
        base = Path(tmp)
        target = base / "target"
        target.mkdir()
        blocked_root = base / "blocked-opencode"
        previous_config = os.environ.get("OPENCODE_CONFIG_DIR")
        original_safe_exists = doctor._safe_exists

        def fake_safe_exists(path: Path) -> tuple[bool, str | None]:
            if Path(path) == blocked_root:
                return False, "PermissionError: access denied"
            return original_safe_exists(path)

        os.environ["OPENCODE_CONFIG_DIR"] = str(blocked_root)
        doctor._safe_exists = fake_safe_exists
        try:
            result: dict[str, Any] = doctor.run_doctor(PACKAGE_ROOT, target)
        finally:
            doctor._safe_exists = original_safe_exists
            if previous_config is None:
                os.environ.pop("OPENCODE_CONFIG_DIR", None)
            else:
                os.environ["OPENCODE_CONFIG_DIR"] = previous_config

        sources = {source.get("kind"): source for source in result["host_inventory"]["sources"]}
        global_source = sources.get("global-opencode")
        if not global_source:
            raise AssertionError(f"global-opencode source missing from inventory: {sources}")
        if global_source.get("exists") is not False:
            raise AssertionError(f"unreadable global config should be treated as absent: {global_source}")
        if "PermissionError" not in str(global_source.get("access_error", "")):
            raise AssertionError(f"unreadable global config error was not reported: {global_source}")


def main() -> int:
    assert_unreadable_global_config_is_reported()
    print("doctor host inventory regression checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
