# Chat-first implementation plan

This plan applies to the existing Trend Mintt Studio repository and installed
Windows application. The owner-supplied master prompt is the requested target;
the current code and `MASTER_PROMPT_GAP_AUDIT.md` are the implementation baseline.

1. Add a bounded, typed tool registry and provider-specific tool-call handling.
   Route calls to existing project, media, job, and QC services. Paid provider
   turns remain inside the budget and approval gate. Model output never becomes
   arbitrary Python, shell, or filesystem access.
2. Expand versioned FFmpeg edits with a combined vertical Reel workflow,
   branding, and owner-supplied subtitles. Keep the source untouched, validate
   every output, and return its real path in chat.
3. Persist job state and useful progress, expose safe cancellation/retry, and
   mark work interrupted by app closure accurately. Never replay a paid call
   after restart without a fresh approval.
4. Make the chat page show the active video, attached edit assets, job activity,
   cancellation/retry, and completed file actions. Keep long work in workers.
5. Run focused and regression tests, build the same Windows application in
   place, launch the packaged build with an isolated profile, and update the
   status, gap audit, and test report with implemented versus blocked scope.

The full autonomous documentary workflow remains a separate acceptance target:
source verification, licensing, independent Short narration, media generation,
and a reviewed full-length run must succeed before claiming production ready.
