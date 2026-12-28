const STATUS_ZH = { red: "紅 · 未過關", yellow: "黃 · 練習中", green: "綠 · 穩定" };
const NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];

const state = {
  songList: [],
  payload: null, // enriched API response for current song
  sectionId: null,
  takeIndex: 0,
  curves: null,
  refCurves: null,
  activeTrack: "take",
  playbackRate: 1,
  // loopA / loopB are always stored in singer-timeline seconds for cross-track consistency
  loopA: null,
  loopB: null,
  loopEnabled: false,
  selectedTags: new Set(),
  sentenceFilter: "all",
  dashboard: null,
};

let pendingMetadataHandler = null;
let rafId = null;
const curveCacheCanvas = document.createElement("canvas");
let curveCacheValid = false;

const el = {
  select: document.getElementById("song-select"),
  banner: document.getElementById("sample-banner"),
  sourceBadge: document.getElementById("song-source-badge"),
  meta: document.getElementById("song-meta"),
  recap: document.getElementById("last-recap"),
  focus: document.getElementById("focus-list"),
  coachInsights: document.getElementById("coach-insights"),
  drillSentences: document.getElementById("drill-sentences"),
  map: document.getElementById("section-map"),
  milestoneAb: document.getElementById("milestone-ab"),
  btnBaseline: document.getElementById("btn-baseline"),
  btnBest: document.getElementById("btn-best"),
  takeSelect: document.getElementById("take-select"),
  takes: document.getElementById("takes"),
  chart: document.getElementById("chart"),
  caption: document.getElementById("chart-caption"),
  metricsGrid: document.getElementById("metrics-grid"),
  refBadges: document.getElementById("ref-summary-badges"),
  audio: document.getElementById("studio-audio"),
  btnPlay: document.getElementById("btn-play"),
  playTime: document.getElementById("play-time"),
  btnSetA: document.getElementById("btn-set-a"),
  btnSetB: document.getElementById("btn-set-b"),
  btnLoopToggle: document.getElementById("btn-loop-toggle"),
  btnLoopClear: document.getElementById("btn-loop-clear"),
  loopStatus: document.getElementById("loop-status"),
  tagPicker: document.getElementById("tag-picker"),
  quickForm: document.getElementById("quick-log-form"),
  logFeedback: document.getElementById("log-feedback"),
  sentMeta: document.getElementById("sentence-meta"),
  sentWrap: document.getElementById("sentence-table-wrap"),
  dashBottlenecks: document.getElementById("dash-bottlenecks"),
  dashTriggers: document.getElementById("dash-triggers"),
  dashTrends: document.getElementById("dash-trends"),
};

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function midiToNote(midi) {
  const m = Math.round(midi);
  const oct = Math.floor(m / 12) - 1;
  return `${NOTE_NAMES[((m % 12) + 12) % 12]}${oct}`;
}

function fmtTime(pair) {
  if (!pair || pair[0] == null) return "—";
  const end = pair[1] == null ? "?" : Number(pair[1]).toFixed(1);
  return `${Number(pair[0]).toFixed(1)}–${end}s`;
}

function currentSection() {
  const doc = state.payload && state.payload.document;
  if (!doc || !doc.sections.length) return null;
  return doc.sections.find((s) => s.id === state.sectionId) || doc.sections[0];
}

function currentTake() {
  const sec = currentSection();
  if (!sec || !sec.takes.length) return null;
  return sec.takes[Math.min(state.takeIndex, sec.takes.length - 1)] || sec.takes[0];
}

function currentTakeExtra() {
  const sec = currentSection();
  const take = currentTake();
  if (!sec || !take || !state.payload) return null;
  const extras = state.payload.take_extras || {};
  return extras[take.audio_file] || extras[`${sec.id}_${take.id}`] || null;
}

function currentOffsetSec() {
  const extra = currentTakeExtra();
  if (extra && extra.sentences && extra.sentences.alignment) {
    return Number(extra.sentences.alignment.his_vs_mv_sec || 0);
  }
  if (state.refCurves && state.refCurves.offset_sec != null) {
    return Number(state.refCurves.offset_sec);
  }
  return 0;
}

function toTrackTime(singerSec) {
  const off = currentOffsetSec();
  return state.activeTrack === "take" ? Math.max(0, singerSec) : Math.max(0, singerSec - off);
}

function toSingerTime(trackSec) {
  const off = currentOffsetSec();
  return state.activeTrack === "take" ? Math.max(0, trackSec) : Math.max(0, trackSec + off);
}

async function fetchJson(url) {
  try {
    const res = await fetch(url);
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

/* ---- TABS ---- */
async function switchTab(target) {
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === target));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
  const panel = document.getElementById(`tab-${target}`);
  if (panel) panel.classList.remove("hidden");
  if (target === "dashboard") {
    await loadDashboard();
  } else if (target === "sentences") {
    renderSentencesTab();
  } else if (target === "workspace") {
    drawCurves();
  }
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

/* ---- RENDER WORKSPACE ---- */
function renderBrief() {
  const doc = state.payload.document;
  const song = doc.song;
  const bits = [
    song.artist && song.title ? `${song.artist}《${song.title}》` : song.title,
    song.target_key ? `調 ${song.target_key}` : null,
    song.bpm != null ? `${song.bpm} BPM` : null,
    song.overall_mastery != null ? `熟練度 ${song.overall_mastery}%` : "熟練度未計",
  ].filter(Boolean);
  el.meta.textContent = bits.join(" · ");
  el.recap.textContent = song.pre_practice_brief.last_recap;
  el.focus.replaceChildren(
    ...song.pre_practice_brief.focus.map((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      return li;
    }),
  );
  el.banner.classList.toggle("hidden", !doc.sample_data);
  el.sourceBadge.textContent = state.payload.source === "local" ? "本地真實紀錄" : "倉庫樣本";
  el.sourceBadge.className = `pill ${state.payload.source === "local" ? "green" : "yellow"}`;
}

function renderCoach() {
  const extra = currentTakeExtra();
  const coachBundle = (extra && extra.coach) || state.payload.latest_coach;
  const coach = coachBundle && coachBundle.coach;
  if (!coach) {
    el.coachInsights.innerHTML = "<p class='hint'>未有足夠數據進行主觀 × 客觀交叉診斷。</p>";
    el.drillSentences.innerHTML = "";
    return;
  }

  const insights = coach.insights || [];
  if (insights.length) {
    el.coachInsights.innerHTML = insights
      .map(
        (ins) => `
      <div class="insight-box ${esc(ins.kind)}">
        <strong>${esc(ins.title_zh)}</strong>
        <span>${esc(ins.detail_zh)}</span>
      </div>`,
      )
      .join("");
  } else {
    el.coachInsights.innerHTML = "<p class='hint'>目前未觸發異常預警；持續累積多幾個 take 可自動追蹤 RPE × 聲學趨勢。</p>";
  }

  const drills = coach.top_drill_sentences || [];
  if (drills.length) {
    el.drillSentences.innerHTML =
      "<p class='hint' style='margin:8px 0 4px;'>今日最值得 A-B Loop 嘅 3 句：</p>" +
      drills
        .map(
          (d) => `
        <div class="drill-item">
          <div>
            <strong>第 ${esc(d.i)} 句「${esc(d.lyric)}」</strong>
            <div class="hint">${esc((d.reasons || []).join(" · "))}</div>
          </div>
          <button type="button" class="btn-sm js-loop-btn" data-loop-start="${esc(d.his_start)}" data-loop-end="${esc(d.his_end)}">🔁 Loop</button>
        </div>`,
        )
        .join("");
  } else {
    el.drillSentences.innerHTML = "";
  }
}

function clearLoopState() {
  state.loopA = null;
  state.loopB = null;
  state.loopEnabled = false;
  updateLoopUI();
}

function renderMap() {
  const doc = state.payload.document;
  el.map.replaceChildren(
    ...doc.sections.map((section) => {
      const node = document.createElement("button");
      node.type = "button";
      node.className = `sec ${section.status}${section.id === state.sectionId ? " active" : ""}`;
      const rpeTxt = section.latest_rpe != null ? ` · RPE ${section.latest_rpe}` : "";
      node.innerHTML = `<strong>${esc(section.name)}</strong><small>${esc(STATUS_ZH[section.status] || section.status)}${esc(rpeTxt)}<br>MV ${esc(fmtTime(section.sync_timestamps_sec && section.sync_timestamps_sec.mv))} · ${esc(section.takes.length)} take(s)</small>`;
      node.addEventListener("click", () => {
        el.audio.pause();
        state.sectionId = section.id;
        state.takeIndex = Math.max(0, section.takes.length - 1);
        clearLoopState();
        renderAll();
      });
      return node;
    }),
  );

  const sec = currentSection();
  const ms = sec && sec.milestone_takes;
  const hasBoth = ms && ms.baseline && ms.current_best;
  el.milestoneAb.classList.toggle("hidden", !hasBoth);
}

function renderTakeSelector() {
  const sec = currentSection();
  if (!sec || !sec.takes.length) {
    el.takeSelect.replaceChildren();
    return;
  }
  el.takeSelect.replaceChildren(
    ...sec.takes.map((t, i) => {
      const opt = document.createElement("option");
      opt.value = String(i);
      opt.textContent = `${t.date} · ${t.id}${t.effort_rpe != null ? ` (RPE ${t.effort_rpe})` : ""}`;
      opt.selected = i === state.takeIndex;
      return opt;
    }),
  );
}

function renderTakes() {
  const sec = currentSection();
  if (!sec || !sec.takes.length) {
    el.takes.innerHTML = "<p class='hint'>此段尚未有 take。</p>";
    return;
  }
  const take = currentTake();
  const session = [
    take.date,
    take.id,
    take.audio_present === false ? "無音檔（檔名佔位）" : take.audio_file,
    take.effort_rpe != null ? `RPE ${take.effort_rpe}` : "RPE 未記",
    take.vocal_fatigue != null ? `疲勞 ${take.vocal_fatigue}` : null,
    take.passed === true ? "過關 ✓" : take.passed === false ? "未過關" : null,
    take.has_backing_bleed ? "有伴奏漏音" : "乾人聲",
  ]
    .filter(Boolean)
    .join(" · ");

  const markers = (take.markers || [])
    .map((marker) => {
      const tags = (marker.tags || []).map((tag) => `<span class="tag">${esc(tag)}</span>`).join("");
      const lyric = marker.lyric ? `「${esc(marker.lyric)}」 ` : "";
      const fix = marker.fix ? `<div class="hint">修正：${esc(marker.fix)}</div>` : "";
      const secNum = Number(marker.sec || 0);
      return `<div class="marker-row js-seek-row" data-seek="${esc(secNum)}">
        <strong>${esc(secNum.toFixed(1))}s</strong> ${lyric}${esc(marker.note)}
        <div class="tags">${tags}</div>${fix}
      </div>`;
    })
    .join("");

  el.takes.innerHTML = `
    <div class="take">
      <p class="hint">${esc(session)}</p>
      <div class="raw">${esc(take.raw_text || "(無文字筆記)")}</div>
      ${markers || "<p class='hint'>尚未有時間軸標記，可喺右邊快速釘選。</p>"}
    </div>`;
}

function renderMetricsGrid() {
  const take = currentTake();
  const metrics = take && take.acoustic_metrics;
  const extra = currentTakeExtra();
  const vq = extra && extra.coach && extra.coach.voice_quality;
  const refSum = extra && extra.coach && extra.coach.reference_summary;

  if (!metrics) {
    el.metricsGrid.innerHTML = "<p class='hint'>無 acoustic_metrics。</p>";
    el.refBadges.innerHTML = "";
    return;
  }

  const tiles = [
    { k: "音準達標率 (±25¢)", v: metrics.pitch_in_tune_pct, unit: "%", key: "pitch_in_tune_pct" },
    { k: "平均音分誤差", v: metrics.mean_abs_cents_error, unit: "¢", key: "mean_abs_cents_error" },
    { k: "長音尾段漂移", v: metrics.sustain_pitch_drift_cents, unit: "¢", key: "sustain_pitch_drift_cents" },
    { k: "動態跨度", v: metrics.dynamic_range_db, unit: " dB", key: "dynamic_range_db" },
    { k: "對原唱動態差", v: metrics.ref_dynamic_gap_db, unit: " dB", key: "ref_dynamic_gap_db" },
    { k: "對齊偏移", v: metrics.alignment_offset_ms, unit: " ms", key: "alignment_offset_ms" },
    { k: "線條連貫度", v: vq ? vq.legato_continuity_score : null, unit: "/100", key: "legato" },
    { k: "頻譜傾斜 (擠卡代理)", v: vq ? vq.spectral_tilt_db : null, unit: " dB", key: "spectral_tilt" },
    { k: "HNR 氣聲閉合", v: metrics.hnr_db, unit: " dB", key: "hnr_db" },
  ];

  el.metricsGrid.innerHTML = tiles
    .map((t) => {
      const reasons = metrics.unavailable_reasons || {};
      const valStr = t.v != null ? `${Number(t.v).toFixed(1)}${t.unit}` : "—";
      const sub = t.v == null ? reasons.all || reasons[t.key] || "未計" : "";
      return `<div class="metric-tile"><div class="k">${esc(t.k)}</div><div class="v">${esc(valStr)}</div><div class="sub">${esc(sub)}</div></div>`;
    })
    .join("");

  // Reference badges
  const badges = [];
  if (refSum && refSum.transposition && refSum.transposition.semitones_int != null) {
    const st = refSum.transposition.semitones_int;
    badges.push(
      `<span class="pill blue">自動移調對齊 ${esc(st >= 0 ? "+" : "")}${esc(st)} 半音 (${esc((refSum.transposition.confidence * 100).toFixed(0))}%)</span>`,
    );
  }
  if (refSum && refSum.offset) {
    const off = refSum.offset.his_vs_ref_sec;
    badges.push(`<span class="pill">Offset ${esc(off >= 0 ? "+" : "")}${esc(off)}s</span>`);
  }
  if (metrics.pitch_tracker) {
    badges.push(`<span class="pill">Tracker: ${esc(metrics.pitch_tracker)}</span>`);
  }
  el.refBadges.innerHTML = badges.join("");
}

/* ---- AUDIO PLAYER & SYNC ---- */
function getTrackUrl(trackName) {
  const extra = currentTakeExtra();
  const tracks = (state.payload && state.payload.audio_tracks) || {};
  if (trackName === "take") return extra && extra.audio_url;
  return tracks[trackName] || null;
}

function updateTrackButtons() {
  document.querySelectorAll(".btn-track").forEach((btn) => {
    const t = btn.dataset.track;
    const url = getTrackUrl(t);
    btn.disabled = !url;
    btn.classList.toggle("active", t === state.activeTrack);
  });
}

function seekWhenReady(targetTimeSec, autoPlay) {
  const applySeek = () => {
    el.audio.playbackRate = state.playbackRate;
    if (targetTimeSec != null && Number.isFinite(targetTimeSec)) {
      const dur = Number.isFinite(el.audio.duration) ? el.audio.duration : null;
      const clamped = dur != null ? Math.min(Math.max(0, targetTimeSec), Math.max(0, dur - 0.05)) : Math.max(0, targetTimeSec);
      el.audio.currentTime = clamped;
    }
    if (autoPlay) {
      el.audio.play().catch(() => {});
    }
    drawCurves();
  };

  if (pendingMetadataHandler) {
    el.audio.removeEventListener("loadedmetadata", pendingMetadataHandler);
    pendingMetadataHandler = null;
  }

  if (el.audio.readyState >= 1) {
    applySeek();
  } else {
    pendingMetadataHandler = () => {
      pendingMetadataHandler = null;
      applySeek();
    };
    el.audio.addEventListener("loadedmetadata", pendingMetadataHandler, { once: true });
  }
}

function loadActiveAudio(autoPlay = false, targetTimeSec = null) {
  const url = getTrackUrl(state.activeTrack);
  updateTrackButtons();
  if (!url) {
    if (pendingMetadataHandler) {
      el.audio.removeEventListener("loadedmetadata", pendingMetadataHandler);
      pendingMetadataHandler = null;
    }
    el.audio.pause();
    el.audio.removeAttribute("src");
    el.audio.load();
    el.playTime.textContent = "無音檔";
    return;
  }
  const fullUrl = new URL(url, window.location.origin).href;
  const srcChanged = el.audio.src !== fullUrl;
  if (srcChanged) {
    el.audio.src = url;
    el.audio.load();
  }
  seekWhenReady(targetTimeSec, autoPlay);
}

document.querySelectorAll(".btn-track").forEach((btn) => {
  btn.addEventListener("click", () => {
    const nextTrack = btn.dataset.track;
    if (nextTrack === state.activeTrack) return;
    const wasPlaying = !el.audio.paused;
    const singerNow = toSingerTime(el.audio.currentTime || 0);
    state.activeTrack = nextTrack;
    const nextTime = toTrackTime(singerNow);
    loadActiveAudio(wasPlaying, nextTime);
    updateLoopUI();
  });
});

el.btnPlay.addEventListener("click", () => {
  if (!el.audio.src) return;
  if (el.audio.paused) {
    el.audio.playbackRate = state.playbackRate;
    el.audio.play().catch(() => {});
  } else {
    el.audio.pause();
  }
});

function startPlayheadLoop() {
  if (rafId != null) return;
  const tick = () => {
    enforceLoopBounds();
    updateTimeReadout();
    drawCurves();
    if (!el.audio.paused && !el.audio.ended) {
      rafId = window.requestAnimationFrame(tick);
    } else {
      rafId = null;
    }
  };
  rafId = window.requestAnimationFrame(tick);
}

function stopPlayheadLoop() {
  if (rafId != null) {
    window.cancelAnimationFrame(rafId);
    rafId = null;
  }
}

el.audio.addEventListener("play", () => {
  el.btnPlay.textContent = "⏸ 暫停";
  startPlayheadLoop();
});
el.audio.addEventListener("pause", () => {
  el.btnPlay.textContent = "▶ 播放";
  stopPlayheadLoop();
  drawCurves();
});
el.audio.addEventListener("ended", () => {
  el.btnPlay.textContent = "▶ 播放";
  stopPlayheadLoop();
  drawCurves();
});

document.querySelectorAll(".btn-rate").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".btn-rate").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.playbackRate = Number(btn.dataset.rate) || 1;
    el.audio.playbackRate = state.playbackRate;
  });
});

function updateLoopUI() {
  el.btnLoopToggle.textContent = `A-B Loop: ${state.loopEnabled ? "開" : "關"}`;
  el.btnLoopToggle.classList.toggle("active", state.loopEnabled);
  if (state.loopA != null || state.loopB != null) {
    const a = state.loopA != null ? `${toTrackTime(state.loopA).toFixed(1)}s` : "?";
    const b = state.loopB != null ? `${toTrackTime(state.loopB).toFixed(1)}s` : "?";
    el.loopStatus.textContent = `[${a} → ${b}]`;
  } else {
    el.loopStatus.textContent = "";
  }
  drawCurves();
}

el.btnSetA.addEventListener("click", () => {
  state.loopA = toSingerTime(el.audio.currentTime || 0);
  updateLoopUI();
});
el.btnSetB.addEventListener("click", () => {
  state.loopB = toSingerTime(el.audio.currentTime || 0);
  if (state.loopA != null && state.loopB > state.loopA) state.loopEnabled = true;
  updateLoopUI();
});
el.btnLoopToggle.addEventListener("click", () => {
  state.loopEnabled = !state.loopEnabled;
  updateLoopUI();
});
el.btnLoopClear.addEventListener("click", () => clearLoopState());

function enforceLoopBounds() {
  if (state.loopEnabled && state.loopA != null && state.loopB != null && state.loopB > state.loopA) {
    const trackA = toTrackTime(state.loopA);
    const trackB = toTrackTime(state.loopB);
    if (trackB > trackA && el.audio.currentTime >= trackB) {
      el.audio.currentTime = trackA;
    }
  }
}

function updateTimeReadout() {
  const cur = el.audio.currentTime || 0;
  const dur = Number.isFinite(el.audio.duration) ? el.audio.duration : 0;
  el.playTime.textContent = `${cur.toFixed(1)}s / ${dur ? dur.toFixed(1) : "0.0"}s`;
}

el.audio.addEventListener("timeupdate", () => {
  enforceLoopBounds();
  updateTimeReadout();
  if (rafId == null) drawCurves();
});

function seekAudio(singerSec) {
  if (!el.audio.src) return;
  const target = toTrackTime(Number(singerSec) || 0);
  seekWhenReady(target, true);
}

function loopSentence(hisStart, hisEnd) {
  const start = Number(hisStart);
  const end = Number(hisEnd);
  if (!Number.isFinite(start) || !Number.isFinite(end)) return;
  const useTake = Boolean(getTrackUrl("take"));
  state.activeTrack = useTake ? "take" : getTrackUrl("mv") ? "mv" : state.activeTrack;
  state.loopA = Math.max(0, start);
  state.loopB = Math.max(state.loopA + 0.2, end);
  state.loopEnabled = true;
  switchTab("workspace");
  loadActiveAudio(true, toTrackTime(state.loopA));
  updateLoopUI();
  el.chart.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

// Delegated listeners for markers & loop buttons (no inline onclick handlers)
document.addEventListener("click", (ev) => {
  const loopBtn = ev.target.closest(".js-loop-btn");
  if (loopBtn) {
    loopSentence(loopBtn.dataset.loopStart, loopBtn.dataset.loopEnd);
    return;
  }
  const seekRow = ev.target.closest(".js-seek-row");
  if (seekRow) {
    seekAudio(seekRow.dataset.seek);
  }
});

/* ---- DUAL-TRACK CURVES CANVAS (HiDPI + CACHED STATIC LAYER) ---- */
const CHART_PAD_L = 56;
const CHART_PAD_R = 16;

function syncCanvasResolution(canvas) {
  const dpr = Math.max(1, Math.min(2, window.devicePixelRatio || 1));
  const cssW = Math.max(320, Math.round(canvas.clientWidth || 1060));
  const cssH = 380;
  const targetW = Math.round(cssW * dpr);
  const targetH = Math.round(cssH * dpr);
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW;
    canvas.height = targetH;
    curveCacheValid = false;
  }
  return { W: cssW, H: cssH, dpr };
}

function drawEmpty(message) {
  const { W, H, dpr } = syncCanvasResolution(el.chart);
  const ctx = el.chart.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "#a9a497";
  ctx.font = "15px sans-serif";
  ctx.fillText(message, 24, H / 2);
}

function rebuildCurveCache(W, H, dpr) {
  curveCacheCanvas.width = Math.round(W * dpr);
  curveCacheCanvas.height = Math.round(H * dpr);
  const ctx = curveCacheCanvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const curves = state.curves;
  const times = curves.times_sec;
  const t0 = times[0];
  const t1 = times[times.length - 1] || 1;
  const xOf = (sec) => CHART_PAD_L + ((sec - t0) / (t1 - t0 || 1)) * (W - CHART_PAD_L - CHART_PAD_R);

  const midY = Math.floor(H * 0.54);
  ctx.strokeStyle = "#283244";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(CHART_PAD_L, midY);
  ctx.lineTo(W - CHART_PAD_R, midY);
  ctx.stroke();

  // Top pane: Pitch (MIDI note scale if refCurves present, else cents_error)
  const hasRef = Boolean(state.refCurves && state.refCurves.ref_f0_transposed_hz);
  ctx.font = "11px monospace";
  if (hasRef) {
    const hisF0 = curves.f0_hz;
    const refF0 = state.refCurves.ref_f0_transposed_hz;
    const centsRef = state.refCurves.cents_vs_ref || [];
    const toMidi = (hz) => (hz && hz > 0 ? 69 + 12 * Math.log2(hz / 440) : null);
    const hisM = hisF0.map(toMidi);
    const refM = refF0.map(toMidi);
    const allM = [...hisM, ...refM].filter((v) => v != null);
    const mMin = Math.min(...(allM.length ? allM : [48])) - 1;
    const mMax = Math.max(...(allM.length ? allM : [72])) + 1;
    const yPitch = (m) => 24 + (1 - (m - mMin) / (mMax - mMin || 1)) * (midY - 36);

    // Subtle Y-axis note ticks
    const stepM = Math.max(3, Math.ceil((mMax - mMin) / 4));
    for (let m = Math.ceil(mMin); m <= mMax; m += stepM) {
      const y = yPitch(m);
      ctx.strokeStyle = "rgba(40, 50, 68, 0.55)";
      ctx.beginPath();
      ctx.moveTo(CHART_PAD_L, y);
      ctx.lineTo(W - CHART_PAD_R, y);
      ctx.stroke();
      ctx.fillStyle = "#8a857a";
      ctx.fillText(midiToNote(m), 8, y + 4);
    }

    // Reference pitch curve (blue)
    ctx.strokeStyle = "#5ea3e6";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < refM.length; i++) {
      const m = refM[i];
      if (m == null) {
        started = false;
        continue;
      }
      const x = xOf(times[i]);
      const y = yPitch(m);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();

    // Singer pitch batched into 2 paths (in-tune gold vs off-pitch coral)
    const goldPath = new Path2D();
    const redPath = new Path2D();
    for (let i = 1; i < hisM.length; i++) {
      if (hisM[i - 1] == null || hisM[i] == null) continue;
      if (times[i] - times[i - 1] > 0.25) continue;
      const err = centsRef[i];
      const p = err != null && Math.abs(err) > 25 ? redPath : goldPath;
      p.moveTo(xOf(times[i - 1]), yPitch(hisM[i - 1]));
      p.lineTo(xOf(times[i]), yPitch(hisM[i]));
    }
    ctx.lineWidth = 2;
    ctx.strokeStyle = "#dcc59e";
    ctx.stroke(goldPath);
    ctx.strokeStyle = "#d95a4e";
    ctx.stroke(redPath);
  } else {
    const cents = curves.cents_error;
    const finiteC = cents.filter((v) => v != null);
    const cMin = Math.min(-50, ...(finiteC.length ? finiteC : [0]));
    const cMax = Math.max(50, ...(finiteC.length ? finiteC : [0]));
    const yC = (v) => 24 + (1 - (v - cMin) / (cMax - cMin || 1)) * (midY - 36);

    [-50, 0, 50].forEach((tick) => {
      if (tick < cMin - 5 || tick > cMax + 5) return;
      const y = yC(tick);
      ctx.strokeStyle = tick === 0 ? "rgba(220, 197, 158, 0.25)" : "rgba(40, 50, 68, 0.55)";
      ctx.beginPath();
      ctx.moveTo(CHART_PAD_L, y);
      ctx.lineTo(W - CHART_PAD_R, y);
      ctx.stroke();
      ctx.fillStyle = "#8a857a";
      ctx.fillText(`${tick > 0 ? "+" : ""}${tick}¢`, 8, y + 4);
    });

    ctx.strokeStyle = "#dcc59e";
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < cents.length; i++) {
      const v = cents[i];
      if (v == null) {
        started = false;
        continue;
      }
      const x = xOf(times[i]);
      const y = yC(v);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
  }

  // Bottom pane: RMS dB (singer green + reference muted blue)
  const rms = curves.rms_db;
  const refRms = (state.refCurves && state.refCurves.ref_rms_db) || [];
  const finiteR = [...rms, ...refRms].filter((v) => v != null);
  const rMin = Math.min(...(finiteR.length ? finiteR : [-60]));
  const rMax = Math.max(...(finiteR.length ? finiteR : [-10]));
  const yRms = (v) => midY + 18 + (1 - (v - rMin) / (rMax - rMin || 1)) * (H - midY - 30);

  // Y-axis dB ticks
  const rMid = (rMin + rMax) / 2;
  [rMax, rMid, rMin].forEach((val) => {
    const y = yRms(val);
    ctx.strokeStyle = "rgba(40, 50, 68, 0.45)";
    ctx.beginPath();
    ctx.moveTo(CHART_PAD_L, y);
    ctx.lineTo(W - CHART_PAD_R, y);
    ctx.stroke();
    ctx.fillStyle = "#8a857a";
    ctx.fillText(`${Math.round(val)}dB`, 6, y + 4);
  });

  if (refRms.length) {
    ctx.strokeStyle = "rgba(94, 163, 230, 0.55)";
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < refRms.length; i++) {
      const v = refRms[i];
      if (v == null) {
        started = false;
        continue;
      }
      const x = xOf(times[i]);
      const y = yRms(v);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
  }

  ctx.strokeStyle = "#3fa576";
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  let started = false;
  for (let i = 0; i < rms.length; i++) {
    const v = rms[i];
    if (v == null) {
      started = false;
      continue;
    }
    const x = xOf(times[i]);
    const y = yRms(v);
    if (!started) {
      ctx.moveTo(x, y);
      started = true;
    } else {
      ctx.lineTo(x, y);
    }
  }
  ctx.stroke();

  // Markers
  const take = currentTake();
  ctx.fillStyle = "#d95a4e";
  ((take && take.markers) || []).forEach((m) => {
    ctx.fillRect(xOf(m.sec), 10, 2, H - 20);
  });

  // Legend
  ctx.fillStyle = "#a9a497";
  ctx.font = "12px sans-serif";
  ctx.fillText(
    hasRef
      ? "上圖：金線＝你嘅音高（紅＝偏離原唱 >±25¢）｜藍線＝原唱移調參考線"
      : "上圖：金線＝音分偏差（相對最近十二平均律）",
    CHART_PAD_L,
    16,
  );
  ctx.fillText(
    refRms.length ? "下圖：綠線＝你嘅響度 RMS dB｜淡藍線＝原唱響度包絡" : "下圖：綠線＝響度 RMS dB",
    CHART_PAD_L,
    midY + 13,
  );

  curveCacheValid = true;
}

function drawCurves() {
  const curves = state.curves;
  if (!curves || !curves.times_sec || !curves.times_sec.length) {
    const take = currentTake();
    const metrics = take && take.acoustic_metrics;
    const why =
      (metrics && metrics.unavailable_reasons && (metrics.unavailable_reasons.all || metrics.unavailable_reasons.curve_data_uri)) ||
      "未有曲線檔";
    drawEmpty(`未有可畫的曲線：${why}`);
    return;
  }

  const { W, H, dpr } = syncCanvasResolution(el.chart);
  if (!curveCacheValid) {
    rebuildCurveCache(W, H, dpr);
  }

  const ctx = el.chart.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  ctx.drawImage(curveCacheCanvas, 0, 0, W, H);

  const times = curves.times_sec;
  const t0 = times[0];
  const t1 = times[times.length - 1] || 1;
  const xOf = (sec) => CHART_PAD_L + ((sec - t0) / (t1 - t0 || 1)) * (W - CHART_PAD_L - CHART_PAD_R);

  // Highlight A-B loop band (stored in singer seconds -> directly matches curve axis)
  if (state.loopA != null && state.loopB != null && state.loopB > state.loopA) {
    const xa = Math.max(CHART_PAD_L, xOf(state.loopA));
    const xb = Math.min(W - CHART_PAD_R, xOf(state.loopB));
    if (xb > xa) {
      ctx.fillStyle = "rgba(220, 197, 158, 0.14)";
      ctx.fillRect(xa, 0, xb - xa, H);
    }
  }

  // Playhead cursor (mapped to singer seconds)
  if (el.audio.src) {
    const curSec = toSingerTime(el.audio.currentTime || 0);
    if (curSec >= t0 && curSec <= t1) {
      const px = xOf(curSec);
      ctx.strokeStyle = "#f3efe6";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(px, 0);
      ctx.lineTo(px, H);
      ctx.stroke();
    }
  }
}

el.chart.addEventListener("click", (ev) => {
  if (!state.curves || !state.curves.times_sec.length) return;
  const rect = el.chart.getBoundingClientRect();
  const relX = ev.clientX - rect.left;
  const frac = Math.max(0, Math.min(1, (relX - CHART_PAD_L) / Math.max(1, rect.width - CHART_PAD_L - CHART_PAD_R)));
  const times = state.curves.times_sec;
  const singerSec = times[0] + frac * (times[times.length - 1] - times[0]);
  seekAudio(singerSec);
});

window.addEventListener("resize", () => {
  curveCacheValid = false;
  drawCurves();
});

/* ---- SENTENCES TAB ---- */
function renderSentencesTab() {
  const extra = currentTakeExtra();
  const report = (extra && extra.sentences) || (state.payload && state.payload.latest_sentences);
  if (!report || !report.rows || !report.rows.length) {
    el.sentMeta.textContent = "此曲尚未連結逐句分析 JSON。可透過 vocalctl ingest --profile ... 自動生成。";
    el.sentWrap.innerHTML = "";
    return;
  }

  const align = report.alignment || {};
  const legSum = report.legato_summary || {};
  const legBits = [];
  if (legSum.you_median != null) legBits.push(`你中位 ${legSum.you_median}/100`);
  if (legSum.mv_median != null) legBits.push(`MV ${legSum.mv_median} (${legSum.you_minus_mv_median >= 0 ? "+" : ""}${legSum.you_minus_mv_median})`);
  if (legSum.live_median != null) legBits.push(`Live ${legSum.live_median} (${legSum.you_minus_live_median >= 0 ? "+" : ""}${legSum.you_minus_live_median})`);
  const legTxt = legBits.length ? ` · V2 線條連貫：${legBits.join("｜")}` : "";
  el.sentMeta.textContent = `${report.song}（${report.take || ""}）· 偏移 ${align.his_vs_mv_sec >= 0 ? "+" : ""}${align.his_vs_mv_sec}s${legTxt}`;

  let rows = report.rows;
  if (state.sentenceFilter === "sharp") {
    rows = rows.filter((r) => r.fade && r.fade.sharp === true);
  } else if (state.sentenceFilter === "pinned") {
    rows = rows.filter((r) => r.lesson_pins && r.lesson_pins.length > 0);
  } else if (state.sentenceFilter === "breaks") {
    rows = rows.filter((r) => r.breaks && r.breaks.count > 0);
  }

  const html = `
    <table class="sent-table">
      <thead>
        <tr>
          <th>#</th>
          <th>段落</th>
          <th>歌詞</th>
          <th>MV / 你嘅時間</th>
          <th>句頭輕重</th>
          <th>尾音淡出</th>
          <th>斷氣 / 線條 (V2)</th>
          <th>對照 MV / Live</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        ${rows
          .map((r) => {
            const onsetTxt = r.onset ? `${r.onset.head_minus_mid_db >= 0 ? "+" : ""}${Number(r.onset.head_minus_mid_db).toFixed(1)} dB` : "—";
            let fadeBadge = "—";
            if (r.fade && r.fade.fade_sec != null) {
              const cls = r.fade.sharp ? "red" : r.fade.fade_sec < 0.2 ? "yellow" : "green";
              const lbl = r.fade.sharp ? "急收" : r.fade.fade_sec < 0.2 ? "偏急" : "慢慢放";
              fadeBadge = `<span class="pill ${cls}">${esc(Number(r.fade.fade_sec).toFixed(2))}s ${lbl}</span>`;
            } else if (r.fade && r.fade.note) {
              fadeBadge = `<span class="hint">${esc(r.fade.note)}</span>`;
            }
            const breaksTxt = r.breaks ? `${esc(r.breaks.count)} 斷` : "—";
            const dipTxt = r.legato_detail ? ` (低谷 ${esc(r.legato_detail.dip_depth_db)}dB)` : "";
            const legatoTxt = r.legato_score != null ? `<br>線條 <strong>${esc(Math.round(r.legato_score))}</strong>${dipTxt}` : "";
            const rc = r.reference_comparison;
            const lc = r.live_comparison;
            const cmpLines = [];
            if (rc && rc.ref_legato_score != null) {
              const d = rc.you_minus_mv_legato;
              const fadeMv = rc.ref_fade_sec != null ? ` · 淡出 ${Number(rc.ref_fade_sec).toFixed(2)}s` : "";
              cmpLines.push(esc(`MV 線條 ${Math.round(rc.ref_legato_score)} (${d >= 0 ? "+" : ""}${Math.round(d)})${fadeMv}`));
            }
            if (lc && lc.legato_score != null) {
              const d = lc.you_minus_track_legato;
              const fadeLv = lc.fade_sec != null ? ` · 淡出 ${Number(lc.fade_sec).toFixed(2)}s` : "";
              cmpLines.push(esc(`Live 線條 ${Math.round(lc.legato_score)} (${d >= 0 ? "+" : ""}${Math.round(d)})${fadeLv}`));
            }
            const refTxt = cmpLines.length ? cmpLines.join("<br>") : "—";
            const pins = (r.lesson_pins || []).map((p) => `<div class="hint">📌 ${esc(p)}</div>`).join("");
            const skipped = r.judge !== "ok" ? `<div class="hint">${esc(r.acoustic)}</div>` : "";
            return `<tr>
              <td class="mono">${esc(r.i)}</td>
              <td>${esc(r.section)}</td>
              <td><strong>${esc(r.lyric)}</strong>${pins}${skipped}</td>
              <td class="mono">${esc(Number(r.mv_start).toFixed(1))}–${esc(Number(r.mv_end).toFixed(1))}s<br><span class="hint">你 ${esc(Number(r.his_start).toFixed(1))}–${esc(Number(r.his_end).toFixed(1))}s</span></td>
              <td class="mono">${esc(onsetTxt)}</td>
              <td>${fadeBadge}</td>
              <td class="mono">${breaksTxt}${legatoTxt}</td>
              <td class="mono">${refTxt}</td>
              <td><button type="button" class="btn-sm js-loop-btn" data-loop-start="${esc(r.his_start)}" data-loop-end="${esc(r.his_end)}">🔁 Loop</button></td>
            </tr>`;
          })
          .join("")}
      </tbody>
    </table>`;
  el.sentWrap.innerHTML = html;
}

document.querySelectorAll(".filter-sent").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".filter-sent").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.sentenceFilter = btn.dataset.filter;
    renderSentencesTab();
  });
});

/* ---- DASHBOARD TAB ---- */
async function loadDashboard() {
  const data = await fetchJson("/api/dashboard");
  if (!data) return;
  state.dashboard = data;

  const ranks = data.bottleneck_ranking || [];
  const maxC = Math.max(1, ...ranks.map((r) => r.count));
  el.dashBottlenecks.innerHTML = ranks.length
    ? ranks
        .map(
          (r) => `
      <div class="bar-row">
        <div><strong>${esc(r.zh)}</strong><div class="hint mono">${esc(r.tag)}</div></div>
        <div class="bar-track"><div class="bar-fill" style="width:${(r.count / maxC) * 100}%"></div></div>
        <div class="mono">${esc(r.count)} 次</div>
      </div>`,
        )
        .join("")
    : "<p class='hint'>尚未有弱點標記紀錄。</p>";

  const zones = data.trigger_zones || [];
  const maxZ = Math.max(1, ...zones.map((z) => z.off_pitch_frames));
  el.dashTriggers.innerHTML = zones.length
    ? zones
        .map(
          (z) => `
      <div class="bar-row">
        <div class="mono"><strong>${esc(z.note)}</strong></div>
        <div class="bar-track"><div class="bar-fill trigger" style="width:${(z.off_pitch_frames / maxZ) * 100}%"></div></div>
        <div class="mono">${esc(z.off_pitch_frames)} 幀</div>
      </div>`,
        )
        .join("")
    : "<p class='hint'>尚未有足夠音高曲線統計高危音域。</p>";

  const trends = data.trend || [];
  el.dashTrends.innerHTML = trends.length
    ? `<table class="sent-table">
        <thead><tr><th>日期</th><th>歌曲</th><th>段落</th><th>Take</th><th>RPE</th><th>過關</th><th>音準達標率</th><th>平均誤差</th><th>動態</th></tr></thead>
        <tbody>
          ${trends
            .map(
              (t) => `<tr>
            <td class="mono">${esc(t.date || "—")}</td>
            <td>${esc(t.song_title)}${t.sample_data ? " <span class='pill yellow'>樣本</span>" : ""}</td>
            <td>${esc(t.section)}</td>
            <td class="mono">${esc(t.take_id)}</td>
            <td class="mono">${t.effort_rpe != null ? esc(t.effort_rpe) : "—"}</td>
            <td>${t.passed === true ? "✓" : t.passed === false ? "✗" : "—"}</td>
            <td class="mono">${t.pitch_in_tune_pct != null ? esc(Number(t.pitch_in_tune_pct).toFixed(1) + "%") : "—"}</td>
            <td class="mono">${t.mean_abs_cents_error != null ? esc(Number(t.mean_abs_cents_error).toFixed(1) + "¢") : "—"}</td>
            <td class="mono">${t.dynamic_range_db != null ? esc(Number(t.dynamic_range_db).toFixed(1) + " dB") : "—"}</td>
          </tr>`,
            )
            .join("")}
        </tbody>
      </table>`
    : "<p class='hint'>尚未有歷史趨勢數據。</p>";
}

/* ---- QUICK LOGGER ---- */
function renderTagPicker() {
  const tags = (state.payload && state.payload.taxonomy) || [];
  el.tagPicker.replaceChildren(
    ...tags.map((t) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `tag-chip${state.selectedTags.has(t.id) ? " selected" : ""}`;
      btn.textContent = `${t.zh} (${t.id})`;
      btn.addEventListener("click", () => {
        if (state.selectedTags.has(t.id)) state.selectedTags.delete(t.id);
        else state.selectedTags.add(t.id);
        renderTagPicker();
      });
      return btn;
    }),
  );
}

document.getElementById("btn-use-playhead").addEventListener("click", () => {
  const sec = toSingerTime(el.audio.currentTime || 0);
  document.getElementById("input-sec").value = Math.max(0, sec || 0).toFixed(1);
});

el.quickForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const doc = state.payload && state.payload.document;
  const sec = currentSection();
  const take = currentTake();
  if (!doc || !sec || !take) {
    el.logFeedback.textContent = "請先選擇已有 take 嘅段落。";
    return;
  }
  const body = { section_id: sec.id, take_id: take.id };
  const rpe = document.getElementById("input-rpe").value;
  const fatigue = document.getElementById("input-fatigue").value;
  const passed = document.getElementById("input-passed").value;
  const milestone = document.getElementById("input-milestone").value;
  if (rpe) body.effort_rpe = Number(rpe);
  if (fatigue) body.vocal_fatigue = Number(fatigue);
  if (passed) body.passed = passed === "true";
  if (milestone) body.milestone = milestone;

  const note = document.getElementById("input-note").value.trim();
  const lyric = document.getElementById("input-lyric").value.trim();
  const fix = document.getElementById("input-fix").value.trim();
  const hasMarkerText = Boolean(note || lyric || fix);

  if (hasMarkerText && state.selectedTags.size === 0) {
    el.logFeedback.textContent = "新增時間軸標記時，請至少選一個弱點標籤（以免筆記被忽略）。";
    return;
  }
  if (state.selectedTags.size > 0) {
    body.marker = {
      sec: Number(document.getElementById("input-sec").value || 0),
      lyric: lyric || null,
      tags: Array.from(state.selectedTags),
      note: note || "UI 快速標記",
      fix: fix || null,
    };
  }

  if (Object.keys(body).length <= 2) {
    el.logFeedback.textContent = "未填任何更改項目。";
    return;
  }

  el.logFeedback.textContent = "儲存中...";
  try {
    const res = await fetch(`/api/song/${encodeURIComponent(doc.song.id)}/update`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const out = await res.json();
    if (!res.ok) {
      el.logFeedback.textContent = `失敗：${out.error || "unknown error"}`;
      return;
    }
    state.payload = out.payload;
    state.selectedTags.clear();
    el.quickForm.reset();
    el.logFeedback.textContent = "已儲存至本地 JSON ✓";
    await renderAll();
  } catch (err) {
    el.logFeedback.textContent = `儲存失敗：${err}`;
  }
});

/* ---- MILESTONE A/B & TAKE SWITCH ---- */
el.takeSelect.addEventListener("change", () => {
  state.takeIndex = Number(el.takeSelect.value);
  renderAll();
});

function jumpToMilestone(key) {
  const sec = currentSection();
  const targetFile = sec && sec.milestone_takes && sec.milestone_takes[key];
  if (!targetFile) return;
  const idx = sec.takes.findIndex((t) => t.audio_file === targetFile);
  if (idx >= 0) {
    const wasPlaying = !el.audio.paused;
    const singerNow = toSingerTime(el.audio.currentTime || 0);
    state.takeIndex = idx;
    state.activeTrack = "take";
    renderAll({ preservePlay: wasPlaying, targetSingerSec: singerNow });
  }
}

el.btnBaseline.addEventListener("click", () => jumpToMilestone("baseline"));
el.btnBest.addEventListener("click", () => jumpToMilestone("current_best"));

/* ---- RENDER ORCHESTRATION ---- */
async function renderAll(opts = {}) {
  if (!state.payload) return;
  renderBrief();
  renderMap();
  renderTakeSelector();
  renderTakes();
  renderCoach();
  renderMetricsGrid();
  renderTagPicker();

  const take = currentTake();
  const extra = currentTakeExtra();
  const metrics = take && take.acoustic_metrics;
  const [curves, refCurves] = await Promise.all([
    metrics && metrics.curve_data_uri ? fetchJson(`/api/curves?uri=${encodeURIComponent(metrics.curve_data_uri)}`) : null,
    extra && extra.ref_curves_uri ? fetchJson(`/api/curves?uri=${encodeURIComponent(extra.ref_curves_uri)}`) : null,
  ]);
  state.curves = curves;
  state.refCurves = refCurves;
  curveCacheValid = false;

  el.caption.textContent = state.curves
    ? state.curves.sample_data
      ? "樣本／合成曲線。點擊圖表可直接跳轉播放。"
      : "真實聲學曲線。點擊圖表可直接跳轉播放；上方可切換個人錄音與原唱同步聽。"
    : "個人錄音未入庫時，唔會捏造音高／響度數字。";

  const targetTrackTime = opts.targetSingerSec != null ? toTrackTime(opts.targetSingerSec) : null;
  loadActiveAudio(Boolean(opts.preservePlay), targetTrackTime);
  drawCurves();
  renderSentencesTab();
}

async function loadSong(songId) {
  const payload = await fetchJson(`/api/song/${encodeURIComponent(songId)}`);
  if (!payload) return;
  el.audio.pause();
  state.payload = payload;
  const secs = payload.document.sections || [];
  // Prefer the first section that already has a take
  const withTake = secs.find((s) => (s.takes || []).length > 0) || secs[0];
  state.sectionId = withTake ? withTake.id : null;
  state.takeIndex = withTake && withTake.takes.length ? withTake.takes.length - 1 : 0;
  state.activeTrack = "take";
  clearLoopState();
  await renderAll();
}

async function boot() {
  const data = await fetchJson("/api/songs");
  if (!data || !data.songs || !data.songs.length) {
    drawEmpty("讀唔到歌曲列表。請用 vocalctl ui 啟動工作室伺服器。");
    return;
  }
  state.songList = data.songs;
  el.select.replaceChildren(
    ...data.songs.map((s) => {
      const opt = document.createElement("option");
      opt.value = s.id;
      const badge = s.source === "local" ? " [本地]" : s.sample_data ? "（樣本）" : "";
      opt.textContent = `${s.artist ? s.artist + "《" + s.title + "》" : s.title}${badge}`;
      return opt;
    }),
  );
  el.select.addEventListener("change", () => loadSong(el.select.value));
  // Prefer local ingested song if present
  const preferred = data.songs.find((s) => s.source === "local") || data.songs[0];
  el.select.value = preferred.id;
  await loadSong(preferred.id);
}

boot();
