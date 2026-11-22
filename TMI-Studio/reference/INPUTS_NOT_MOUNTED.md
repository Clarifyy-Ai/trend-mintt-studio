# Historical input inventory from the first build

These files were unavailable to the first build environment. The current Windows
workspace now includes the owner documents, reference outputs, scripts, and logos
under `reference/` and `brand/`. See `docs/IMPLEMENTATION_STATUS.md` for the
current implementation state.

The task named these files. They were not mounted under `/workspace/uploads` or anywhere else that could be read:

- `TMI_STUDIO_SPEC.md`
- `PRODUCTION_PROTOCOL.md`
- `MASTER_SYSTEM.md`
- `ep001_reference_pipeline.tgz`
- `ep001_scenes.json`
- `ep001_script_excerpt.md`
- `ep001_qc_report.md`
- `TMi_logo_white_transparent.png`
- `TMi_logo_original.png`

Because of that:

- The folder layout is the one in `docs/ARCHITECTURE.md`, not a copy of an unread spec tree.
- The 20 checks in `tmi/acceptance.py` are the checks this build actually runs. They follow the task (10–12 minute 16:9 film, 5–6 vertical shorts, thumbnails, metadata, QC, cost ledger, approval, budget, private-only YouTube, chat that does not wait on render). They are not a transcription of the missing spec.
- FFmpeg assembly, Telugu text, the mix, shorts, and thumbnails are implemented in `tmi/render.py`. They are not a line port of the Episode 001 scripts.
- Episode 001 was not available as a numeric benchmark. The mock film is an unverified Jagannath Temple template, not a recreation of that episode's script or QC report.
