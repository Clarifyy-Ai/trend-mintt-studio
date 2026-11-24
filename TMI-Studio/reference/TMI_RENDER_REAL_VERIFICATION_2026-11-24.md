# TMI Render Real Verification — 2026-11-24

Environment: Windows 11, Python 3.11 (.venv), FFmpeg 9.1 gyan.dev full build (libfreetype, libharfbuzz, libfribidi, libass). drawtext `text_shaping` defaults to true in this build, so no flag change was needed. GPU: AMD AMF (h264_amf used).
Scratch dir (S): `C:\Users\TECH-G~1\AppData\Local\Temp\claude\40d60ecdab5582e2\031eda75-783f-40c2-8a5c-6506382598e0\scratchpad\rv`
No paid API calls. Nothing committed.

## 1. Documentary (mock) — PASS
Command: `TMI_DATA_DIR=S\data python -m tmi episode run jagannath-temple --topic "Jagannath Temple, Puri" --mode mock --approve-visuals` (2m14s)
- QC 20/20, publish_ready=False (expected: mock + unverified)
- long.mp4: h264 1920x1080 + aac, 630.0 s; shorts 1–6: 1080x1920, 51–59 s
- Frames: `S\doc\long_20.png`, `S\doc\short01_8.png`
- Telugu subtitles: shaped correctly (ట్రం, ధృ, క్యా, ద్ధం conjuncts joined, no tofu). Logo top-right; Short captions end at ~73% height (clear of the bottom UI zone). Note: long-form logo right margin is ~40 px (2%), inside action-safe but tighter than 5% title-safe — cosmetic.

## 2. Effects sample — PASS
`effects.apply_effects([a.mp4 (testsrc2 5 s), b.mp4 (smptehdbars 6 s)], out.mp4, spec)` with teal_orange grade 0.8 + teal_orange.cube LUT 0.6 + vignette 0.5 + fadeblack 1.0 s + typewriter English title (top) + Telugu lower_third "ట్రెండ్ మింట్ డాక్యుమెంటరీ" with subtitle.
- Output 1920x1080, 10.0 s, audio OK
- Frames: `S\fx\f_2.5.png` (typewriter mid-typing), `S\fx\f_4.6.png`, `S\fx\f_7.png` (lower third)
- fadeblack dip measured: YAVG 16.9 at ~4.4 s
- Telugu lower third: correct HarfBuzz shaping, placed at the bar's left inset with the subtitle line below. Note: typewriter text re-centres each step, so the text shifts left as it grows — cosmetic, not changed.

## 3. Music ducking — PASS (after fix)
Narration: Windows SAPI (System.Speech) 7.9 s speech + 4 s silence + speech again (19.8 s). Music bed: 50 Hz sine. `audio_mix.mix_with_music(..., music_license="own")`
- **Bug found:** final loudness was -15.2 LUFS, failing the ±1 LU gate. loudnorm falls back to dynamic mode when linear gain would exceed the TP/LRA limits (LRA 19), and then undershoots.
- **Fix (tmi/audio_mix.py):** when the result is more than 0.5 LU off target, add one gain + `alimiter` pass (ceiling TP-0.5 dB), then measure again.
- Result: -14.66 LUFS, TP -1.97 dBTP; method sidechaincompress
- Ducking measured in the 50 Hz band: speech -43.7 dB vs gap -29.8 dB → **13.9 dB ducking** (target 12)

## 4. Timeline editor via API — PASS
In-process FastAPI app (`tmi.web.server.create_app(Studio)`), session cookie `tmi_local_session` from `GET /`. Timeline: 3 clips (testsrc2+audio, mandelbrot silent, smptehdbars+audio), fadeblack 0.8 + dissolve 0.6, Telugu lower_third + "Trend Mint" title, music media/music.wav license "own", teal_orange grade + vignette.
- youtube_1080p: done, encoder **h264_amf**, 1920x1080 yuv420p, 10.6 s, qc_passed, -14.0 LUFS (366 s wall time, which includes the first-time encoder detection)
- shorts_1080x1920: done, h264_amf, 1080x1920, 10.6 s, qc_passed, -14.0 LUFS (133 s). Landscape clips are letterboxed (padded), not cropped.
- hdr10: done, libx265, HEVC 3840x2160 yuv420p10le, bt2020/smpte2084/bt2020nc. profile_qc ok, qc_passed, -14.0 LUFS. **Bug found (tmi/encoders.py):** the SDR master was only *tagged* PQ and never converted. Peak luma code was 974/1023 (about 6000+ nits for SDR white), and a tone-mapped preview was blown out (`S	l\hdr_2.5.png`). **Fixed:** `scale_filter("hdr10")` now adds a zscale BT.709 to PQ/BT.2020 conversion with SDR white at 203 nits (BT.2408). Peak code is now 620/1023, and the tone-mapped preview looks correct (`S	l\hdr_fixed_2.5.png`, from a 3 s re-encode with the fixed filter). The full timeline HDR10 render was not repeated after the fix.
- Frames: `S\tl\v001_2.5.png`, `S\tl\v001_7.png`, `S\tl\v002_2.5.png`, `S\tl\v002_7.png` (videos in `S\tl\keep_v00*.mp4`)

## 5. Chat video edits — PASS (after 2 fixes)
Script `S\chat\chat.py`: Studio + `chat_now` on a 1920x1080 8 s source.
- "Trim first 2 seconds" → 6.00 s, QC pass
- "Trim to 5 seconds, make this video a vertical Reel, add my logo and subtitles" (Telugu+English SRT) → 1080x1920, 5.00 s, QC pass
- "Merge these two videos" (+3 s clip) → 8.00 s, QC pass
- **Bug 1 (tmi/chat_edit.py):** `active_video` never advanced, so each edit (and the merge) worked from the original. The stored path used the Windows 8.3 short form (`TECH-G~1`) while `source` was resolved to the long form, so the string comparison failed. Fixed by comparing resolved paths.
- **Bug 2 (tmi/chat_edit.py):** libass picked a system fallback font for Telugu SRTs. The ra-subscript in ట్రెం came out detached and broken. Fixed by passing `fontsdir=assets/fonts` and `force_style='FontName=Noto Sans Telugu'` when the SRT contains Telugu.
- Frames: `S\chat\comp_1.5.png` (before fix), `S\chat\comp_fixed.png` (after fix: correct shaping), `S\chat\merged_6.png`

## Tests
New: `tests/test_render_real_verification.py` (2 tests; the loudness test fails without the fix).
Suite before the HDR fix: test_effects, test_audio_mix, test_encoders, test_timeline_editor, test_e2e_jagannath, test_chat_video_edit, test_chat_composite_edit: **51 passed, 1 skipped** (14 min).
After the HDR fix: test_encoders, test_timeline_editor and test_render_real_verification: **25 passed, 1 skipped**.
