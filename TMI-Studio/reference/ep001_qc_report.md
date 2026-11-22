# QC Report – Episode 001: The Unexplained Mysteries of Jagannath Temple – Miracle, Myth or Method?
Prepared 2026-11-20 (IST) by the production agent. Scored per PRODUCTION_PROTOCOL.md §8 (/100, pass ≥ 90). This is a machine-side QC: **no one has listened to the audio or proof-read the Telugu on screen as a native speaker.** Those checks are still required before publishing (see Remaining risks).

## Deliverables checked
| File | Spec | Measured |
|---|---|---|
| final_video.mp4 | 1920x1080, 30 fps, H.264 High crf 18, AAC 192k | 717.38 s (11:57.4), 21,521 frames (= scenes.json exactly); loudness ≈ -14.0 LUFS integrated, true peak ≈ -1.9 dBTP (ebur128) |
| final_video_upload_1080p.mp4 | same, two-pass ~1.9 Mb/s, +faststart, < 190 MB | 717.40 s, 188.5 MB, 2.10 Mb/s, -14.0 LUFS, -1.7 dBTP, faststart ✔ |
| preview_720p.mp4 | 1280x720 crf 26 | 717.40 s, 80.5 MB, -14.0 LUFS |
| shorts/short1_flag_wind.mp4 | 1080x1920 30 fps, ≤ 60 s | 59.1 s, -14.1 LUFS, peak -2.1 dBTP |
| shorts/short2_ratna_bhandar.mp4 | 1080x1920 30 fps, ≤ 60 s | 56.6 s, -14.1 LUFS, peak -1.9 dBTP |
| shorts/short3_nabakalebara.mp4 | 1080x1920 30 fps, ≤ 60 s | 51.5 s, -14.2 LUFS, peak -2.0 dBTP |
| thumbnail.png | 1280x720 | AI still S119 (no BY-SA photo), Telugu text, TMi logo |
| youtube_metadata.txt / instagram_metadata.txt | titles, description ≤ 5000 chars, chapters, sources, credits, tags | description 3,790 chars; full 40-source list as pinned comment |

Contact sheets: qc_frames/final_v3_contact_sheet.jpg (final), qc_frames/i2v_sheet_*.jpg (all 27 i2v clips, 3 frames each), qc_frames/shorts/short{1,2,3}_sheet.jpg.

## Score (/100)
| Area | Max | Score | Notes |
|---|---|---|---|
| Research | 15 | 13 | 40 registered sources (listed in the pinned-comment block of youtube_metadata.txt). Gaps: several traditional/primary texts are cited via secondary sources rather than read in the original; no measured scientific study of the flag/shadow claims was found. |
| Accuracy | 20 | 18 | Every claim labelled (VERIFIED/HISTORICAL ACCOUNT/SCIENTIFIC THEORY/LEGEND/UNCONFIRMED/STILL UNKNOWN). Ratna Bhandar status is time-sensitive. Diagrams (wind flow, shadow, nine pots, Red Zone circle) are illustrative, not to scale, and say so where shown. |
| Telugu | 15 | 12 | Conjuncts verified rendering correctly in libass (complex shaping) and PIL/raqm on sample frames. Not proof-read by a native speaker; subtitle timing not word-aligned against the audio by ear. |
| Story | 15 | 13 | Cold open → title → chapters (see youtube_metadata.txt) → verdict scorecard → close/CTA. The scorecard section is card-heavy. |
| Visual | 10 | 8 | Consistent navy grade, custom maps without national borders, no watermarks/logos. Weak spots: S014 soft (crop of a 560 px region), low-res Commons flag photos shown as framed insets, S013 face darkened to a silhouette (visible dark patch in motion), i2v clips are 24 fps converted to 30 fps (slight blending). |
| Voice | 5 | 4 | Bharadwaj / eleven_v4, consistent single voice. Not checked by ear (main narration or the 3 Shorts takes). |
| Music/SFX | 5 | 4 | Original ElevenLabs cues (M1–M6) and SFX (X1–X7), VO-keyed ducking. Not listened to; absence of vocals/artefacts unverified by ear. |
| Edit / subs | 5 | 5 | Frame-exact to scenes.json; burned Telugu subs (Noto Sans Telugu, box, lower-middle); on-screen labels for photo/AI shots; loudness on target. |
| Branding | 5 | 5 | Logo top-right 140 px @ 85 %, hidden on the two large-logo cards; title and closing cards per brief. |
| Package | 5 | 3 | Missing per MASTER_SYSTEM.md: fact_check_report.md and audio_direction.md (evidence_ledger.csv exists). |
| **Total** | **100** | **85** | **Below the 90 pass mark until the human checks below are done and the package gaps are filled.** |

Auto-reject check (protocol list as I understand it): no watermarks/stamped text in used images ✔; no India-outline/national-border maps ✔; no deity faces/idols/sanctum in AI shots ✔ (by visual check of stills and i2v frames); Brahma padartha never depicted ✔; 1568 without Kalapahad backstory ✔; no AI shot presented as evidence ✔ (reconstruction labels shown).

## Defects found and fixed in this pass
1. Upscales verified: 50 AI stills in images/ai_up (min 2560x1440) and 37 licensed photos in images/real_licensed_up (min 2560 px wide).
2. i2v S098 and S118 first tries rejected → each regenerated once (try 2 accepted; try 1 kept in raw_clips/_rejected/, hashes in raw_clips/i2v_log.csv).
3. Subtitles via the `subtitles` filter (SRT) broke Telugu conjuncts → switched to ASS + `shaping=complex`; verified.
4. Mix: mono VO counted +3 LU when duplicated to stereo and peaks were too hot → re-balanced and true-peak limited; master -14.0 LUFS / -1.9 dBTP.
5. First final encode duplicated frames (setpts) → removed; frame count verified 21,521.
6. Scaffolding visible after Ken Burns on licensed photos (temple_exterior_06, temple_exterior_day_04, edges of temple_shikhara_07 and temple_2014_ccby) → swapped S025/S029/S074/S094/S120 to scaffold-free photos and constrained the crops on shikhara_07 / 2014_ccby; re-rendered the affected segments.
7. On-screen text for non-card shots (e.g. HISTORICAL ACCOUNT, "పునర్నిర్మాణ చిత్రం", "బ్రహ్మ పదార్థం – STILL UNKNOWN") was missing → added as top-left labels (58 events) in the final and in the Shorts.
8. A corrupt final_video_upload_1080p.mp4 (362 MB, no moov atom – unplayable) from an interrupted run was moved to _build/_broken/ (not deleted) and re-exported.

## Remaining risks / to do before publishing
- **Pronunciation unverified by ear** (names: Indradyumna, Vidyapati, Viswavasu, Anantavarman Chodaganga, Anangabhima, Koili Vaikuntha, Chunara, Daitapati; numbers spelled in Telugu). Listen to the full narration and the 3 Shorts takes.
- **Ratna Bhandar status: re-check on publish day.** The video and Short 2 say that, as of 20 Nov 2026, no official announcement of the count's completion was found. If one appears, update S066, Short 2, captions.
- Music cues and SFX not auditioned; confirm no vocals/artefacts.
- Native Telugu proof-read of cards, labels, subtitles, captions, thumbnail.
- ElevenLabs commercial-use rights depend on the owner's plan; verify before monetising.
- CC BY-SA photos are adapted (cropped/graded/animated); credits are in the description. Keep the description credits intact on every upload.
- S014 softness, S013 silhouette patch, low-res Commons flag insets – acceptable but visible on a large screen.
