"""Run the complete Windows suite with GUI tests in separate Tcl processes.

The uv-managed Windows Tcl/Tk runtime has intermittently crashed or failed to
load ttk when multiple GUI tests share the long-running pytest interpreter.
Each suite still runs real tests; only the interpreter lifetime is isolated.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GROUPS = (
    ("core", "--ignore=tests/test_settings_connect_flow.py",
        "--ignore=tests/test_local_commands_gui.py",
        "--ignore=tests/test_task_orchestrator_gui.py"),
    ("settings_gui", "tests/test_settings_connect_flow.py"),
    ("diagnostics_gui", "tests/test_local_commands_gui.py"),
    ("orchestrator_gui", "tests/test_task_orchestrator_gui.py"),
)


def main() -> int:
    for group in GROUPS:
        label, *selection = group
        print(f"\n=== {label} ===", flush=True)
        command = [sys.executable, "-m", "pytest", *selection,
                   "--basetemp", str(ROOT / f".pytest-windows-{label}")]
        result = subprocess.run(command, cwd=ROOT, check=False)
        if result.returncode:
            print(f"{label} failed with exit code {result.returncode}", flush=True)
            return result.returncode
    print("All Windows test groups passed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
