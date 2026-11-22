# TMI Studio v1 prompt reconciliation

Date: 2026-11-22. Read with `reference/IMPLEMENTATION_BASELINE.md` and the
latest `TEST_REPORT.md`. Statuses describe tested application behavior, not
aspirations in the three owner-supplied prompts.

| Requirement area | Current result | Remaining acceptance work |
| --- | --- | --- |
| Existing Windows app and data | Kept Python 3.11, Tkinter, SQLite, FFmpeg, local projects and agent histories. The owner's database was backed up before schema work. | Packaged update and migration smoke test on a copy of the owner database. |
| Chat workspace | Persistent isolated conversations, project context, attachments, jobs and approval controls. Dark/light theme, dashboard, command palette and conversation controls are implemented. | GUI visual review, reliable live provider exercise and broader natural-language intent coverage. |
| Agent orchestration | A bounded tool runtime can plan and advance one safe documentary checkpoint; it stops for configuration, factual/rightsholder review and cost approval. | An end-to-end autonomous production run with reviewed research and assets. |
| Research and fact-check | Search leads stay unverified. Review is tied to sources and evidence. Duplicate publisher/URL and missing-passage checks are stricter. | Source retrieval, passage matching, independent semantic verification, contradiction review and owner approval for a new topic. |
| Script and Telugu | Source-bound Telugu draft, editorial promotion and pronunciation assets exist. | Native Telugu editorial review and a complete new episode script. |
| Scene and visual pipeline | Scene and reviewed asset manifests, Commons candidates and rights fields exist. | Generalized automatic asset selection, reliable watermark detection, AI reconstruction review, full provenance and rights decisions for each scene. |
| Voice and audio | One approved ElevenLabs narration draft uses Bharadwaj defaults, 1.05× pitch-preserving processing and measured mastering. Local chat audio attachments are stream-validated. | Section/Short narration, audio transcription, pronunciation/listening review and music/SFX production. |
| Long/Short render | Reviewed render requires exact planned Short count (0–12); legacy projects still expect 5–6. Complete package is staged and validated with full decode before promotion. | Real 10–12-minute approved-media run, standalone Short story quality and owner frame/audio QC. |
| Video editor | Versioned local trim, split, merge, crop/vertical, resize, speed, logo, supplied subtitles, audio extraction and 90° rotation. Originals are preserved. | Scene replacement, transition, motion, music mix, reliable automatic subtitle generation and interactive timeline preview. |
| QC and output | Technical probe/full-decode and manifest checks; mock E2E fixture. | Semantic/editorial/rights QC, native Telugu review, real quality score and full production acceptance. |
| Projects | Create plus local duplicate, archive/restore and credential-filtered ZIP export with checksums. | Large-project performance, import/restore from ZIP, project history and comprehensive GUI acceptance. |
| Connections | Local catalog, persistent safe health checks for OpenAI/Gemini/ElevenLabs, model discovery, key-rotation invalidation and disable/disconnect controls. | Owner-account test, OS-backed secret storage, broader provider adapters and OAuth connections. |
| Plugins/MCP/storage/webhooks/automation | Catalog marks unsupported services unavailable. Local FFmpeg and storage still operate. | Secure plugin sandbox and marketplace, MCP transport, cloud storage, webhooks and visual automation builder are not implemented. |
| Costs and publishing | Existing spend approvals and budget gate remain; integration usage is explicitly a local ledger. | Provider-confirmed billing where supported. The owner's direct instruction forbids this assistant from uploading or publishing. |

The two product prompts request a much broader platform than the code now
implements. A passing mock or focused test does not establish production-ready
documentary quality. No paid generation or external upload was used for this
reconciliation.
