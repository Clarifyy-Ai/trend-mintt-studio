# TMI Studio render verification — 2026-11-23

This pass used synthetic local media and FFmpeg. No paid APIs or owner media were used.

## Implemented in this pass

- Timeline exports validate the temporary MP4 before it becomes a versioned result. Failed QC removes the temporary file.
- Source audio is mastered toward the channel's -14 LUFS target with headroom for the -1.5 dBTP ceiling when no music bed is selected. Clips whose peak ceiling prevents the target still export with a measured `needs_review` audio report. Silent source clips retain a valid silent audio stream.
- Music-bed audio and delivery audio are copied after mastering, avoiding an extra lossy encode. The final MP4 receives measured loudness and full-decode QC.
- 4K/HDR profile validation now fails the export if the probed file does not match the selected profile.
- Render records include the full QC and audio reports. The timeline UI shows QC/loudness and offers Save MP4.
- The reviewed episode handoff records when the approved ElevenLabs draft has already received 1.05× playback speed, preventing a second speed change during package rendering. Imported raw narration still gets the required 1.05× treatment.

## Verification

- Audio/effects/encoders/timeline group: 41 passed, 4 deselected (the heavy CPU 4K/HDR samples, GPU opt-in, and HTTP endpoint test).
- Draft timeline with transitions, Telugu text, color grade, music ducking, and QC: passed.
- CPU 1080p H.264 export with no music: passed; probed 1920×1080, full decode, -14 LUFS tolerance and true peak <= -1.5 dBTP.
- CPU Shorts H.264 export: passed; probed 1080×1920 and full decode.
- CPU 4K and HDR10 encoder samples: both passed; the HDR sample passed color metadata/profile checks. These are short encoder samples, not full timeline exports.
- Silent input export: passed with an audio stream.
- Background production job: passed and returned a finished MP4.
- Timeline HTTP endpoints: passed after loopback access was enabled for the test process, including render, job polling, output serving, upload, undo/redo, and deletion.
- Two seconds extracted read-only from the supplied 1080p reference were rendered through the CPU delivery path. The output decoded successfully. Its brief source peaks made the -14 LUFS target unattainable under the peak ceiling; Studio saved the MP4 with `qc_passed=false` and a measured `needs_review` audio report (-16.84 LUFS, -2.0 dBTP) instead of losing the render.
- Forced QC failure: passed; no result MP4 or partial file remained.
- `node --check` on timeline UI and Python `compileall`: passed.
- Reviewed workflow, production media and manifest builder tests: 13 passed.
- Existing short-render, video-QC, media and production-media tests: 16 passed.

The sandbox blocks local sockets by default, which also caused a one-route minimal FastAPI `TestClient` to hang. With loopback access enabled, the timeline endpoint test passed. Actual UI interaction, long episode renders on owner media, GPU hardware paths, and visual/perceptual inspection remain unverified.

The supplied reference files were probed read-only. `final_video_upload_1080p.mp4` is 1920×1080 H.264/AAC at 30 fps and 717.397 seconds. The two supplied Shorts samples are 1080×1920 H.264/AAC at 30 fps (52.1 and 57.6 seconds). Studio's corresponding delivery presets target those stream dimensions, codecs and frame rate; this metadata comparison does not establish visual similarity.

## Windows test build

Fresh PyInstaller onedir build assembled with FFmpeg, FFprobe, Telugu fonts, FriBiDi and brand assets. The package validator found all seven required files and no forbidden private data. A hidden launch smoke test of the final Desktop copy stayed running for eight seconds without a startup error. The tested build is `C:\Users\TECH-GENIUSES\Desktop\TMI Studio Render Final 2026-11-23\TMI Studio.exe`; keep the entire folder together.
