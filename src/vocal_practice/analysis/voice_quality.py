from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.ndimage import gaussian_filter1d


@dataclass(frozen=True)
class VoiceQualitySummary:
    spectral_centroid_hz: float | None
    spectral_tilt_db: float | None
    legato_continuity_score: float | None
    harshness_windows: list[dict[str, Any]]
    notes: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_spectral_features(
    samples: np.ndarray,
    sample_rate: int,
    hop_length: int = 256,
    frame_length: int = 2048,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute per-frame (times_sec, spectral_centroid_hz, spectral_tilt_db).

    ``spectral_tilt_db`` is 10*log10(P_high[2–6kHz] / P_low[150–1000Hz]) on frame power spectra.
    Less negative / higher tilt indicates brighter or more pressed/strained phonation.
    """
    x = np.asarray(samples, dtype=np.float64)
    if x.size < frame_length:
        x = np.concatenate([x, np.zeros(frame_length - x.size, dtype=np.float64)])
    frames_view = sliding_window_view(x, frame_length)[::hop_length]
    n_frames = len(frames_view)
    win = np.hanning(frame_length)

    freqs = np.fft.rfftfreq(frame_length, d=1.0 / sample_rate)
    vocal_band = (freqs >= 80.0) & (freqs <= min(8000.0, sample_rate * 0.48))
    v_freqs = freqs[vocal_band]
    low_band = (freqs >= 150.0) & (freqs <= 1000.0)
    high_band = (freqs >= 2000.0) & (freqs <= min(6000.0, sample_rate * 0.48))

    centroid = np.full(n_frames, np.nan, dtype=np.float64)
    tilt_db = np.full(n_frames, np.nan, dtype=np.float64)
    chunk_size = 512
    for start in range(0, n_frames, chunk_size):
        end = min(n_frames, start + chunk_size)
        chunk = frames_view[start:end] * win[None, :]
        mag = np.abs(np.fft.rfft(chunk, axis=1))
        power = mag * mag
        v_mag = mag[:, vocal_band]
        mag_sum = np.sum(v_mag, axis=1)
        centroid[start:end] = np.where(
            mag_sum > 1e-12,
            np.sum(v_mag * v_freqs[None, :], axis=1) / np.maximum(mag_sum, 1e-12),
            np.nan,
        )
        low_e = np.mean(power[:, low_band], axis=1) + 1e-12
        high_e = np.mean(power[:, high_band], axis=1) + 1e-12
        tilt_db[start:end] = 10.0 * np.log10(high_e / low_e)

    times = (np.arange(n_frames) * hop_length + frame_length / 2) / sample_rate
    return times, centroid, tilt_db


@dataclass(frozen=True)
class LegatoDetail:
    score: float
    smooth_component: float
    dip_component: float
    continuity_component: float
    smoothed_roughness_db_per_s: float
    dip_depth_db: float
    true_breaks_count: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_legato_detail(
    times_sec: np.ndarray,
    rms_db: np.ndarray,
    voiced: np.ndarray,
) -> LegatoDetail | None:
    """V2 calibrated phrase-internal legato / line continuity analysis (0–100).

    Fixes V1 over-sensitivity on real Mandarin/Cantonese vocals:
    1. Smooths RMS with ~100ms Gaussian window so 11ms glottal/vibrato ripples don't dominate.
    2. Measures inter-syllable breath dip depth (p75 - p15 of smoothed RMS inside the active phrase).
    3. Raises true-break gap floor from 0.06s to 0.18s so normal unvoiced consonants (s/sh/q/x/t/p)
       are not misclassified as breath breaks.
    """
    n = min(len(times_sec), len(rms_db), len(voiced))
    if n < 12:
        return None
    t = np.asarray(times_sec[:n], dtype=np.float64)
    r = np.asarray(rms_db[:n], dtype=np.float64)
    v = np.asarray(voiced[:n], dtype=bool) & np.isfinite(r)
    if int(np.sum(v)) < 8:
        return None

    voiced_idx = np.where(v)[0]
    first_i, last_i = int(voiced_idx[0]), int(voiced_idx[-1])
    if last_i - first_i < 6:
        return None

    dt = float(np.median(np.diff(t))) if n > 1 else 0.01
    # Smooth RMS over ~100ms (sigma ~ 45ms) on finite values
    r_fill = np.where(np.isfinite(r), r, -80.0)
    sigma_frames = max(1.0, 0.045 / max(dt, 1e-3))
    r_smooth = gaussian_filter1d(r_fill, sigma=sigma_frames)

    # 1. Envelope smoothness (40%): median |d(r_smooth)/dt| across adjacent voiced frames
    both_voiced = v[:-1] & v[1:]
    if int(np.sum(both_voiced)) < 5:
        return None
    rate_db_per_s = np.abs(np.diff(r_smooth)[both_voiced]) / max(dt, 1e-3)
    median_roughness = float(np.median(rate_db_per_s))
    # Smooth connected singing: <= 10 dB/s -> 100; ~35 dB/s -> 70; ~70 dB/s -> 28
    smooth_component = float(np.clip(100.0 - max(0.0, median_roughness - 10.0) * 1.2, 0.0, 100.0))

    # 2. Inter-syllable breath dip depth (35%): p75 - p15 inside active singing span
    active_rms = r_smooth[first_i : last_i + 1]
    p75 = float(np.percentile(active_rms, 75))
    p15 = float(np.percentile(active_rms, 15))
    dip_depth = max(0.0, p75 - p15)
    # Tightly supported legato line: dip <= 5 dB -> 100; 12 dB -> 75; 25 dB -> 30
    dip_component = float(np.clip(100.0 - max(0.0, dip_depth - 5.0) * 3.5, 0.0, 100.0))

    # 3. True phrase-internal breaks (25%): unvoiced gaps in [0.18s, 0.70s] inside active span
    active_v = v[first_i : last_i + 1]
    active_dur = max(float(t[last_i] - t[first_i]), 0.5)
    true_breaks = 0
    start_i: int | None = None
    for i, flag in enumerate(active_v.tolist()):
        if not flag and start_i is None:
            start_i = i
        elif flag and start_i is not None:
            gap = (i - start_i) * dt
            if 0.18 <= gap <= 0.70:
                true_breaks += 1
            start_i = None
    breaks_per_10s = true_breaks / max(active_dur / 10.0, 0.4)
    continuity_component = float(np.clip(100.0 - breaks_per_10s * 16.0, 0.0, 100.0))

    score = 0.40 * smooth_component + 0.35 * dip_component + 0.25 * continuity_component
    return LegatoDetail(
        score=round(float(np.clip(score, 0.0, 100.0)), 1),
        smooth_component=round(smooth_component, 1),
        dip_component=round(dip_component, 1),
        continuity_component=round(continuity_component, 1),
        smoothed_roughness_db_per_s=round(median_roughness, 1),
        dip_depth_db=round(dip_depth, 1),
        true_breaks_count=true_breaks,
    )


def compute_legato_continuity_score(
    times_sec: np.ndarray,
    rms_db: np.ndarray,
    voiced: np.ndarray,
) -> float | None:
    detail = compute_legato_detail(times_sec, rms_db, voiced)
    return detail.score if detail is not None else None


def detect_harshness_windows(
    times_sec: np.ndarray,
    tilt_db: np.ndarray,
    voiced: np.ndarray,
    f0_hz: np.ndarray | None = None,
    *,
    min_duration_sec: float = 0.35,
    z_threshold: float = 1.6,
    abs_tilt_floor_db: float = -12.0,
) -> list[dict[str, Any]]:
    """Flag sustained voiced windows where high-frequency spectral tilt spikes sharply (strain proxy)."""
    n = min(len(times_sec), len(tilt_db), len(voiced))
    if n < 12:
        return []
    t = times_sec[:n]
    tilt = tilt_db[:n]
    v = np.asarray(voiced[:n], dtype=bool)
    valid = v & np.isfinite(tilt)
    if int(np.sum(valid)) < 12:
        return []

    base_med = float(np.median(tilt[valid]))
    base_mad = float(np.median(np.abs(tilt[valid] - base_med))) * 1.4826 + 1e-6
    hot = valid & (tilt > max(base_med + z_threshold * base_mad, abs_tilt_floor_db))

    # Optional: emphasize upper register (> 65th percentile f0) when f0 is available
    if f0_hz is not None and len(f0_hz) >= n:
        f0 = f0_hz[:n]
        vf0 = f0[v & np.isfinite(f0)]
        if vf0.size >= 12:
            high_f0 = float(np.percentile(vf0, 60))
            hot = hot & (np.isfinite(f0) & (f0 >= high_f0))

    windows: list[dict[str, Any]] = []
    start: float | None = None
    for i in range(n):
        if hot[i] and start is None:
            start = float(t[i])
        elif (not hot[i]) and start is not None:
            end = float(t[i - 1])
            if end - start >= min_duration_sec:
                windows.append(
                    {
                        "start_sec": round(start, 2),
                        "end_sec": round(end, 2),
                        "reason": "spectral_harshness",
                    }
                )
            start = None
    if start is not None and float(t[-1]) - start >= min_duration_sec:
        windows.append(
            {
                "start_sec": round(start, 2),
                "end_sec": round(float(t[-1]), 2),
                "reason": "spectral_harshness",
            }
        )
    return windows


def analyze_voice_quality(
    samples: np.ndarray,
    sample_rate: int,
    times_sec: np.ndarray,
    rms_db: np.ndarray,
    voiced: np.ndarray,
    f0_hz: np.ndarray | None = None,
    hop_length: int = 256,
) -> VoiceQualitySummary:
    spec_t, centroid, tilt = compute_spectral_features(samples, sample_rate, hop_length=hop_length)
    n = min(len(spec_t), len(voiced), len(times_sec))
    v = np.asarray(voiced[:n], dtype=bool)
    med_centroid = None
    med_tilt = None
    if int(np.sum(v)) >= 5:
        c_vals = centroid[:n][v]
        c_vals = c_vals[np.isfinite(c_vals)]
        t_vals = tilt[:n][v]
        t_vals = t_vals[np.isfinite(t_vals)]
        if c_vals.size:
            med_centroid = round(float(np.median(c_vals)), 1)
        if t_vals.size:
            med_tilt = round(float(np.median(t_vals)), 2)

    legato = compute_legato_continuity_score(times_sec[:n], rms_db[:n], v)
    harsh = detect_harshness_windows(spec_t[:n], tilt[:n], v, f0_hz[:n] if f0_hz is not None else None)
    return VoiceQualitySummary(
        spectral_centroid_hz=med_centroid,
        spectral_tilt_db=med_tilt,
        legato_continuity_score=legato,
        harshness_windows=harsh,
        notes="NumPy/SciPy spectral centroid, 2–6kHz vs 150–1000Hz tilt, and legato continuity proxy.",
    )
