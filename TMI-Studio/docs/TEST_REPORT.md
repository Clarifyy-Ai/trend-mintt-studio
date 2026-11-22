# Trend Mintt Studio 0.4.13 test report

## 0.4.13 validation

Date: 2026-11-22. The universal local input/output/inspection addition passed
its focused tests. The full Windows run was split because the combined process
hit a Tkinter `0xc0000008` invalid-handle crash at 91%, in
`test_settings_connect_flow.py`. That test passed separately. The other **135
tests passed** together in 370.14 seconds with FFmpeg available. The combined
crash is a remaining test harness stability issue; it is not evidence that the
connection screen failed its assertion. The new tests cover actual format and
hash checks, output contract/QC gates, task state/dependency persistence, and a
background inspection job. No paid provider call or upload was made.

PyInstaller 6.16.0 built the 0.4.13 Windows onedir package under the existing
Desktop executable name. The build and installed Desktop copy each launched
with an isolated copy of the owner database, remained running for the smoke
window, and wrote no startup error log. The installed executable SHA-256 matched
the build and the owner's existing `.env` SHA-256 remained unchanged. This is a
launch and migration smoke test, not an interactive UI or production video
acceptance test. The source ZIP manifest contains no `.env` or SQLite database.

The universal engine currently executes local file inspection only. The
documentary pipeline and its existing gates are not yet unified under it. See
`reference/UNIVERSAL_INPUT_OUTPUT_VALIDATION_RENDERING_REPORT.md` for the feature
matrix and unsupported domains.

## Previous 0.4.12 validation

Date: 2026-11-22. Windows 11, Python 3.11, local FFmpeg. No paid provider
request or external upload was made.

## Automated results

The 0.4.12 full suite had **121 passed** in 210.67 seconds, with FFmpeg on
PATH. One database shutdown regression test was added after collection and
passed in a separate focused run. The suite includes real local FFmpeg rendering,
full decode checks, conversation isolation and migration, background job
recovery/cancellation, paid-call gating, mock episode packaging, and
OpenAI/Gemini tool-call flows with fake HTTP transports.

The chat-to-tool tests confirm that a permitted model tool request can create a
real local project, invalid arguments cannot escape the project directory,
and a tool result is returned to the model on a second turn. The composite
editing test produces a real versioned vertical video with logo and supplied
SRT, then validates the output. Explicit split and merge jobs are also rendered
and validated by FFmpeg. The documentary plan tests check real stage blockers
without a paid call. The failed-provider safety test confirms one
approval cannot be reused after an uncertain network failure.

The v1 pass includes focused tests for dynamic Short counts, package promotion,
fact-check blockers, chat checkpoint orchestration, project lifecycle, connection
health, audio attachment inspection, and 90-degree video rotation. Connection
tests use fake provider transports; no paid account was called.

The first combined suite attempt ended in a Windows interpreter crash during a
GUI connection test. A concurrency flaw let SQLite cursors outlive the connection
lock. Database reads now detach rows while locked. The focused GUI/integration
tests and the following full 121-test run passed. This does not replace an owner
visual acceptance test.

## Packaged application

The 0.4.12 Windows onedir build was rebuilt after the database fix. It launched
with an isolated profile containing a copy of the owner's backed-up SQLite
database, stayed running, and produced no startup error log. Bundled FFmpeg,
brand assets, config and docs are present. The packaged app has not had a
paid-provider live test or owner visual acceptance review.

The rebuilt files were copied over the existing Desktop installation. The
source and installed executable SHA-256 hashes matched, and the owner's saved
`.env` hash was unchanged. The installed executable also stayed running with
an isolated copy of the owner's database and produced no startup error log.
A credential-filtered source ZIP with a per-file checksum manifest was placed
on the Desktop; it contains no `.env` or SQLite database file.

## Not established by these tests

- A paid live OpenAI, Gemini, ElevenLabs, search, image, or video request on the
  owner's account.
- A fully autonomous topic-to-finished documentary run with reviewed research,
  licensed visuals, narration, music, Shorts, and editorial QC.
- Automatic speech transcription, shot selection, or PDF/audio understanding.
- Mid-process cancellation of FFmpeg or a provider request; cancellation is
  cooperative at checkpoints.
