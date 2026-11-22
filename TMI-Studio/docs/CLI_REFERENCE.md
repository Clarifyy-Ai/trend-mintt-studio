# CLI reference

Run commands as `python -m tmi ...` or on Windows as `run_tmi.bat ...`. Running `run_tmi.bat` alone opens the GUI. Rendering uses the CPU `libx264` encoder.

- `doctor` checks Python, FFmpeg/ffprobe, Telugu font, mode, budget, and credential presence without printing secrets.
- `configure` writes the ignored local `.env`.
- `providers` shows configured endpoints and model identifiers. It does not test or call them.
- `estimate [topic] --format long|shorts|both --duration MINUTES` prints a provisional INR allowance and never spends.
- `list`, `status EP`, and `report EP` inspect persisted episodes.
- `episode create`, `episode run`, and `resume EP` manage the offline mock fixture.
- `episode run ... --dry-run` prints the proposed invocation and writes nothing.
- `approve EP STAGE` and `reject EP STAGE --reason TEXT` store auditable content decisions.
- `costs --episode EP` prints the ledger.
- `upload-private EP --approval ID` is the only upload alias; it hard-codes private visibility and remains separate from production.

`--until`, `--format`, and `--duration` are accepted for dry-run planning. The current executable fixture supports only `--until complete --format both --duration 10`; unsupported execution combinations stop before work begins. Live `--auto` is disabled until the manual live workflow passes acceptance. Neither limitation is silently ignored.
