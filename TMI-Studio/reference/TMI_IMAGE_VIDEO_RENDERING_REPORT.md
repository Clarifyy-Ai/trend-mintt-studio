# TMI Studio v0.6.0 — image and video rendering verification

Date: 2026-11-22. This report distinguishes request-shape tests from decoded media acceptance.

## Verified locally

- The focused fake-provider suite covered OpenAI/Gemini image generation, OpenAI image edit, Kling/Runway task creation and polling, approval consumption, secret redaction, and local file output paths. The combined focused selection reported **45 passed, 2 deselected**.
- Paid image reference/edit and image-to-video inputs now resolve to a file under Studio's data directory or an exact trusted attachment path. They require a supported image extension and a file no larger than 25 MB. New tests show an unregistered path is rejected before transport is called.
- The existing FFmpeg slideshow and documentary render code remains present. The slideshow test was excluded from the focused run; its result belongs in the full regression report.

## Not yet established

- The fake transport may return a minimal image or MP4 fixture. It does not prove that a real provider generated viewable media, that vendor billing matches the local estimate, or that a downloaded provider video passes full decode.
- Kling and Runway owner-account authentication, polling, download, and final QC need a cost-approved live test.
- Real image generation and editing need a cost-approved call with file-open, dimension, MIME, and content checks. A successful provider HTTP response alone is insufficient.
- The local slideshow, editing, Shorts, subtitle, mastering, and complete documentary QC path need full-package regression results in the release report.

The current provider media paths are **IMPLEMENTED_UNVERIFIED** for live generation. Do not label a video deliverable complete until FFprobe and full decode checks pass on its final file.
