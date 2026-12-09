產品提案：個人聲樂練習與進度追蹤系統（含聲學分析增強層）
核心架構： 對話優先數據底座（Grok Bot）＋ 聲學分析增強層（Audio Intelligence Pipeline）→ 互動式練唱 UI
1. 執行摘要
日常練唱會產生大量多模態素材——原曲 MV、Live 版本、MP3 伴奏、分段錄音與主觀體感筆記——但這些資料往往散落於不同工具與資料夾中，導致兩個核心痛點：第一，主觀聽覺容易出現「聽慣自己聲音」的盲點，難以精準判斷微細音準、節奏與動態落差；第二，零碎筆記與錄音缺乏結構化對齊，相同技術瓶頸容易在不同歌曲間反覆出現。
本提案設計一套結合「主觀語意紀錄」與「客觀聲學分析」的個人聲樂進度追蹤系統，核心原則是以歌曲段落與時間軸為基準，全面對齊五類素材。系統前期以 Grok Bot 作為零摩擦入口，將口語心得與錄音整理為 UI-Ready 數據；同時導入聲學分析增強層（Acoustic Intelligence Layer），對原唱參考與個人錄音自動提取音高、動態、節奏與發聲質感數據，讓「體感筆記」與「客觀聲學證據」在未來 UI 上交叉驗證，形成可量化的聲樂迭代閉環。
2. 核心素材盤點與雙重價值轉化
五類現有素材將同時驅動「語意整理」與「聲學運算」兩條管線：
| 輸入素材 | 語意層價值（Grok Bot 整理） | 聲學分析層價值（自動化訊號提取） |
|---|---|---|
| 原曲 MV 版 | 紀錄目標音色、商業製作細節與編曲重點 | 人聲分離（Stem Separation）後作為基準音高線（Reference Pitch）與動態輪廓 |
| Live Version | 標註現場換氣點、咬字改動與即興演繹（Ad-libs） | 拆出現場純人聲，對比原唱 Live 與 MV 的音準寬容度、氣息停頓與強弱張力 |
| MP3 伴奏檔 | 作為段落切分與 A-B Loop 的時間軸錨點 | 提取 BPM／Beat Grid 與音訊指紋，用於自動時間對齊（Auto-Sync）與拍點偏差計算 |
| 個人段落錄音 | 串連跨時間 Take 歷史，標註 Baseline 與 Best | 提取波形、音高偏差、長音穩度、震音特徵、響度動態與喉部擠卡指標 |
| 個人心得 Notes | 結構化為練前提示、修正指令與標準化弱點標籤 | 與同秒數的客觀聲學異常自動關聯（例如將「覺得喉嚨緊」對照頻譜緊繃數據） |
3. 系統架構：雙層數據引擎
為兼顧練唱當下的極低紀錄阻力與日後 UI 的專業視覺化能力，系統採雙層並行數據架構：
 * 第一層——語意與進度數據（Grok Bot 層）： 透過對話輸入錄音與口語感想，由 Bot 自動提取練前提示、段落狀態、Session Context（開聲狀態、疲勞度、RPE 費力感）、時間軸文字標記與標準化弱點標籤。
 * 第二層——聲學分析增強層（Audio Intelligence 層）： 針對入庫的伴奏、參考人聲與個人錄音，執行自動化批次訊號處理。小體積摘要指標（如平均音準偏差、動態範圍、穩度評分）直接回寫至主數據結構；高頻時間序列數據（如逐幀波形與音高曲線）另存為輕量 JSON 供前端按需載入，避免主檔膨脹。
4. 聲學分析增強層詳細設計
聲學分析層負責將原始音檔轉化為五組具備聲樂指導意義的客觀指標，並建立主觀體感 × 客觀聲學的交叉診斷能力。
4.1 五大核心分析模組
| 分析模組 | 提取指標 | 建議技術棧 | 實際練唱診斷用途 |
|---|---|---|---|
| 人聲分離與自動對齊 | 純人聲軌、段落偏移秒數（Offset）、時間映射曲線 | Demucs (HTDemucs) / BS-RoFormer ＋ Cross-Correlation / DTW | 從 MV／Live 抽出純人聲作標準答案；若個人錄音混入喇叭伴奏漏音，先分離再分析；自動將個人 Take 對齊伴奏時間軸 |
| 音準與震音追蹤 | 逐幀基頻 f_0、音分偏差（Cents Error）、長音漂移度、震音頻率（Hz）與幅度（Cents） | RMVPE / CREPE（神經網路基頻提取） | 抓出「微偏低 15–25 cents」但自己聽不出的盲點；檢視長音尾段是否因氣息不足而跌音；觀察震音是否均勻自然 |
| 響度與動態鋪排 | 瞬時響度（LUFS / RMS dB）、動態跨度（Dynamic Range）、句頭／句尾能量斜率 | librosa / pyloudnorm | 比較自己與原唱 Live 的強弱對比——辨識是否「由頭唱到尾一樣大聲」導致聽感平淡 |
| 律動與拍點精準度 | 起音時間（Vocal Onset）、相對伴奏拍點毫秒差（ms）、搶拍／拖拍分佈 | librosa / madmom Beat & Onset Tracking | 量化慢歌拖拍或快歌搶拍習慣，確認律動感（Groove）落差來源 |
| 發聲質感與擠卡代理指標 | 諧噪比（HNR，氣聲程度）、微擾度（Jitter / Shimmer）、頻譜質心與斜率（Spectral Centroid / Tilt） | Parselmouth (Praat) / librosa | HNR 過低反映聲帶閉合不足（漏氣）；高音區高頻能量突增配搭 Jitter 上升，往往對應喉位上提或扯喉擠卡 |
4.2 主觀體感 × 客觀聲學交叉驗證機制
單看聲學數據容易忽略身體代償，單看主觀感覺又容易產生盲點，系統透過兩者交叉比對產生真正高價值的洞察：
 * 真進步確認： 音準偏差維持低位（如 < ± 15 cents）＋ 費力評分 RPE 由 8 降至 5 → 技術真正內化。
 * 隱性盲點揭露： 自評覺得唱得順（RPE 低）但長音尾段持續掉音或動態跨度過窄 → 提示耳朵適應盲點，列入下次 Focus。
 * 發聲代償預警： 音準達標但高頻刺耳度（Spectral Tilt）與 RPE 同步飆升 → 屬於「硬頂上去的音準」，標記為高風險不穩定狀態而非真正過關。
5. 面向 UI 的六大核心數據模組
整合聲學分析增強層後，前端 UI 將由以下六組標準化數據直接驅動：
 * 練前提示卡（Pre-Practice Brief）： 本次 Focus（結合上次心得與聲學弱項自動生成）、上次練習摘要、具體發聲動作指令。
 * 歌曲拆解與三軌對照（Section Map & Reference Diff）： 段落熟練度色塊（紅／黃／綠）、MV／Live／伴奏同步時間錨點、附帶換氣點與 MV vs. Live 差異註解的歌詞。
 * 播放器與時間軸標記（Player & Take Metadata）： 個人錄音的時間軸釘選筆記、Session Context（開聲／疲勞度／RPE／過關）、以及 Baseline／Breakthrough／Current Best 里程碑標記。
 * 聲學視覺化疊層（Acoustic Visual Overlay — 新增核心模組）：
   * 雙軌音高疊圖（Pitch Overlay）： 將個人音高線疊在 MV／Live 純人聲參考線上，標示超標偏差區間（如 > ± 25 cents 亮紅）。
   * 動態包絡對比圖（Dynamics Envelope）： 並列顯示個人與原唱的強弱起伏曲線。
   * 聲學體檢摘要卡（Take Acoustic Score Card）： 單次錄音的音準達標率、長音穩度、動態跨度、平均搶／拖拍毫秒與氣聲／閉合度指數。
 * 進步趨勢分析（Progress Analytics）： 同一段落的「RPE 省力曲線 × 音準達標率 × 穩定命中率」三軸趨勢圖，以及生疏提醒。
 * 跨歌曲弱點畫像（Vocal Bottleneck Profile）： 全局標準化弱點 Tag 排行與月度趨勢，並結合聲學數據歸納跨歌曲的「高危音域／母音失誤區（Trigger Zones）」。
UI-Ready 單曲數據結構範例（含聲學分析層）
主檔保存摘要與 UI 綁定欄位，高頻逐幀曲線則透過 curve_data_uri 掛載，確保頁面載入流暢：
{
  "song": {
    "id": "song_001",
    "title": "範例歌曲",
    "target_key": "Original",
    "bpm": 74,
    "overall_mastery": 68,
    "pre_practice_brief": {
      "focus": [
        "Bridge 14 秒高音維持氣息下沉，修正尾段偏低 22 cents 的問題",
        "副歌第二句拉大強弱對比（目前動態比原唱 Live 窄 4.5 dB）"
      ],
      "last_recap": "喉部費力感由 RPE 8 降至 6，音準達標率升至 86%，尾音支撐為最後卡點。"
    }
  },
  "sections": [
    {
      "id": "sec_bridge",
      "name": "Bridge",
      "status": "yellow",
      "sync_timestamps_sec": {
        "mv": [142.0, 168.0],
        "live": [155.5, 183.0],
        "backing": [140.0, 166.0]
      },
      "mv_vs_live_notes": "Live 版於 162s 提早半拍換氣，以強混音推高音；動態起伏比 MV 更強烈。",
      "consistency_rate": 0.6,
      "latest_rpe": 6,
      "milestone_takes": {
        "baseline": "song001_bridge_20261201_t01.m4a",
        "current_best": "song001_bridge_20261209_t03.m4a"
      },
      "takes": [
        {
          "id": "t03",
          "date": "2026-12-09",
          "audio_file": "song001_bridge_20261209_t03.m4a",
          "warmed_up": true,
          "vocal_fatigue": 2,
          "effort_rpe": 6,
          "passed": true,
          "markers": [
            {
              "sec": 14.2,
              "lyric": "高音長音句尾",
              "tags": ["throat_tension", "breath_short", "pitch_flat"],
              "note": "尾段支撐略鬆，喉位有輕微上提",
              "fix": "前一個字微收音量留氣，保持口腔空間"
            }
          ],
          "acoustic_metrics": {
            "alignment_offset_ms": -35,
            "pitch_in_tune_pct": 86.4,
            "mean_abs_cents_error": 14.8,
            "sustain_pitch_drift_cents": -22.0,
            "vibrato_rate_hz": 5.6,
            "dynamic_range_db": 11.2,
            "ref_dynamic_gap_db": -4.5,
            "avg_timing_offset_ms": 18,
            "hnr_db": 16.4,
            "tension_flag_windows": [
              { "start_sec": 13.8, "end_sec": 15.1, "reason": "pitch_sag_and_spectral_harshness" }
            ],
            "curve_data_uri": "analytics/song001_bridge_20261209_t03_curves.json"
          }
        }
      ]
    }
  ]
}

6. 聲樂進步衡量框架
系統透過五個維度全面追蹤成長，將主觀體感與聲學數據互為印證：
| 評估維度 | 核心觀察指標 | 數據來源 | 診斷價值 |
|---|---|---|---|
| 穩定度（Consistency） | 目標難點連續嘗試的過關命中率（如 4/5） | Grok Bot | 區分「偶然唱到」與「穩定掌握」 |
| 省力效率（Effort / RPE） | 唱完的費力評分（1–10）與氣息餘量 | Grok Bot | 捕捉隱性成長——音高不變但更輕鬆即是突破 |
| 客觀聲學精準度 | 音準達標率（%）、音分偏差（Cents）、長音漂移、搶／拖拍（ms） | 聲學分析層 | 消除聽覺適應盲點，精準抓出微細跑音與拍子問題 |
| 動態與發聲健康度 | 動態跨度（dB）與原唱落差、HNR 閉合度、擠卡異常區間 | 聲學分析層 | 避免「硬頂音準」造成聲帶代償，提升音樂張力 |
| 續航與藝術演繹 | 分段轉全曲 One-Take 的崩潰點推移、對 MV／Live 語氣細節的掌控 | 雙層結合 | 檢驗實戰體力分配與表演感染力 |
7. 數據與音訊治理規範（第一階段必守原則）
為確保早期透過 Grok Bot 收集的錄音日後能順利跑出高品質聲學數據，第一階段除數據結構規範外，必須同步落實音訊採集衛生：
 * 鎖定標準弱點詞庫（Controlled Tag Taxonomy）： 在 Bot Prompt 寫死標準化英文 tags（如 breath_support、throat_tension、passaggio_break、pitch_flat、pitch_sharp、timing_drag、dynamics_flat、diction），防止統計圖表碎片化。
 * 錄音採集衛生（確保聲學分析可用）： 練習錄音盡量戴耳機聽伴奏、只錄乾人聲（Dry Vocal），並保持固定收音距離與無過度降噪／變聲濾鏡；若無法避免手機外放伴奏，則於 Metadata 標記 has_backing_bleed: true，讓後端管線自動觸發人聲分離前處理。
 * 保留原始語料與無損原檔： 永遠保留原始口語 raw_text 與未經二次轉碼壓縮的原始錄音檔，以便未來更換更精準的基頻或發聲模型（如新一代 Pitch/Vocal Quality 模型）時能無痛重算（Backfill）。
 * 統一命名與時間基準： 強制統一檔名（{song_id}_{section}_{YYYYMMDD}_{take_id}.{ext}），所有 markers 與聲學曲線秒數一律以「該段落開頭 0.0s」對齊，杜絕波形與曲線錯位。
8. 分階段實施路線圖
第一階段：數據底座與基礎音訊入庫（第 1–2 週）
 * 定案標準弱點標籤表、錄音衛生規範與 UI-Ready JSON Contract。
 * 建立 Grok Bot 對話管線，開始零阻力紀錄日常練唱 Take、Session Context 與時間軸筆記。
 * （可選輕量腳本）建立自動檔名規範化與基礎音檔檢查（取樣率、音量削波檢查）。
第二階段：聲學分析管線建置（第 3–4 週）
 * 搭建離線 Python 批次分析腳本：整合 Demucs（參考人聲分離）、RMVPE / CREPE（音高提取）、librosa / Parselmouth（動態、拍點與 HNR／頻譜特徵）。
 * 對第一階段累積的所有錄音自動回填 acoustic_metrics 與逐幀曲線檔（*_curves.json），並讓 Grok Bot 在生成練前提示時能直接引用客觀聲學摘要。
第三階段：互動式練唱 UI 落地（第 5–7 週）
 * 建立 Web 前端直接消費雙層數據：實作全局弱點儀表板、單曲工作區（練前提示卡＋段落熱力圖＋標註歌詞）與專業三軌同步播放器。
 * 在播放器上整合波形圖、個人 vs. 原唱音高疊圖、動態包絡曲線、點擊時間軸筆記跳轉，以及 Baseline vs. Current Best 一鍵 A/B 對比。
如果你準備好推進，下一步想先落實 Grok Bot 的完整 System Prompt＋標準 Tag 詞庫，還是先設計 聲學分析層的 Python 處理管線架構？
