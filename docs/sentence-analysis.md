# 逐句練習分析

將官方動態歌詞 MV 嘅 WebVTT 字幕切成句，再用**一個常數時間偏移**對到個人錄音時間軸。呢套段落標籤係按歌詞結構推斷，**唔會覆蓋** `data/songs/zai-ye-li-tiao-wu.json` 嘅粗分段。

## 跑

時間窗（唔使音檔）：

```bash
python3 -m vocal_practice sentences windows --take 1202
python3 -m vocal_practice sentences windows --offset 5.596
```

有本地 WAV 先量句頭／尾音／句中斷（**唔好**把個人錄音 commit 入 repo）：

```bash
python3 -m vocal_practice sentences analyze \
  --take 1202 \
  --audio /path/to/local-take.wav \
  --format md \
  --out-md /tmp/sentence-report.md \
  --out-json /tmp/sentence-report.json
```

無音檔、只出時間同「未能判斷」：

```bash
python3 -m vocal_practice sentences analyze --take 1202 --allow-missing-audio --format md
```

`--offset` 係參數，唔好寫死喺程式入面。Take 1202 量到 **+5.596s**（錄音遲過 MV），寫喺 `data/lyrics/zai-ye-li-tiao-wu.sentence-profile.json`。你軸 100.0–118.8s 停唱／講話**唔會**加第二個偏移；伴奏繼續。

## 每句輸出

- MV 秒、你嘅秒、段內秒（該推斷段落開頭 = 0.0s）
- 句頭輕重（頭 0.3s vs 句中 40–70% 嘅 RMS dB）
- 尾音淡出秒數；`< 0.12s` 標急收
- 句中長於 0.25s 嘅無聲斷
- 心得釘選：第 1 條釘第一句；第 3 條釘所有含「跳舞」嘅句

## 音高政策

即使 JSON 用 `--include-pitch-stats` 存咗逐句 cents，Markdown **唔會**寫偏低／偏高／跑調。Take 1202 嘅逐句中位多數偏負，但同全曲折叠後中位接近 0 衝突，key 亦未定。

## 同樣本 JSON 分段嘅分別

| 來源 | 分段 |
|---|---|
| `data/songs/zai-ye-li-tiao-wu.json`（Phase 1 樣本） | 主歌一 9.0–30.23、主歌二 30.23–52.33、副歌 52.33–113.35、主歌三 113.35–134.97 |
| 逐句分析（歌詞結構推斷） | 主歌1 9.0、副歌1 52.33、主歌2 113.35、副歌2 134.97、副歌3 177.12 |

兩套並存。
