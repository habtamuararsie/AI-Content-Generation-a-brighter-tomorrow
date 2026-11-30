# Ethics, Consent, Licensing & AI Disclosure — A Brighter Tomorrow

## 1. Consent & Fictional-Character Policy (Zero-Score Gate Compliance)

* **Zero Real-Person Likeness or Voice:** *A Brighter Tomorrow* depicts a **100% fictional Ethiopian character** across three life stages. No real person's face, photograph, private family history, biography, or cloned voice is used anywhere in the film.
* **No Voice Cloning:** Narration in the delivered cut uses offline synthetic Windows WinRT speech synthesis (`local_tts` / `Microsoft George`, with OS/placeholder fallbacks during drafting; optional `gemini_tts` supports prebuilt synthetic voices when explicitly enabled). Because no real individual is depicted or voiced, no real-person voice cloning or likeness consent is implicated.
* **Privacy:** No personal or family-identifying names, addresses, or private stories are sent to free external API endpoints.

## 2. Cultural Respect & Representation

* **Yeqolo Temari (Shot 2):** Prompts are restricted to documented aspects of traditional Ethiopian Orthodox church reading education (*Nebab Bet*, modest white cotton *netela*, shaded church-compound courtyard, parchment *brana* / Ge'ez reading). Unverified objects (such as *gebeta*) and invented religious rituals are explicitly excluded.
* **Style Descriptions:** Visual prompts describe lighting, lens, and documentary qualities rather than imitating living artists.

## 3. Model & Tool Licensing Inventory

| Component | Model / Tool | Verified License | Notes |
| :--- | :--- | :--- | :--- |
| Script & TTS | Gemini API (`gemini-3.8-flash`, `gemini-3.8-flash-tts`) | Proprietary (Google Gemini API Terms) | Verify account tier & data terms in Google AI Studio (`EXP-07` remains `PENDING`, not used in active exports). |
| Narration (Active Cut) | `local_tts` (`windows_winrt:Microsoft George` / SAPI5 / POSIX fallback) | Host OS built-in TTS runtime | Offline OS speech synthesis used for active `80.014s` exports (no voice cloning). |
| Music (Active Cut) | `local_score` (`procedural_pentatonic_heritage_82bpm_v2`) | Repository code (`pipeline/providers/local_audio.py`) | Original pure-Python deterministic synthesis; no copyrighted stems or external training samples. |
| Keyframes (Subagent Cleanup) | `gemini-3.1-flash-image` (`SUPP-02`) | Proprietary (Google Gemini Terms) | Used externally via image-generator subagents for `shot_02`–`04`, `06`, `07`, and `character_sheet_consistent_v2.png` (outside `pipeline/` logging). |
| Keyframes (External Manual Imports) | `shot_01`, `shot_05`, `shot_08`–`10` (`external_manual`) | AI-generated external assets (exact upstream generator terms undocumented locally) | Validated via Pillow (`outputs/manifests/keyframes_manifest.json`); active `shot_05.png` is a remapped backup awaiting clean replacement after `429` quota exhaustion. |
| Keyframes (Primary Pipeline) | `@cf/black-forest-labs/flux-2-klein-4b` | **Apache 2.0** | Used in Stage 1 (`EXP-06`, `candidate_1..3.png`); selected over `flux-2-klein-9b` (non-commercial license). |
| Keyframes (Fallback) | `@cf/black-forest-labs/flux-1-schnell` | **Apache 2.0** | Permissive open-weight fallback on Cloudflare Workers AI. |
| Video (Primary GPU Adapter) | `Wan-AI/Wan2.2-TI2V-5B` | **Apache 2.0** | Open weights (`EXP-09` pending Colab test; active exports use deterministic CPU FFmpeg Ken Burns). |
| Video (Alternative) | `tencent/HunyuanVideo-1.5` | **Tencent Community License** | Not Apache 2.0; carries territorial & anti-model-training restrictions (unused). |
| Music (Optional GPU) | `ACE-Step/Ace-Step1.5` | **MIT License** | Outputs commercially usable per official model card; auxiliary encoders may carry Apache 2.0 (`EXP-10` pending). |
| Assembly | FFmpeg | LGPL / GPL CLI | Local deterministic video/audio assembly. |

## 4. AI Disclosure & Provenance Plan

1. **Visible End Card:** A dedicated 3.0-second end card (`end_card` in `storyboard.json`) explicitly discloses that the film was created with AI assistance (`"Created with AI assistance (AI visuals, local TTS, original score, FFmpeg). Fictional story."`).
2. **Platform Disclosure:** When publishing on social platforms (YouTube, TikTok, Instagram/Meta), the platform's AI-generated content label must be switched on (external posting status is not verifiable from this repository).
3. **Metadata Integrity:** Original provenance metadata/watermarks (such as SynthID, C2PA, or visible badges where present) are preserved rather than stripped (for example, remapped backup `shot_05.png` retains a visible `"Made with AI"` corner badge).
