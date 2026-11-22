# TMI Studio v0.6.0: terminal verification

Date: 2026-11-22 (IST).

## Implementation checked

- `tmi/tools/terminal.py` proposes PowerShell, CMD or Bash commands and classifies them as low, medium, high or blocked. A blocked command cannot be approved. Each command has a separate approval; automatic low-risk approval is limited to fixed whole commands when the explicit setting is enabled.
- The terminal manager records commands and redacted output, caps output, enforces a timeout, and kills a timed-out process tree. Pending proposals survive restart; an approval that was not run returns to pending after restart.
- `tmi/terminal_stream.py` streams stdout/stderr lines, strips ANSI sequences, redacts configured secrets, emits an exit event, and supports stop. Its command start now consumes approval atomically with the nonstreamed runner, preventing two concurrent requests from starting the same approved command.
- The Code workspace terminal proposal route supplies the selected workspace as the working directory. Generic terminal mode and generic tool routes need the same default policy; this is tracked separately by the API integration work.

## Tests actually run

| Command | Result | Scope |
| --- | --- | --- |
| `.venv\Scripts\python.exe -m pytest -q tests\test_desktop_control.py tests\test_terminal.py` | **63 passed, 1 skipped in 13.37 s** | Classification, approval, redaction, timeout, execution and concurrent approval consumption, plus desktop fake-backend tests. |
| `.venv\Scripts\python.exe -m pytest -q tests\test_terminal_stream.py` | **4 passed, 1 warning in 11.02 s** | Local FastAPI streaming route, output order/redaction, stop and blocked/unapproved refusal. Run outside the restricted loopback sandbox. |

The warning was a Starlette `TestClient`/`httpx` deprecation warning, not a test failure. These tests used local approved test commands and temporary data. They did not run owner project commands.

## Security boundary and limits

A selected `cwd` is **not** a filesystem sandbox. PowerShell and CMD can reference absolute paths, start other programs, or reach the network after the owner approves a command. The regex risk classifier is a warning aid, not a proof of safety. A hard workspace restriction requires an operating-system sandbox or a narrow non-shell command runner. Therefore terminal execution is **implemented and tested for approval mechanics, but not verified as workspace-confined**. Do not describe it as a secure unrestricted coding agent.
