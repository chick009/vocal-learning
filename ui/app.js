const SONG_FILES = [
  "../data/songs/zai-ye-li-tiao-wu.json",
  "../data/songs/fixture-a4-drift.json",
];

const STATUS_ZH = { red: "紅 · 未過關", yellow: "黃 · 練習中", green: "綠 · 穩定" };

const state = {
  songs: [],
  current: null,
  sectionId: null,
  curves: null,
};

const el = {
  select: document.getElementById("song-select"),
  banner: document.getElementById("sample-banner"),
  meta: document.getElementById("song-meta"),
  recap: document.getElementById("last-recap"),
  focus: document.getElementById("focus-list"),
  map: document.getElementById("section-map"),
  takes: document.getElementById("takes"),
  chart: document.getElementById("chart"),
  caption: document.getElementById("chart-caption"),
  metrics: document.getElementById("metrics-card"),
};

function fmtTime(pair) {
  if (!pair || pair[0] == null) return "—";
  const end = pair[1] == null ? "?" : Number(pair[1]).toFixed(1);
  return `${Number(pair[0]).toFixed(1)}–${end}s`;
}

function metricLine(metrics) {
  if (!metrics) return "無 acoustic_metrics";
  const keys = [
    "pitch_in_tune_pct",
    "mean_abs_cents_error",
    "sustain_pitch_drift_cents",
    "dynamic_range_db",
    "avg_timing_offset_ms",
    "vibrato_rate_hz",
    "hnr_db",
    "alignment_offset_ms",
    "ref_dynamic_gap_db",
  ];
  const lines = keys.map((key) => {
    const value = metrics[key];
    if (value == null) {
      const why = (metrics.unavailable_reasons || {}).all
        || (metrics.unavailable_reasons || {})[key]
        || "null";
      return `${key}: null (${why})`;
    }
    return `${key}: ${typeof value === "number" ? value.toFixed(2) : value}`;
  });
  if (metrics.curve_data_uri) lines.push(`curve_data_uri: ${metrics.curve_data_uri}`);
  if (metrics.pitch_tracker) lines.push(`pitch_tracker: ${metrics.pitch_tracker}`);
  return lines.join("\n");
}

function renderBrief(doc) {
  const song = doc.song;
  const bits = [
    song.artist && song.title ? `${song.artist}《${song.title}》` : song.title,
    song.target_key ? `調 ${song.target_key}` : null,
    song.bpm != null ? `${song.bpm} BPM` : null,
    song.overall_mastery != null ? `熟練度 ${song.overall_mastery}` : "熟練度未計",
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
}

function renderMap(doc) {
  el.map.replaceChildren(
    ...doc.sections.map((section) => {
      const node = document.createElement("button");
      node.type = "button";
      node.className = `sec ${section.status}${section.id === state.sectionId ? " active" : ""}`;
      node.innerHTML = `<strong>${section.name}</strong><small>${STATUS_ZH[section.status] || section.status}<br>MV ${fmtTime(section.sync_timestamps_sec && section.sync_timestamps_sec.mv)}</small>`;
      node.addEventListener("click", () => {
        state.sectionId = section.id;
        render();
      });
      return node;
    }),
  );
}

function renderTakes(section) {
  if (!section || !section.takes.length) {
    el.takes.innerHTML = "<p class='hint'>此段尚未有 take。</p>";
    return;
  }
  el.takes.replaceChildren(
    ...section.takes.map((take) => {
      const wrap = document.createElement("div");
      wrap.className = "take";
      const session = [
        take.date,
        take.id,
        take.audio_present === false ? "無音檔（檔名佔位）" : take.audio_file,
        take.effort_rpe != null ? `RPE ${take.effort_rpe}` : "RPE 未記",
        take.has_backing_bleed ? "有伴奏漏音" : "標示無漏音／未確認外放",
      ].join(" · ");
      const markers = take.markers
        .map((marker) => {
          const tags = marker.tags.map((tag) => `<span class="tag">${tag}</span>`).join("");
          const lyric = marker.lyric ? `「${marker.lyric}」 ` : "";
          const fix = marker.fix ? `<div>修正：${marker.fix}</div>` : "";
          return `<div><strong>${marker.sec.toFixed(1)}s</strong> ${lyric}${marker.note}<div class="tags">${tags}</div>${fix}</div>`;
        })
        .join("");
      wrap.innerHTML = `
        <p class="hint">${session}</p>
        <div class="raw">${take.raw_text}</div>
        ${markers}
        <p class="metrics">${metricLine(take.acoustic_metrics)}</p>
      `;
      return wrap;
    }),
  );
}

function drawEmpty(message) {
  const ctx = el.chart.getContext("2d");
  const { width, height } = el.chart;
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = "#b7b1a4";
  ctx.font = "16px sans-serif";
  ctx.fillText(message, 24, height / 2);
}

function drawCurves(curves, markers) {
  const ctx = el.chart.getContext("2d");
  const width = el.chart.width;
  const height = el.chart.height;
  ctx.clearRect(0, 0, width, height);
  const times = curves.times_sec;
  if (!times.length) {
    drawEmpty("曲線檔沒有幀。");
    return;
  }
  const t0 = times[0];
  const t1 = times[times.length - 1] || 1;
  const xOf = (sec) => 40 + ((sec - t0) / (t1 - t0 || 1)) * (width - 60);
  const cents = curves.cents_error.map((value) => (value == null ? null : value));
  const rms = curves.rms_db;
  const finiteCents = cents.filter((value) => value != null);
  const finiteRms = rms.filter((value) => value != null);
  const cMin = Math.min(-50, ...(finiteCents.length ? finiteCents : [0]));
  const cMax = Math.max(50, ...(finiteCents.length ? finiteCents : [0]));
  const rMin = Math.min(...(finiteRms.length ? finiteRms : [-60]));
  const rMax = Math.max(...(finiteRms.length ? finiteRms : [-12]));
  const yCents = (value) => 20 + (1 - (value - cMin) / (cMax - cMin || 1)) * (height / 2 - 30);
  const yRms = (value) => height / 2 + 10 + (1 - (value - rMin) / (rMax - rMin || 1)) * (height / 2 - 40);

  ctx.strokeStyle = "#2a3344";
  ctx.beginPath();
  ctx.moveTo(40, height / 2);
  ctx.lineTo(width - 10, height / 2);
  ctx.stroke();

  ctx.strokeStyle = "#d9c4a0";
  ctx.beginPath();
  let started = false;
  cents.forEach((value, i) => {
    if (value == null) {
      started = false;
      return;
    }
    const x = xOf(times[i]);
    const y = yCents(value);
    if (!started) {
      ctx.moveTo(x, y);
      started = true;
    } else {
      ctx.lineTo(x, y);
    }
  });
  ctx.stroke();

  ctx.strokeStyle = "#3ea072";
  ctx.beginPath();
  started = false;
  rms.forEach((value, i) => {
    if (value == null) {
      started = false;
      return;
    }
    const x = xOf(times[i]);
    const y = yRms(value);
    if (!started) {
      ctx.moveTo(x, y);
      started = true;
    } else {
      ctx.lineTo(x, y);
    }
  });
  ctx.stroke();

  ctx.fillStyle = "#d4554a";
  (markers || []).forEach((marker) => {
    const x = xOf(marker.sec);
    ctx.fillRect(x, 12, 2, height - 24);
  });

  ctx.fillStyle = "#b7b1a4";
  ctx.font = "12px sans-serif";
  ctx.fillText("米白：音分偏差（相對最近十二平均律）", 40, 16);
  ctx.fillText("綠色：RMS dB", 40, 32);
}

async function loadCurves(uri) {
  if (!uri) return null;
  const response = await fetch(`../data/${uri}`);
  if (!response.ok) return null;
  return response.json();
}

async function render() {
  const doc = state.current;
  if (!doc) return;
  renderBrief(doc);
  const section = doc.sections.find((item) => item.id === state.sectionId) || doc.sections[0];
  state.sectionId = section.id;
  renderMap(doc);
  renderTakes(section);
  const take = section.takes[0];
  const metrics = take && take.acoustic_metrics;
  el.metrics.textContent = metricLine(metrics);
  if (!take) {
    drawEmpty("此段沒有 take，所以沒有曲線。");
    el.caption.textContent = "";
    return;
  }
  const curves = await loadCurves(metrics && metrics.curve_data_uri);
  if (!curves) {
    const why = (metrics && metrics.unavailable_reasons && (metrics.unavailable_reasons.all || metrics.unavailable_reasons.curve_data_uri))
      || "未有曲線檔";
    drawEmpty(`未有可畫的曲線：${why}`);
    el.caption.textContent = "個人錄音未入庫時，唔會捏造音高／響度數字。";
    return;
  }
  el.caption.textContent = curves.sample_data
    ? "樣本／合成曲線。時間基準：段落開頭 = 0.0s。"
    : "時間基準：段落開頭 = 0.0s。";
  drawCurves(curves, take.markers);
}

async function boot() {
  const loaded = [];
  for (const path of SONG_FILES) {
    const response = await fetch(path);
    if (!response.ok) continue;
    loaded.push(await response.json());
  }
  state.songs = loaded;
  el.select.replaceChildren(
    ...loaded.map((doc, index) => {
      const option = document.createElement("option");
      option.value = String(index);
      const sample = doc.sample_data ? "（樣本）" : "";
      option.textContent = `${doc.song.artist}《${doc.song.title}》${sample}`;
      return option;
    }),
  );
  el.select.addEventListener("change", () => {
    state.current = state.songs[Number(el.select.value)];
    state.sectionId = state.current.sections[0].id;
    render();
  });
  if (loaded.length) {
    state.current = loaded[0];
    state.sectionId = loaded[0].sections[0].id;
    await render();
  } else {
    drawEmpty("讀唔到 data/songs。請用 vocalctl ui 從倉庫根目錄提供檔案。");
  }
}

boot();
