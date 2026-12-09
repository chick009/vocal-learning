# 錄音採集衛生（第一階段必守）

呢份規範確保第一階段入庫嘅錄音，之後可以俾聲學分析層（Phase 2）用。Grok Bot 同 CLI 都要跟。

## 檔名

強制格式（全小寫、用連字號，**唔好**喺 `song_id` 或 `section` 入面用底線）：

```
{song_id}_{section}_{YYYYMMDD}_{take_id}.{ext}
```

例子：`zai-ye-li-tiao-wu_chorus_20261128_t01.m4a`

| 欄位 | 規則 |
|---|---|
| `song_id` | `[a-z0-9]+(-[a-z0-9]+)*`，同 JSON `song.id` 一致 |
| `section` | 段落 slug，例如 `verse1`、`chorus`、`bridge`，同 `sections[].id` 去掉 `sec_` 前綴後一致 |
| `YYYYMMDD` | take 日期，同 JSON `takes[].date`（`YYYY-MM-DD`）對齊 |
| `take_id` | `t` + 至少兩位數字，例如 `t01`、`t03` |
| `ext` | `wav` `flac` `aiff` `aif`（建議原檔）或 `m4a` `mp3` `ogg` `caf` |

CLI：`vocalctl filename validate` / `vocalctl filename normalize`。

## 時間基準

所有 marker 秒數、聲學曲線、onset，一律以 **該段落開頭 = 0.0s**。唔好用整首歌 MV 嘅絕對時間去標個人 take。MV／Live／伴奏嘅絕對時間只寫入 `sync_timestamps_sec`。

## 收音

1. **戴耳機聽伴奏**，只錄乾人聲（dry vocal）。
2. 固定收音距離，咪高峰唔好貼嘴到爆音。
3. **關閉**過度降噪、美聲、變聲、自動調音。
4. 建議 44.1 kHz 或 48 kHz、單聲道、峰值留至少 3 dB headroom。
5. 如果真係無辦法、要用手機外放伴奏：Metadata 必須標 `has_backing_bleed: true`，等後端可以觸發可選嘅人聲分離（Demucs，**非硬依賴**）。

CLI：`vocalctl audio check` 會報取樣率、聲道、時長、削波。

## 保留原檔同原文

- **永遠保留**口語／筆記 `raw_text`，唔好只存摘要。
- **永遠保留**未經二次轉碼壓縮嘅原始錄音。若要轉 WAV 做分析，JSON 用 `audio_file` 指分析檔、`original_audio_file` 指原檔。
- 聲學數字只可以由分析管線寫入。Bot **唔可以估** `acoustic_metrics`。計唔到就留 `null`，並喺 `unavailable_reasons` 寫原因。
