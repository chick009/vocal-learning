from __future__ import annotations

import numpy as np

from vocal_practice.audio_checks import rms_dbfs


def frame_rms_db(
    samples: np.ndarray,
    sample_rate: int,
    hop_length: int,
    frame_length: int = 2048,
    floor_db: float = -80.0,
) -> tuple[np.ndarray, np.ndarray]:
    if len(samples) < frame_length:
        pad = np.zeros(frame_length - len(samples), dtype=samples.dtype)
        samples = np.concatenate([samples, pad])
    n_frames = 1 + (len(samples) - frame_length) // hop_length
    times = (np.arange(n_frames) * hop_length + frame_length / 2) / sample_rate
    values = np.full(n_frames, floor_db, dtype=np.float64)
    window = np.hanning(frame_length)
    for i in range(n_frames):
        start = i * hop_length
        frame = samples[start : start + frame_length] * window
        values[i] = rms_dbfs(frame, floor_db=floor_db)
    return times, values


def dynamic_range_db(rms_db: np.ndarray, voiced: np.ndarray) -> float | None:
    if rms_db.size == 0:
        return None
    mask = voiced[: len(rms_db)] if voiced.size else np.ones(len(rms_db), dtype=bool)
    if mask.dtype != bool:
        mask = np.asarray(mask, dtype=bool)
    selected = rms_db[: len(mask)][mask]
    if selected.size < 8:
        selected = rms_db[np.isfinite(rms_db)]
    if selected.size < 4:
        return None
    high = float(np.percentile(selected, 95))
    low = float(np.percentile(selected, 10))
    return high - low
