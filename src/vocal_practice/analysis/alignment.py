from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.ndimage import gaussian_filter1d
from scipy.signal import correlate


@dataclass(frozen=True)
class OffsetEstimate:
    his_vs_ref_sec: float
    confidence: float
    peak_zscore: float
    method: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _envelope_features(
    samples: np.ndarray,
    sample_rate: int,
    *,
    env_hz: float = 50.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (onset_novelty, log_rms) sampled at ``env_hz``."""
    hop = max(1, int(round(sample_rate / env_hz)))
    frame_len = hop * 4
    x = np.asarray(samples, dtype=np.float64)
    if x.size < frame_len:
        return np.zeros(1, dtype=np.float64), np.zeros(1, dtype=np.float64)

    frames_view = sliding_window_view(x, frame_len)[::hop]
    n_frames = len(frames_view)
    win = np.hanning(frame_len)
    freqs = np.fft.rfftfreq(frame_len, d=1.0 / sample_rate)
    band = (freqs >= 80.0) & (freqs <= 4500.0)
    n_bins = int(np.sum(band))

    # Process in chunks to bound peak RAM on full-length songs
    chunk_size = 512
    flux = np.zeros(n_frames, dtype=np.float64)
    rms = np.zeros(n_frames, dtype=np.float64)
    prev_log_mag: np.ndarray | None = None
    for start in range(0, n_frames, chunk_size):
        end = min(n_frames, start + chunk_size)
        chunk = frames_view[start:end] * win[None, :]
        spec = np.abs(np.fft.rfft(chunk, axis=1))[:, band]
        log_mag = np.log1p(10.0 * spec)
        if n_bins > 0:
            first_ref = log_mag[:1] if prev_log_mag is None else prev_log_mag
            diff = np.diff(log_mag, axis=0, prepend=first_ref)
            flux[start:end] = np.sum(np.maximum(diff, 0.0), axis=1)
            prev_log_mag = log_mag[-1:]
        rms[start:end] = np.sqrt(np.mean(chunk * chunk, axis=1) + 1e-12)

    flux = gaussian_filter1d(flux, sigma=1.5)
    log_rms = np.log(rms + 1e-6)
    log_rms = gaussian_filter1d(log_rms, sigma=2.0)
    return flux, log_rms


def _z_norm(vec: np.ndarray) -> np.ndarray:
    std = float(np.std(vec))
    if std < 1e-12:
        return np.zeros_like(vec)
    return (vec - float(np.mean(vec))) / std


def estimate_offset_sec(
    singer_samples: np.ndarray,
    singer_sr: int,
    ref_samples: np.ndarray,
    ref_sr: int,
    *,
    max_lag_sec: float = 35.0,
    env_hz: float = 50.0,
) -> OffsetEstimate:
    """Estimate constant lag ``his_vs_ref_sec`` via spectral-flux + RMS cross-correlation.

    Convention: positive ``his_vs_ref_sec`` means the singer's recording starts later than
    the reference (so ``t_his = t_ref + his_vs_ref_sec``).
    """
    his_flux, his_rms = _envelope_features(singer_samples, singer_sr, env_hz=env_hz)
    ref_flux, ref_rms = _envelope_features(ref_samples, ref_sr, env_hz=env_hz)

    if his_flux.size < 10 or ref_flux.size < 10:
        return OffsetEstimate(
            his_vs_ref_sec=0.0,
            confidence=0.0,
            peak_zscore=0.0,
            method="spectral_flux_xcorr",
        )

    # Combine normalized spectral flux (beat/onset lock) + normalized log-RMS (phrase lock)
    corr_flux = correlate(_z_norm(his_flux), _z_norm(ref_flux), mode="full", method="fft")
    corr_rms = correlate(_z_norm(his_rms), _z_norm(ref_rms), mode="full", method="fft")
    n_ref = len(ref_flux)
    n_his = len(his_flux)
    lags = np.arange(-(n_ref - 1), n_his, dtype=np.int64)

    # Overlap length normalization to prevent edge bias
    overlap = np.minimum(n_his, n_ref + lags) - np.maximum(0, lags)
    overlap = np.maximum(overlap, 1.0)
    score = (0.7 * corr_flux + 0.3 * corr_rms) / np.sqrt(overlap)

    max_lag_frames = int(round(max_lag_sec * env_hz))
    valid = (np.abs(lags) <= max_lag_frames) & (overlap >= min(n_his, n_ref) * 0.25)
    if not np.any(valid):
        valid = np.abs(lags) <= max_lag_frames
    if not np.any(valid):
        valid = np.ones_like(lags, dtype=bool)

    valid_idx = np.where(valid)[0]
    sub_score = score[valid_idx]
    best_local = int(np.argmax(sub_score))
    best_i = int(valid_idx[best_local])
    best_lag = float(lags[best_i])

    # Parabolic sub-frame refinement
    if 0 < best_i < len(score) - 1:
        y0, y1, y2 = float(score[best_i - 1]), float(score[best_i]), float(score[best_i + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            delta = float(np.clip(0.5 * (y0 - y2) / denom, -0.5, 0.5))
            best_lag += delta

    med = float(np.median(sub_score))
    mad = float(np.median(np.abs(sub_score - med))) * 1.4826 + 1e-9
    peak_z = float((score[best_i] - med) / mad)
    # Map z-score to intuitive 0..1 confidence
    confidence = float(np.clip((peak_z - 3.0) / 12.0, 0.0, 1.0))

    return OffsetEstimate(
        his_vs_ref_sec=round(best_lag / env_hz, 3),
        confidence=round(confidence, 3),
        peak_zscore=round(peak_z, 2),
        method="spectral_flux_xcorr",
    )


def estimate_section_offsets_sec(
    target_samples: np.ndarray,
    target_sr: int,
    mv_samples: np.ndarray,
    mv_sr: int,
    section_starts_mv: dict[str, float],
    *,
    max_lag_sec: float = 45.0,
    local_search_sec: float = 8.0,
    env_hz: float = 50.0,
) -> tuple[OffsetEstimate, dict[str, float]]:
    """Align a Live (or alternative) track to MV globally AND refine per section.

    Live versions often have longer intros, applause, or slight rubato between sections, so
    refining each section's offset around the global anchor prevents drift in later choruses.
    Returns ``(global_estimate, {section_name: target_minus_mv_sec})``.
    """
    global_est = estimate_offset_sec(
        target_samples,
        target_sr,
        mv_samples,
        mv_sr,
        max_lag_sec=max_lag_sec,
        env_hz=env_hz,
    )
    ordered = sorted(section_starts_mv.items(), key=lambda kv: kv[1])
    mv_dur = len(mv_samples) / max(mv_sr, 1)
    tgt_dur = len(target_samples) / max(target_sr, 1)

    t_flux, t_rms = _envelope_features(target_samples, target_sr, env_hz=env_hz)
    m_flux, m_rms = _envelope_features(mv_samples, mv_sr, env_hz=env_hz)

    section_offsets: dict[str, float] = {}
    anchor = global_est.his_vs_ref_sec
    for idx, (name, mv_s) in enumerate(ordered):
        mv_e = ordered[idx + 1][1] if idx + 1 < len(ordered) else mv_dur
        if mv_e - mv_s < 6.0:
            section_offsets[name] = anchor
            continue
        m0 = max(0, int(round(mv_s * env_hz)))
        m1 = min(len(m_flux), int(round(mv_e * env_hz)))
        # Search in target around [mv_s + anchor - local_search, mv_e + anchor + local_search]
        t_win_start_sec = max(0.0, mv_s + anchor - local_search_sec)
        t_win_end_sec = min(tgt_dur, mv_e + anchor + local_search_sec)
        t0 = max(0, int(round(t_win_start_sec * env_hz)))
        t1 = min(len(t_flux), int(round(t_win_end_sec * env_hz)))
        if (m1 - m0) < 25 or (t1 - t0) < (m1 - m0):
            section_offsets[name] = anchor
            continue

        sub_m_f = _z_norm(m_flux[m0:m1])
        sub_m_r = _z_norm(m_rms[m0:m1])
        sub_t_f = _z_norm(t_flux[t0:t1])
        sub_t_r = _z_norm(t_rms[t0:t1])
        c = 0.7 * correlate(sub_t_f, sub_m_f, mode="valid", method="fft") + 0.3 * correlate(
            sub_t_r, sub_m_r, mode="valid", method="fft"
        )
        if c.size == 0:
            section_offsets[name] = anchor
            continue
        best_pos = int(np.argmax(c))
        med = float(np.median(c))
        mad = float(np.median(np.abs(c - med))) * 1.4826 + 1e-9
        z = float((c[best_pos] - med) / mad)
        if z >= 3.0:
            refined_start_sec = (t0 + best_pos) / env_hz
            refined_offset = round(refined_start_sec - mv_s, 3)
            section_offsets[name] = refined_offset
            anchor = refined_offset  # carry forward smooth drift to next section
        else:
            section_offsets[name] = anchor
    return global_est, section_offsets


def detect_long_pauses(
    times_sec: np.ndarray,
    voiced: np.ndarray,
    *,
    min_pause_sec: float = 8.0,
    ignore_edges_sec: float = 10.0,
) -> list[tuple[float, float]]:
    """Detect extended unvoiced / non-singing gaps inside a full-song recording."""
    if times_sec.size < 20 or voiced.size != times_sec.size:
        return []
    t_start = float(times_sec[0]) + ignore_edges_sec
    t_end = float(times_sec[-1]) - ignore_edges_sec
    if t_end <= t_start:
        return []

    # Smooth voiced mask with ~1.2s window so brief breath/consonants or stray coughs don't split a pause
    dt = float(np.median(np.diff(times_sec)))
    win = max(3, int(round(1.2 / max(dt, 1e-3))))
    kernel = np.ones(win, dtype=np.float64) / win
    activity = np.convolve(voiced.astype(np.float64), kernel, mode="same")
    quiet = activity < 0.12

    pauses: list[tuple[float, float]] = []
    start: float | None = None
    for t_i, is_quiet in zip(times_sec, quiet, strict=True):
        if t_i < t_start or t_i > t_end:
            if start is not None and float(t_i) - start >= min_pause_sec:
                pauses.append((round(start, 2), round(float(t_i), 2)))
            start = None
            continue
        if is_quiet and start is None:
            start = float(t_i)
        elif (not is_quiet) and start is not None:
            if float(t_i) - start >= min_pause_sec:
                pauses.append((round(start, 2), round(float(t_i), 2)))
            start = None
    if start is not None and t_end - start >= min_pause_sec:
        pauses.append((round(start, 2), round(t_end, 2)))
    return pauses
