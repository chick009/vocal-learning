# 個人聲樂練習與進度追蹤系統

對話優先數據底座（Grok Bot）＋ 聲學分析增強層 ＋ 互動式練唱 UI 嘅第一階段落地，外加一條證明後續階段接得上嘅垂直切片。

呢個倉庫跟 [產品提案](docs/proposal.md) 嘅 Phase 1 必守原則嚟做：UI-Ready JSON contract、受控弱點標籤、錄音衛生、檔名同段落相對時間基準。Phase 2／3 只做骨架，唔假裝已經完成路線圖。

## 點樣對應路線圖

| 路線圖 | 本倉庫 | 狀態 |
|---|---|---|
| **Phase 1** 數據底座與基礎音訊入庫 | JSON Schema、標籤表、Grok Bot system prompt、錄音衛生、CLI（檔名／schema／WAV 檢查） | 完成 |
| **Phase 2** 聲學分析管線 | 離線 Python：YIN 音高、音分、長音漂移、RMS／動態、onset；可選 CREPE／Demucs／Praat；**逐句分析**（VTT + 常數偏移） | 骨架可用；重型模型非硬依賴 |
| **Phase 3** 互動式練唱 UI | 本地單曲頁：練前提示、紅黃綠段落地圖、takes＋markers、音高／響度圖 | 骨架；未做三軌播放器／全局儀表板／A-B |

## 快速開始

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
# 若 vocalctl 唔喺 PATH：python3 -m vocal_practice
```

示範 CLI 同分析管線（會產生**合成** WAV，並把真實量度寫回夾具 JSON）：

```bash
python3 -m vocal_practice filename validate zai-ye-li-tiao-wu_chorus_20261128_t01.m4a
vocalctl filename normalize --song-id "在夜里跳舞" --section chorus --date 2026-11-28 --take-id t01 --ext m4a
vocalctl song validate
vocalctl empty-metrics
vocalctl stack
vocalctl fixtures build
vocalctl audio check data/recordings/fixture-a4-drift_sustain_20261209_t01.wav
vocalctl analyze data/recordings/fixture-a4-drift_sustain_20261209_t01.wav \
  --song data/songs/fixture-a4-drift.json --take-id t01 --bpm 60 --sample-data
python3 -m vocal_practice sentences windows --take 1202
python3 -m vocal_practice sentences analyze --take 1202 --allow-missing-audio --format md
```

逐句分析細節見 [docs/sentence-analysis.md](docs/sentence-analysis.md)。Take 1202 嘅偏移係 `--offset`／profile 參數（量到 +5.596s），唔好把個人錄音或 MV／Live 音檔 commit 入庫。

本地 UI（瀏覽器打開印出嘅網址）：

```bash
python3 -m vocal_practice ui --port 8765
```

## 目錄

- `schemas/song.schema.json` — UI-Ready 單曲 contract（對應提案第 5 節，含 `acoustic_metrics` 同 `curve_data_uri`）
- `docs/curves.schema.json` — 逐幀 `*_curves.json`
- `taxonomy/weakness_tags.json` — 受控弱點標籤
- `docs/recording-hygiene.md` — 錄音衛生、檔名、時間基準、保留原文／原檔
- `docs/grok-bot-system-prompt.md` — 把口語筆記＋錄音整理成符合 contract 嘅紀錄
- `src/vocal_practice/` — CLI 同分析骨架
- `data/songs/zai-ye-li-tiao-wu.json` — 單依純《在夜里跳舞》樣本（課堂筆記原文；**無捏造聲學數字**；粗分段保留，唔被逐句歌詞結構分段覆蓋）
- `data/lyrics/` — 官方繁中字幕 WebVTT 同逐句 profile（段落推斷、Take 1202 偏移）
- `docs/sentence-analysis.md` — 逐句 CLI、時間基準、音高政策
- `data/songs/fixture-a4-drift.json` — 合成長音夾具，用來跑管線同畫圖
- `ui/` — Phase 3 單曲工作區

## 檔名同時間基準

```
{song_id}_{section}_{YYYYMMDD}_{take_id}.{ext}
```

`song_id` 同 `section` 只用小寫同 hyphen。所有 marker 同曲線秒數以**該段落開頭 = 0.0s**。

## 弱點標籤

只准用：`breath_support`、`breath_short`、`throat_tension`、`passaggio_break`、`pitch_flat`、`pitch_sharp`、`timing_drag`、`timing_rush`、`dynamics_flat`、`diction`、`airy_closure`、`spectral_harshness`。

前八個來自提案第 7 節；其餘來自第 5 節例子同第 4 節分析模組（搶拍、氣聲閉合、頻譜刺耳）。Grok Bot 唔可以自創 tag。

## 聲學指標政策

分析管線**唔會發明數字**。計到先寫；計唔到就 `null`，並在 `unavailable_reasons` 講原因。例如：

- 沒有參考人聲／伴奏 → `alignment_offset_ms`、`ref_dynamic_gap_db` 為 null
- 沒有 Praat／Parselmouth → `hnr_db` 為 null
- 沒有 4–8 Hz 週期調制 → `vibrato_rate_hz` 為 null
- Demucs 未安裝或未開啟 → 跳過人聲分離，唔當硬錯誤

預設音高追蹤係 NumPy YIN。若環境裝到 CREPE 會優先用。RMVPE／Demucs 同樣列在 `vocalctl stack`，缺就跳過。

## 樣本資料

- 單依純《在夜里跳舞》用 2026-11-28 課堂筆記原文。未附真實錄音，所以 `acoustic_metrics` 全部 null（`no_audio_attached`）。公開 BPM／調性只作歌曲 metadata，唔係 take 成績。逐句分析用另一套**歌詞結構推斷**分段（主歌1／副歌1／主歌2／副歌2／副歌3），同呢份樣本 JSON 嘅粗分段並存。
- `fixture-a4-drift` 係合成 A4 長音，刻意下行約 50 cents，方便驗證管線。UI 會標「樣本」。

## 尚未完成（刻意留空）

- MV／Live 人聲分離同 DTW／cross-correlation 自動對齊（逐句分析只用常數偏移，唔做動態對齊）
- 以伴奏 beat grid 計搶／拖拍（而家只有段落 0.0 起嘅等間隔拍點估計，無 BPM 就 null）
- HNR／Jitter／Shimmer／spectral tilt 完整發聲質感模組（需 Praat）
- 跨歌曲弱點畫像、RPE × 音準三軸趨勢
- 三軌同步播放器、波形點擊跳轉、Baseline vs Best A/B
- Grok Bot 線上對話接線（本倉庫只提供 system prompt 同 JSON contract）

## 授權同私隱

練習錄音同口語筆記屬於私人語料。呢個 draft repo 只放 schema、工具同標明嘅樣本；唔好提交未經同意嘅真實演唱檔。
