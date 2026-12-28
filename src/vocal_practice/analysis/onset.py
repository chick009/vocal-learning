from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks


def detect_onsets_sec(
    samples: np.ndarray,
    sample_rate: int,
    hop_length: int = 256,
    min_interval_sec: float = 0.08,
) -> np.ndarray:
    frame_length = hop_length * 4
    x = np.asarray(samples, dtype=np.float64)
    if len(x) < frame_length:
        return np.array([], dtype=np.float64)
    frames = sliding_window_view(x, frame_length)[::hop_length]
    window = np.hanning(frame_length)
    energy = np.sqrt(np.mean((frames * frames) * (window * window)[None, :], axis=1))
    log_energy = np.log(energy + 1e-8)
    novelty = np.diff(log_energy, prepend=log_energy[0])
    novelty = np.maximum(novelty, 0.0)
    novelty = gaussian_filter1d(novelty, sigma=1.5)
    max_nov = float(np.max(novelty))
    if max_nov <= 0:
        return np.array([], dtype=np.float64)
    novelty /= max_nov
    distance = max(1, int(min_interval_sec * sample_rate / hop_length))
    peaks, _ = find_peaks(novelty, height=0.25, distance=distance)
    return (peaks * hop_length) / sample_rate


def mean_timing_offset_ms(
    onsets_sec: np.ndarray,
    bpm: float | None,
    time_signature_beats: int = 4,
    subdivisions_per_beat: int = 2,
) -> float | None:
    if bpm is None or bpm <= 0 or onsets_sec.size == 0:
        return None
    # Vocal phrasing commonly lands on beats and 8th-note off-beats (subdivisions_per_beat=2).
    grid_period = (60.0 / bpm) / max(1, subdivisions_per_beat)
    _ = time_signature_beats
    nearest = np.round(onsets_sec / grid_period) * grid_period
    offsets_ms = (onsets_sec - nearest) * 1000.0
    if offsets_ms.size == 0:
        return None
    return float(np.mean(offsets_ms))
