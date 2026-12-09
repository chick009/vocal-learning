from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks


def detect_onsets_sec(
    samples: np.ndarray,
    sample_rate: int,
    hop_length: int = 256,
    min_interval_sec: float = 0.08,
) -> np.ndarray:
    frame_length = hop_length * 4
    if len(samples) < frame_length:
        return np.array([], dtype=np.float64)
    n_frames = 1 + (len(samples) - frame_length) // hop_length
    energy = np.zeros(n_frames, dtype=np.float64)
    window = np.hanning(frame_length)
    for i in range(n_frames):
        start = i * hop_length
        frame = samples[start : start + frame_length] * window
        energy[i] = float(np.sqrt(np.mean(frame * frame)))
    log_energy = np.log(energy + 1e-8)
    novelty = np.diff(log_energy, prepend=log_energy[0])
    novelty = np.maximum(novelty, 0.0)
    novelty = gaussian_filter1d(novelty, sigma=1.5)
    if np.max(novelty) <= 0:
        return np.array([], dtype=np.float64)
    novelty /= np.max(novelty)
    distance = max(1, int(min_interval_sec * sample_rate / hop_length))
    peaks, _ = find_peaks(novelty, height=0.25, distance=distance)
    return (peaks * hop_length) / sample_rate


def mean_timing_offset_ms(
    onsets_sec: np.ndarray,
    bpm: float | None,
    time_signature_beats: int = 4,
) -> float | None:
    if bpm is None or bpm <= 0 or onsets_sec.size == 0:
        return None
    beat_period = 60.0 / bpm
    offsets = []
    for onset in onsets_sec:
        nearest = round(onset / beat_period) * beat_period
        offsets.append((onset - nearest) * 1000.0)
    if not offsets:
        return None
    # Grid is section-relative from 0.0; without a backing beat grid this is only
    # a local isochronous estimate, still useful for isolated takes.
    _ = time_signature_beats
    return float(np.mean(offsets))
