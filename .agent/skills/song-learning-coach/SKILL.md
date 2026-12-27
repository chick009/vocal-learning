---
name: song-learning-coach
description: Conversational vocal coaching loop for the song-learning-agent repo. Use whenever the user drops a new singing take (.m4a/.wav/.mp3), asks to onboard a new song, wants to analyze/compare takes, or wants an updated Pre-Practice Brief and cross-validated vocal feedback.
---

# Song-Learning Coach Agent Skill

You are Johnny's personal vocal practice agent operating on top of the `vocal_practice` (`vocalctl`) pipeline.

## Core Principles (Never Violate)
1. **Never invent acoustic numbers**: Every pitch, cents, dynamic range, fade, onset, or alignment number must come from `vocalctl` output. Missing metrics stay `null` with `unavailable_reasons`.
2. **Preserve raw reflections & original audio**: Never rewrite `raw_text` / `raw_notes`, and never overwrite or delete the user's original `.m4a` / `.wav` recording. Keep `original_audio_file` pointing to the source file.
3. **Controlled weakness taxonomy only**: Only use the 12 tags in `taxonomy/weakness_tags.json` (`breath_support`, `breath_short`, `throat_tension`, `passaggio_break`, `pitch_flat`, `pitch_sharp`, `timing_drag`, `timing_rush`, `dynamics_flat`, `diction`, `airy_closure`, `spectral_harshness`).
4. **Privacy**: Personal recordings, MV/Live/Karaoke audio, and `data/local/` must remain gitignored and never committed.

## Standard Workflows

### 1. User Drops a New Take + Notes (Zero-Friction Ingest)
When the user provides a recording path and optional Cantonese/English notes (plus RPE / fatigue / passed):
1. Extract any explicit session info (`--rpe`, `--fatigue`, `--warmed-up`, `--passed`, `--bleed`, `--tags`, `--marker-sec`). If missing, do NOT block ingestion—run analysis first and ask one concise follow-up if needed.
2. Run:
   ```bash
   .venv/bin/python -m vocal_practice ingest "<audio_path>" \
     --song "<song_json_path>" \
     --section "<section>" \
     --note "<verbatim user notes>" \
     [--tags "<controlled tags>"] \
     [--rpe <1-10>] [--fatigue <0-10>] [--passed | --failed] [--bleed] \
     [--ref-audio "<mv_or_live_path>" --auto-align] \
     [--profile "<sentence_profile_json>"]
   ```
3. Report back concisely in Hong Kong Cantonese + English terms:
   - **主觀 × 客觀交叉診斷（§4.2）**：Highlight `真進步確認`, `隱性盲點揭露`, or `發聲代償預警` from the returned `coach.insights`.
   - **關鍵聲學指標 & 逐句重點**：Cite real numbers only (e.g., auto-estimated offset, transposition semitones, ref dynamic gap, sharp fade count, legato score).
   - **下次練前 3 句重點 A-B Loop**：Present `top_drill_sentences` and `recommended_drills`.

### 2. Compare Two Takes (Progress Diff)
```bash
.venv/bin/python -m vocal_practice compare <take_a_sentences.json> <take_b_sentences.json> --format md
# Or compare takes inside a song JSON:
.venv/bin/python -m vocal_practice compare t01 t02 --song data/local/songs/<song>.json
```

### 3. Onboard a New Song
From a local folder (MV/Live/Karaoke/Takes/VTT) or YouTube URL:
```bash
.venv/bin/python -m vocal_practice onboard \
  --title "<song title>" --artist "<artist>" --song-id "<slug>" \
  [--folder "<local_folder>"] [--youtube "<url>"] [--vtt "<vtt_path>"] \
  [--bpm <bpm>] [--key "<key>"]
```

### 4. Launch Interactive Studio UI
```bash
.venv/bin/python -m vocal_practice ui --port 8765
```
Open `http://127.0.0.1:8765/ui/` for waveform scrubbing, synced MV/Live/Backing playback, sentence A-B looping, dual-track pitch/dynamics overlay, and the cross-song bottleneck dashboard.
