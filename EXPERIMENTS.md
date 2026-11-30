# Experiments Log — A Brighter Tomorrow

> **Honesty Policy:** Only record experiments and iterations backed by actual entries in `logs/runs.jsonl`, manifests, archives, or repository artifacts. Do **not** fabricate results, latencies, GPU minutes, prices, or quality judgments.

## Accounting & Classification Overview

* **Formal Target vs. Current State:** Of the `10` planned pipeline experiments (`EXP-01`–`EXP-10`), **`6` have genuine execution evidence (`EXP-01`–`EXP-06`)** and **`4` remain unexecuted (`EXP-07`–`EXP-10`: `PENDING APPROVAL` / `PENDING COLAB TEST`)**.
* **Distinction by Method Type:**
  * **Model-Generated (External AI Inference):** `EXP-06` (Cloudflare Workers AI `@cf/black-forest-labs/flux-2-klein-4b`, `6` logged calls at `$0.00` free tier) and the `gemini-3.1-flash-image` keyframe regeneration subset of `SUPP-02`.
  * **Offline / Local Deterministic Code & Audio/Video Runs:** `EXP-01`, `EXP-02`, `EXP-04`, `EXP-05`, `SUPP-01`, `SUPP-05`, `SUPP-06`.
  * **Asset-Import & Visual-Tuning Iterations:** `EXP-03`, `SUPP-02` (backup/quota triage & import), `SUPP-03`, `SUPP-04`.
* **No Inflated Counting:** Supplementary engineering, visual-tuning, and diagnostic iterations (`SUPP-01`–`SUPP-06`) are backed by real files and logs on disk, and are recorded transparently below **without** relabeling them to replace the unexecuted cloud/GPU benchmarks `EXP-07`–`EXP-10`.

---

## Planned Pipeline Experiments (`EXP-01`–`EXP-10`)

| ID | Category | Stage / Component | Hypothesis / Objective | Execution Status |
| :--- | :--- | :--- | :--- | :--- |
| `EXP-01` | Offline / Local | Radio Cut Timing | Draft narration (`156` words) fits cleanly inside `60–90s` when timed with placeholder cues. | `EXECUTED (OFFLINE)` (`2026-11-26`, `83.028s`) |
| `EXP-02` | Offline / Local | Zero-Cost Full Cut | Combine `character_sheet_candidate_2.png` stage crops + local SVG/PNG scenes (`offline_local`) + Ken Burns + placeholder audio into dual MP4s at `$0.00` API cost. | `EXECUTED (OFFLINE)` (`2026-11-26`, `82.956s`) |
| `EXP-03` | Asset Import & Visual Tuning | External Keyframes + Native `16:9`/`9:16` + Subtitle Calibration | Importing `external_local` keyframes and rendering native `1920x1080` and `1080x1920` Ken Burns clips + calibrated `libass` styles avoids double-crop blur and caption overlap at `$0.00` API spend. | `EXECUTED (OFFLINE)` (`2026-11-26`, `82.956s`) |
| `EXP-04` | Offline / Local | `local_tts` + `local_score` v1 | Replacing placeholder cues with `local_tts` (`Microsoft George`) and `local_score` (`procedural_d_major_82bpm_v1`) + `48 kHz` AAC mastering eliminates placeholder warnings at `$0.00` API spend. | `EXECUTED (LOCAL)` (`2026-11-26`, `80.252s`) |
| `EXP-05` | Offline / Local | User Test #1 Audio Refinement (`local_tts` EQ + `local_score` v2) | Removing `+2.5 dB` `220 Hz` TTS boost, tightening sidechain attack (`300ms -> 45ms`), shortening pluck decay (`0.9965 -> 0.9915`), and switching to pentatonic heritage synthesis improves measured clarity margins and cultural fit inside `60–90s`. | `EXECUTED (LOCAL)` (`2026-11-26`, `80.014s`) |
| `EXP-06` | Model-Generated (`cloudflare_workers_ai`) | Stage 1 Character Reference Sheet | `@cf/black-forest-labs/flux-2-klein-4b` produces a recognizable 3-age Ethiopian character reference sheet across seeds `700–702`. | `EXECUTED (CLOUDFLARE FREE TIER — 2 ROUNDS, 6 CALLS)` (`2026-11-26`) |
| `EXP-07` | Model-Generated (`gemini_tts`) | Gemini TTS Narration | `gemini-3.8-flash-tts` generates clear, unhurried English narration and fits within target shot budgets. | `PENDING APPROVAL` (`0` runs) |
| `EXP-08` | Model-Generated (`cloudflare_flux`) | API Keyframe Conditioning | Conditioning shot keyframes on `character_sheet_selected.png` reduces facial drift vs. text-only prompts. | `PENDING APPROVAL` (`0` runs) |
| `EXP-09` | Model-Generated (`wan22` GPU) | Colab Video Smoke Test | Evaluate whether `Wan2.2-TI2V-5B` fits on available Colab GPU (`480p` + offloading vs. OOM) or requires Ken Burns fallback. | `PENDING COLAB TEST` (`0` runs, `0` GPU min) |
| `EXP-10` | Model-Generated (`ace_step_15` GPU) | ACE-Step 1.5 Sample | Test short instrumental sample (`~15–20s`) in Colab and record VRAM, latency, and audio clarity. | `PENDING COLAB TEST` (`0` runs, `0` GPU min) |

---

## Executed Formal Experiment Entries (`EXP-01`–`EXP-06`)

### `EXP-01` — Offline Radio Cut Timing Validation (`Offline / Local`)
* **Date:** `2026-11-26` (UTC timestamps `01:38:57`–`08:12:14`).
* **Hypothesis:** Draft narration (`156` words) timed with placeholder cues plus the `3.0s` end card stays within the `60–90s` requirement.
* **Method / Change Tested:** Ran `radio-cut` using `placeholder` narration timing cues (`0.072s`–`0.134s`/shot) and `placeholder_temp` D-major pad (`2.492s`–`2.918s`); first run lacked `ffmpeg` on `PATH` (audio mix only), second run rendered `radio_cut.mp4`.
* **Observed Result:** Passed duration check at `83.028s` total (`80.028s` shots + `3.0s` end card in logged `stage5_qa` metadata; second run hit cache for all `10` narration cues).
* **Evidence:** [`logs/runs.jsonl`](logs/runs.jsonl) `L2–15` (`run_id: 63a43db38cf7`) and `L18–31` (`run_id: af37b2d24c8f`).
* **Limitations:** Active `outputs/manifests/qa_report.json` was later overwritten by `EXP-05`; `placeholder` audio uses tone cues rather than spoken narration.

### `EXP-02` — Zero-Cost Offline End-to-End Film Production (`Offline / Local`)
* **Date:** `2026-11-26` (`11:23:14`–`11:26:45 UTC`).
* **Hypothesis:** Cropping `character_sheet_candidate_2.png` into `3` life-stage portraits and compositing them over locally generated SVG/PNG scenes (`offline_local`) with FFmpeg Ken Burns motion yields dual `16:9` and `9:16` exports at `$0.00` API cost.
* **Method / Change Tested:** Ran `offline_local` compositor + `ken_burns` + `placeholder` / `placeholder_temp`, then re-ran to verify keyframe/video/narration cache hits (`440fe644ed97`).
* **Observed Result:** Generated `10` SVGs/PNGs (`1.047s`–`1.544s`/shot), `10` Ken Burns clips (`0.835s`–`1.102s`/shot), and assembled exports (`82.956s`, `11.22 MB` `16:9`, `12.95 MB` `9:16` per prior export measurements; Stage 6 `94.931s`). Re-run hit cache for all `10` keyframes, `10` videos, and `10` narration cues.
* **Evidence:** [`logs/runs.jsonl`](logs/runs.jsonl) `L46–78` (`run_id: fc7211bde51b`) and `L79–112` (`run_id: 440fe644ed97`); `outputs/keyframes/svg/shot_01.svg`–`shot_10.svg`; `outputs/references/ref_{childhood,adolescence,young_adulthood}.png` (`PNG 370x624`); `outputs/tmp/shot_01_bg.png`–`shot_10_bg.png` (`PNG 1280x720`).
* **Limitations:** Initial `fc7211bde51b` failed/stopped before logging `stage6_assemble` (completed in `440fe644ed97`); composited cutouts looked flat compared to realistic documentary scenes; placeholder audio warnings remained.

### `EXP-03` — External Keyframes + Native `1080p` / `9:16` Ken Burns & Subtitle Calibration (`Asset Import & Visual Tuning`)
* **Date:** `2026-11-26` (`12:12:35`–`12:26:40 UTC`).
* **Hypothesis:** Importing user-supplied external images (`external_local` via `external_images.py`), rendering native `1920x1080` and `1080x1920` Ken Burns clips from full-resolution sources, and splitting `libass` subtitle styles by aspect ratio eliminates `9:16` crop blur and oversized face-overlapping captions at `$0.00` API spend.
* **Method / Change Tested:** Imported `10` external keyframes (supporting JPEG/WEBP bytes inside `.png` filenames via Pillow magic-byte inspection); calibrated vertical subtitle style to `FontSize=6,MarginL=12,MarginR=12,MarginV=24` (`9x16`) vs `FontSize=14,MarginL=24,MarginR=24,MarginV=20` (`16x9`) in `pipeline/stage6_assemble.py`.
* **Observed Result:** Rendered `82.956s` `16:9` (`18.23 MB` / `18,234,909 B`) and `9:16` (`15.37 MB` / `15,366,802 B`) exports with `0` black intervals; frame extraction (`9x16_t11.png` vs `9x16_fixed_t11.png`) verified readable lower-third captions without overlapping faces.
* **Evidence:** [`logs/runs.jsonl`](logs/runs.jsonl) `L124–329` (`run_id`s `aa9506f3d0aa`, `b882ac4ab88f`, `118a4e86dac1`, `14b3e77951fe`, `cea9031763d9`, `6e752b4e3e59`); `FAILURES.md` `L23–31`; `outputs/tmp/verify_frames/9x16_t11.png`, `9x16_fixed_t11.png`; [`pipeline/stage6_assemble.py`](pipeline/stage6_assemble.py#L441-L452).
* **Limitations:** Early import set still contained scene-order mismatches, watermark/text overlays, and placeholder audio tracks; later superseded on visual keyframes (`SUPP-02`) and audio (`EXP-04`, `EXP-05`).

### `EXP-04` — Free Local Spoken Narration (`local_tts`) & Original Procedural Score v1 (`Offline / Local`)
* **Date:** `2026-11-26` (`14:40:49`–`14:45:48 UTC`; archived backup at local `17:40–17:45 EAT`).
* **Hypothesis:** Synthesizing offline English narration via Windows WinRT `Microsoft George` (`local_tts`) and composing an `82 BPM` D-major multi-instrument score (`local_score`, `procedural_d_major_82bpm_v1`) synced to `storyboard.json` cues produces zero-warning `16:9` and `9:16` MP4 exports at `$0.00` API cost.
* **Method / Change Tested:** Executed `run-all` (`939fac7c9625`) with `--narration-provider local_tts --music-provider local_score`, followed by `radio-cut` (`62cc3d4929b6`) to test audio cache hits.
* **Observed Result:** Generated `10` spoken WAVs (`1.621s`–`2.191s` synth latency/shot), `original_score_local.wav` (`8.346s`), and `80.252s` exports (`16:9`: `16,438,549 B`; `9:16`: `14,262,830 B`; `-14.0 LUFS`, `warnings: []`). `radio-cut` (`62cc3d4929b6`) hit cache for all `10` narration clips and the soundtrack (`cache_hit: true`).
* **Evidence:** [`logs/runs.jsonl`](logs/runs.jsonl) `L521–554` (`run_id: 939fac7c9625`) and `L555–568` (`run_id: 62cc3d4929b6`); full archived snapshot in [`outputs/archive/pre_audience_test1_audio_backup/`](outputs/archive/pre_audience_test1_audio_backup/).
* **Limitations:** User Test #1 feedback (`DESIGN.md` `L73–78`) flagged vocal echo/mud and generic Western chord character (`+2.5 dB` `220 Hz` boost, `0.9s` synth pad sustain, slow `300ms` sidechain attack), motivating `EXP-05`.

### `EXP-05` — User Test #1 Audio Refinement: Dry Clarity EQ & Pentatonic Heritage Score v2 (`Offline / Local`)
* **Date:** `2026-11-26` (`15:34:58`–`15:36:58 UTC`; exports assembled/updated in `16:20–16:23 UTC` after `SUPP-04`).
* **Hypothesis:** Replacing the `220 Hz` TTS boost and double `loudnorm` with a `105 Hz` high-pass + `-2.8 dB` `250 Hz` de-box + `+2.6 dB` `3.2 kHz` clarity chain, shortening Karplus-Strong pluck decay (`0.9965 -> 0.9915`), replacing Western chords with pentatonic heritage-inspired synthesis (`procedural_pentatonic_heritage_82bpm_v2`), and tightening `sidechaincompress` (`attack=45ms`, `release=650ms`) improves vocal clarity and heritage musical fit inside `60–90s`.
* **Method / Change Tested:** Updated `pipeline/providers/local_audio.py` (`L96–240`) and `pipeline/stage6_assemble.py` (`L321–327`), backed up `EXP-04` deliverables, and ran `run-all` (`a22ceb03bb3e`) + `radio-cut` (`85d05f7c0e03`).
* **Observed Result:** Rebuilt `10` narration WAVs (`4.246s`–`6.757s` audio; `1.473s`–`2.154s` latency/shot) and `original_score_local.wav` (`80.107s`, `4.494s` latency). Active final exports measure `80.014s` (`1920x1080` `16,400,286 B`; `1080x1920` `15,838,425 B` after `SUPP-04` vertical pan fix), `24 fps`, `48 kHz` stereo AAC, `I: -14.2 LUFS` / `-1.0 dBFS`, `qa_report.json` `passed: true` (`warnings: []`).
* **Evidence:** [`logs/runs.jsonl`](logs/runs.jsonl) `L573–606` (`run_id: a22ceb03bb3e`) and `L607–620` (`run_id: 85d05f7c0e03`); [`outputs/manifests/audio_manifest.json`](outputs/manifests/audio_manifest.json); [`outputs/manifests/qa_report.json`](outputs/manifests/qa_report.json); `outputs/archive/pre_audience_test1_audio_backup/` (before state) vs `outputs/exports/a_brighter_tomorrow_{16x9,9x16}.mp4`.
* **Limitations:** Near-final User Test #2 (`DESIGN.md` `L88–92`) has **not yet been conducted** to validate perceived improvement with external listeners; built-in Windows `Microsoft George` still speaks with an `en-GB` accent rather than an Ethiopian accent.

### `EXP-06` — 3-Age Character Reference Sheet Generation via Cloudflare FLUX (`Model-Generated`)
* **Date:** `2026-11-26` (`08:38:05`–`08:39:07 UTC` and `10:57:26`–`10:58:06 UTC`).
* **Hypothesis:** Calling `@cf/black-forest-labs/flux-2-klein-4b` (`1152x640`, `3` panels: childhood *Qolo Temari*, adolescence high school, young adulthood AI developer) produces a usable 3-age Ethiopian character reference sheet across seeds `700`, `701`, and `702`.
* **Method / Change Tested:** Executed `stage1_reference` twice (`run_id: 21848bf6a124` and `run_id: 175fbac20335`), generating `3` candidate images per run (`6` total remote API calls, `seed=700, 701, 702`) via [`pipeline/stage1_reference.py`](pipeline/stage1_reference.py) and `cloudflare_flux.py`.
* **Observed Result:** All `6` requests succeeded on `cloudflare_serverless`: Round 1 latencies `33.615s`, `13.013s`, `14.692s`; Round 2 latencies `15.259s`, `12.778s`, `12.377s` (`101.734s` cumulative; `estimated_cost_usd: 0.0` logged under Cloudflare's 10,000 Neurons/day free tier). Saved `character_sheet_candidate_1..3.png` (`JPEG 1152x640`, `553,571 B`, `483,308 B`, `546,827 B`) and promoted `candidate_2` (`seed=701`, `sha256=1a6d2903f574`) to `outputs/references/character_sheet_selected.png` (byte-identical `483,308 B`).
* **Evidence:** [`logs/runs.jsonl`](logs/runs.jsonl) `L34–37` (`run_id: 21848bf6a124`) and `L40–43` (`run_id: 175fbac20335`); [`outputs/manifests/reference_manifest.json`](outputs/manifests/reference_manifest.json#L1-L31); `outputs/references/character_sheet_candidate_{1,2,3}.png`, `character_sheet_selected.png`.
* **Limitations:** Cloudflare did not return per-call Neuron consumption, so exact list-price USD equivalence is unknown; historical log rows predate Step 4B.2 `record_type="model_call"` / `parameters` telemetry; as evaluated in `docs/ASSIGNMENT_1_REPORT.md` `L121–126`, having a static character sheet alone was insufficient to prevent downstream drift/re-generation limits without live I2I conditioning (`EXP-08`, pending).

---

## Pending / Unexecuted Planned Experiments (`EXP-07`–`EXP-10`)

`EXP-07` through `EXP-10` remain **unexecuted** (`0` logged model runs, `0` generated outputs, `0` measured GPU minutes). Existing unit tests in `tests/test_gemini_tts_validation.py`, `tests/test_provider_retry.py`, and `tests/test_model_call_logging.py` validate code paths against mocks only and do **not** satisfy live model evaluation:

* **`EXP-07` (`gemini-3.8-flash-tts`):** `PENDING APPROVAL` (`GEMINI_API_KEY` not configured; `ALLOW_PAID_API=false`).
* **`EXP-08` (Cloudflare FLUX API Keyframe Conditioning):** `PENDING APPROVAL` (`0` `stage3_keyframes` calls to `cloudflare_workers_ai`).
* **`EXP-09` (`Wan 2.2 TI2V-5B` Colab GPU Smoke Test):** `PENDING COLAB TEST` (`0` GPU video clips in `outputs/clips/`).
* **`EXP-10` (`ACE-Step 1.5` Colab Sample):** `PENDING COLAB TEST` (`0` `outputs/music/soundtrack_ace_step.wav` files).

---

## Supplementary Documented Iterations (`SUPP-01`–`SUPP-06`)

These real engineering, visual-tuning, and diagnostic iterations exist in repository logs/artifacts and are recorded separately to distinguish them cleanly from unexecuted cloud/GPU benchmarks:

### `SUPP-01` — Offline Pillow Heritage Reference Synthesis (`Offline / Local`)
* **Date:** `2026-11-26` (`11:50:47` and `12:03:08 UTC`).
* **Objective:** Generate three distinct `1024x1024` culturally grounded stage reference PNGs offline without altering `EXP-06` Cloudflare candidates (`pipeline/providers/pillow_heritage.py` `L1–5`).
* **Method / Change Tested:** Executed CLI command `heritage-refs` twice (`run_id: f6d8f5244035`, `33dbccbf65dc`) using `pillow_heritage_compositor`.
* **Observed Result:** Produced `outputs/references/heritage_ref_stage1_childhood_qolo_temari.png` (`294,240 B`), `heritage_ref_stage2_adolescence_highschool.png` (`257,545 B`), and `heritage_ref_stage3_young_adulthood_ai_dev.png` (`246,622 B`), all `PNG 1024x1024`.
* **Evidence:** [`logs/runs.jsonl`](logs/runs.jsonl) `L114–117` (`f6d8f5244035`) and `L118–121` (`33dbccbf65dc`); [`pipeline/providers/pillow_heritage.py`](pipeline/providers/pillow_heritage.py#L1-L51); `outputs/references/heritage_ref_stage*.png`.
* **Limitations:** Stylized offline Pillow artwork (not used directly as photorealistic I2I prompts); `cli.py` `L206–217` logged `latency_sec: 0.0` (untimed).

### `SUPP-02` — Keyframe Visual Audit, `gemini-3.1-flash-image` Regeneration & `429` Quota Triage (`Asset Import & Visual Tuning` + `Model-Generated`)
* **Date:** `2026-11-26` (`12:34:38`–`13:01 UTC`, local files modified `15:36–15:59 EAT`).
* **Objective:** Replace disguised container formats, misordered shots, and `"Made with AI"` / text overlays documented in earlier external keyframes (`FINAL_VISUAL_QUALITY_REPORT.md` `L5–41`).
* **Method / Change Tested:** Archived original keyframes (`outputs/archive/pre_visual_review_backup/keyframes/`); retained clean `shot_01`, `shot_08`, `shot_09`; regenerated `character_sheet_consistent_v2.png` (`PNG 1376x768`) plus `shot_02`, `shot_03`, `shot_04`, `shot_06`, `shot_07` via `gemini-3.1-flash-image` subagents; hit `429 RESOURCE_EXHAUSTED` (reset reported as `2026-11-26T17:29:31Z`) and remapped backup computer-lab scene (`pre_visual_review_backup/keyframes/shot_06.png`) to active `shot_05.png`; re-imported via `external_local`.
* **Observed Result:** Resolved swapped ordering on `shot_02..09` and eliminated container format mismatches (all active keyframes normalized to `PNG`, `1248x832` to `2121x1414`), verified via `validate-images` (`10/10` distinct SHA-256 hashes).
* **Evidence:** [`FINAL_VISUAL_QUALITY_REPORT.md`](FINAL_VISUAL_QUALITY_REPORT.md#L5-L41); `outputs/archive/pre_visual_review_backup/keyframes/`; `outputs/references/character_sheet_consistent_v2.png`; [`outputs/manifests/keyframes_manifest.json`](outputs/manifests/keyframes_manifest.json); [`logs/runs.jsonl`](logs/runs.jsonl) `L332–366` (`663494bb524e`), `L371–438` (`1f49edf2e568`), `L447–480` (`2ac2e6f4298c`).
* **Limitations:** Subagent `gemini-3.1-flash-image` calls and `429` failures have **0** raw `model_call` entries in `logs/runs.jsonl` and unrecorded token/cost figures; `shot_05.png` still retains a clipped `"Made with AI"` corner pill and garbled classroom/monitor text, `shot_04.png` retains a minor finger band, and `shot_06.png` retains tight upper-head framing.

### `SUPP-03` — `shot_10` A/B/C Colour-Grade & Aspect-Ratio Matching (`Asset Import & Visual Tuning`)
* **Date:** `2026-11-26` (`13:26:01 UTC` in logs; files generated `16:22–16:23 EAT`).
* **Objective:** Upscale and warm-grade the user-selected developer-by-window `shot_10` source image (`JPEG 1600x912`, `110,883 B`) to `1920x1080` RGB PNG to reduce tonal jump after warm daylight `shot_09.png`.
* **Method / Change Tested:** Generated three grading candidates (`shot10_grade_A.png` `1,521,858 B`, `shot10_grade_B.png` `1,529,620 B`, `shot10_grade_C.png` `1,526,078 B`, all `1920x1080` PNG), selected `grade_C` (`mean [132.8, 122.5, 95.5]` per `FINAL_VISUAL_QUALITY_REPORT.md` `L41`), copied to `outputs/keyframes/shot_10.png`, and re-rendered exports (`e68201b89e45`).
* **Observed Result:** `outputs/keyframes/shot_10.png` (`sha256=2ea444fc2bef`) is byte-identical to `shot10_grade_C.png`, and Stage 3 imported/re-rendered `shot_10` (`2.672s` clip render, `126.869s` Stage 6) with `shot_01..09` cached.
* **Evidence:** [`outputs/tmp/shot10_grade_A.png`](outputs/tmp/shot10_grade_A.png), `B.png`, `C.png`; `outputs/archive/pre_visual_review_backup/keyframes/shot_10.png`; `outputs/keyframes/shot_10.png`; [`FINAL_VISUAL_QUALITY_REPORT.md`](FINAL_VISUAL_QUALITY_REPORT.md#L9-L41); [`logs/runs.jsonl`](logs/runs.jsonl) `L485–518` (`run_id: e68201b89e45`).
* **Limitations:** Selection was creator visual judgment (`grade_C` vs `A`/`B`) without external viewer scoring; scene remains a modern urban workspace override rather than the opening highland landscape described in `storyboard.json`.

### `SUPP-04` — `shot_10` `9:16` Portrait Framing Adjustment (`Asset Import & Visual Tuning`)
* **Date:** `2026-11-26` (`16:09:29` -> `16:20:09 UTC`).
* **Objective:** Eliminate right-edge clipping of the developer's profile at the end of `shot_10` inside `1080x1920` vertical exports (`docs/ASSIGNMENT_1_REPORT.md` `L77, L118`).
* **Method / Change Tested:** Tightened `PORTRAIT_FRAMING_PRESETS["shot_10"].cx1` from `0.76` to `0.72` in [`pipeline/providers/video_adapter.py`](pipeline/providers/video_adapter.py#L40) and re-ran full assembly (`36e4e1ca77ed` following `1d29b38e0360`), then inspected extracted `16:9` / `9:16` frame pairs.
* **Observed Result:** `10/10` keyframes, `10/10` Ken Burns clips, `10/10` narration WAVs, and `1/1` music track all hit cache in `< 1s`, isolating re-work to Stage 6 export (`195.689s`); extracted boundary frame `final_9x16_s09_t69.png` verified profile headroom/centering, and `5/5` filter tests pass in `tests/test_video_adapter.py`.
* **Evidence:** [`pipeline/providers/video_adapter.py`](pipeline/providers/video_adapter.py#L30-L41); [`logs/runs.jsonl`](logs/runs.jsonl) `L623–656` (`1d29b38e0360`) and `L657–690` (`36e4e1ca77ed`); `outputs/tmp/verify_frames/final_9x16_s09_t69.png`; `outputs/tmp/verify_9x16_alignment/shot_10_{16x9,9x16}.png`; [`docs/ASSIGNMENT_1_REPORT.md`](docs/ASSIGNMENT_1_REPORT.md#L77-L118); [`tests/test_video_adapter.py`](tests/test_video_adapter.py).
* **Limitations:** Preset tuning was calibrated specifically against the current landscape keyframe dimensions/compositions and has not yet been reviewed in User Test #2.

### `SUPP-05` — Local Pillow Harmonic Inpainting Prototype — Not Promoted (`Offline / Local`)
* **Date:** `2026-11-26` (`16:34`–`17:20 EAT`).
* **Objective:** Test whether a pure-Python multi-scale Laplace harmonic inpainting + texture synthesis script ([`outputs/tmp/phase2_inspect/fix_shots.py`](outputs/tmp/phase2_inspect/fix_shots.py), `723` lines) could retouch `shot_04` (finger band), `shot_05` (watermark/text), and `shot_06` (cropped upper head/hair) offline without API quota.
* **Method / Change Tested:** Executed `fix_shots.py` to produce `shot_04_fixed.png` (`1,473,592 B`), `shot_05_fixed.png` (`1,313,619 B`), `shot_05_fixed_9x16.png` (`1,875,801 B`), `shot_06_fixed.png` (`1,323,141 B`), `shot_06_fixed_9x16.png` (`1,833,213 B`), and zoom inspection crops (`s4_finger_fixed.png`, `s6_head_fixed.png`).
* **Observed Result:** Generated retouch candidates inside `outputs/tmp/phase2_inspect/`, which were reviewed and **not promoted** to active `outputs/keyframes/` (`FINAL_PROJECT_STATUS.md` `L15`), preserving original keyframes untouched.
* **Evidence:** [`outputs/tmp/phase2_inspect/fix_shots.py`](outputs/tmp/phase2_inspect/fix_shots.py); `outputs/tmp/phase2_inspect/{shot_04_fixed,shot_05_fixed,shot_06_fixed,s4_finger,s4_finger_fixed,s6_head,s6_head_fixed}.png`; [`FINAL_PROJECT_STATUS.md`](FINAL_PROJECT_STATUS.md#L15).
* **Limitations:** Prototype-only outputs left in `outputs/tmp/`; not referenced in `keyframes_manifest.json` or active MP4 exports, and no quantitative image-quality pass/fail metric was recorded explaining rejection beyond asset preservation.

### `SUPP-06` — Windows `Hazel` vs. `George` TTS Check & Live Single-Shot Cache-Isolation Test (`Offline / Local`)
* **Date:** `2026-11-26` (`17:34–17:37 EAT` for WAV samples; `17:50:21 UTC` for live cache-isolation run).
* **Objective:** (a) Compare built-in Windows offline English voices (`Microsoft Hazel` vs. `Microsoft George`); (b) verify before/during walkthrough recording that modifying only `shot_10.narration.text` regenerates strictly `shot_10` and re-syncs music without re-running `shot_01..09`.
* **Method / Change Tested:** Saved raw comparison clips `outputs/tmp/test_tts_hazel.wav` (`1ch 16-bit 22050 Hz`, `7.787s`, `343,436 B`) and `outputs/tmp/test_tts_george.wav` (`1ch 16-bit 16000 Hz`, `6.205s`, `198,600 B`), selecting `Microsoft George` (`DESIGN.md` `L82`). Separately edited `shot_10.narration.text` and executed `radio-cut --narration-provider local_tts --music-provider local_score` (`51df9b3d9cba`), then restored `storyboard.json` and `shot_10.wav`.
* **Observed Result:** Selected `Microsoft George` for `EXP-04`/`EXP-05`; in run `51df9b3d9cba`, `shot_01`–`shot_09` all logged `status="cached"` (`cache_hit=true`, `0.0s`), **only `shot_10`** regenerated (`1.622s`, duration `4.679s` vs restored `4.548s`), `local_score` re-synced (`3.834s`), and `stage6_radio_cut` finished (`3.577s`).
* **Evidence:** `outputs/tmp/test_tts_hazel.wav`, `outputs/tmp/test_tts_george.wav`, `outputs/tmp/phase2_inspect/test_george.wav`; [`DESIGN.md`](DESIGN.md#L82); [`logs/runs.jsonl`](logs/runs.jsonl) `L693–706` (`run_id: 51df9b3d9cba`); [`outputs/manifests/audio_manifest.json`](outputs/manifests/audio_manifest.json#L84-L92) (`4.548s` restored `shot_10`).
* **Limitations:** No numeric blind-listener preference score was recorded between `Hazel` and `George`; test-specific wording diff from run `51df9b3d9cba` is inferred from `docs/WALKTHROUGH_RECORDING_PLAN.md` `L88–94` and duration shift (`4.548s` -> `4.679s`) rather than stored as a separate patch file.
