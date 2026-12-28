from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def frame_rms_db(
    samples: np.ndarray,
    sample_rate: int,
    hop_length: int,
    frame_length: int = 2048,
    floor_db: float = -80.0,
) -> tuple[np.ndarray, np.ndarray]:
    x = np.asarray(samples, dtype=np.float64)
    if len(x) < frame_length:
        pad = np.zeros(frame_length - len(x), dtype=np.float64)
        x = np.concatenate([x, pad])
    frames = sliding_window_view(x, frame_length)[::hop_length]
    n_frames = len(frames)
    times = (np.arange(n_frames) * hop_length + frame_length / 2) / sample_rate
    window = np.hanning(frame_length)
    w_sq = window * window
    # Compute mean((frame * window)^2) without materializing full windowed matrix
    mean_sq = np.mean((frames * frames) * w_sq[None, :], axis=1)
    with np.errstate(divide="ignore"):
        db = np.where(mean_sq > 0.0, 10.0 * np.log10(np.maximum(mean_sq, 1e-30)), floor_db)
    values = np.maximum(db, floor_db)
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
