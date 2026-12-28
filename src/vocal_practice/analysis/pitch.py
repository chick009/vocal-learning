from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.ndimage import median_filter
from scipy.signal import fftconvolve

from vocal_practice.analysis.optional_backends import get_crepe

A4_HZ = 440.0
FMIN_HZ = 80.0
FMAX_HZ = 1000.0
YIN_THRESHOLD = 0.12


@dataclass(frozen=True)
class PitchTrack:
    times_sec: np.ndarray
    f0_hz: np.ndarray
    voiced: np.ndarray
    cents_error: np.ndarray
    tracker: str
    hop_length: int


def hz_to_midi(frequency: np.ndarray) -> np.ndarray:
    freq = np.asarray(frequency, dtype=np.float64)
    out = np.full(freq.shape, np.nan, dtype=np.float64)
    positive = freq > 0
    out[positive] = 69.0 + 12.0 * np.log2(freq[positive] / A4_HZ)
    return out


def cents_from_nearest_et(frequency: np.ndarray) -> np.ndarray:
    midi = hz_to_midi(frequency)
    nearest = np.round(midi)
    return (midi - nearest) * 100.0


def cents_from_reference(
    frequency: np.ndarray,
    ref_frequency: np.ndarray,
    transpose_semitones: float = 0.0,
) -> np.ndarray:
    """Signed cents error of ``frequency`` vs ``ref_frequency`` shifted by ``transpose_semitones``.

    Positive ``transpose_semitones`` means the singer is singing higher than the reference.
    """
    f_his = np.asarray(frequency, dtype=np.float64)
    f_ref = np.asarray(ref_frequency, dtype=np.float64)
    out = np.full(f_his.shape, np.nan, dtype=np.float64)
    valid = np.isfinite(f_his) & np.isfinite(f_ref) & (f_his > 0) & (f_ref > 0)
    if np.any(valid):
        target_hz = f_ref[valid] * (2.0 ** (transpose_semitones / 12.0))
        out[valid] = 1200.0 * np.log2(f_his[valid] / target_hz)
    return out


def _frame_signal(samples: np.ndarray, frame_length: int, hop_length: int) -> np.ndarray:
    if len(samples) < frame_length:
        pad = np.zeros(frame_length - len(samples), dtype=samples.dtype)
        samples = np.concatenate([samples, pad])
    return sliding_window_view(samples, frame_length)[::hop_length]


def _yin_difference(frame: np.ndarray, tau_max: int) -> np.ndarray:
    """d(tau) = sum_j (x[j] - x[j+tau])^2 for tau in [0, tau_max]."""
    x = np.asarray(frame, dtype=np.float64)
    n = len(x)
    tau_max = min(int(tau_max), n - 1)
    cs = np.concatenate(([0.0], np.cumsum(x * x)))
    conv = fftconvolve(x, x[::-1], mode="full")
    autocorr = conv[n - 1 : n + tau_max]
    tau = np.arange(tau_max + 1)
    # sum x[0:n-tau]^2 + sum x[tau:n]^2 - 2 R[tau]
    left = cs[n - tau]
    right = cs[n] - cs[tau]
    diff = np.maximum(left + right - 2.0 * autocorr, 0.0)
    diff[0] = 0.0
    return diff


def _cmnd(diff: np.ndarray) -> np.ndarray:
    cmnd = np.ones_like(diff)
    running = np.cumsum(diff)
    tau = np.arange(len(diff))
    nonzero = tau > 0
    cmnd[nonzero] = diff[nonzero] * tau[nonzero] / np.maximum(running[nonzero], 1e-12)
    cmnd[0] = 1.0
    return cmnd


def _parabolic_tau(cmnd: np.ndarray, tau: int) -> float:
    if tau <= 0 or tau >= len(cmnd) - 1:
        return float(tau)
    left, mid, right = float(cmnd[tau - 1]), float(cmnd[tau]), float(cmnd[tau + 1])
    denom = left - 2.0 * mid + right
    if abs(denom) < 1e-12:
        return float(tau)
    return float(tau) + 0.5 * (left - right) / denom


def _pick_tau(cmnd: np.ndarray, tau_min: int, tau_max: int, threshold: float) -> int | None:
    region = cmnd[tau_min : tau_max + 1]
    if region.size == 0:
        return None
    below = np.where(region < threshold)[0]
    if below.size:
        # Classic YIN: take the *first* dip below threshold and walk to its local minimum
        # (avoiding global argmin over the rest of the buffer which jumps to subharmonics).
        idx = int(below[0])
        while idx + 1 < region.size and region[idx + 1] <= region[idx]:
            idx += 1
        return idx + tau_min
    tau = int(np.argmin(region)) + tau_min
    if cmnd[tau] > 0.4:
        return None
    return tau


def yin_f0_hz(
    samples: np.ndarray,
    sample_rate: int,
    frame_length: int = 2048,
    hop_length: int = 256,
    fmin: float = FMIN_HZ,
    fmax: float = FMAX_HZ,
    threshold: float = YIN_THRESHOLD,
) -> PitchTrack:
    frames = _frame_signal(np.asarray(samples, dtype=np.float64), frame_length, hop_length)
    tau_min = max(2, int(np.floor(sample_rate / fmax)))
    tau_max = min(frame_length - 2, int(np.ceil(sample_rate / fmin)))
    f0 = np.full(len(frames), np.nan)
    voiced = np.zeros(len(frames), dtype=bool)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    rms_gate = max(1e-4, float(np.percentile(rms, 20)) * 0.25)

    for i in range(len(frames)):
        if rms[i] < rms_gate:
            continue
        # Classic YIN computes the squared difference directly on unwindowed frames
        # (tapering with a Hann window artificially inflates d(tau) at longer periods).
        diff = _yin_difference(frames[i], tau_max)
        cmnd = _cmnd(diff)
        tau = _pick_tau(cmnd, tau_min, tau_max, threshold)
        if tau is None:
            continue
        tau_hat = _parabolic_tau(cmnd, tau)
        if tau_hat <= 0:
            continue
        freq = sample_rate / tau_hat
        if fmin <= freq <= fmax:
            f0[i] = freq
            voiced[i] = True

    if voiced.sum() >= 5:
        med = median_filter(np.where(voiced, f0, np.nanmedian(f0[voiced])), size=5)
        octave = np.abs(np.log2(np.where(voiced, f0, np.nan) / med))
        drop = voiced & np.isfinite(octave) & (octave > 0.6)
        voiced = voiced & ~drop
        f0 = np.where(voiced, f0, np.nan)

    times = (np.arange(len(frames)) * hop_length + frame_length / 2) / sample_rate
    cents = np.full_like(f0, np.nan, dtype=np.float64)
    if voiced.any():
        cents[voiced] = cents_from_nearest_et(f0[voiced])
    return PitchTrack(
        times_sec=times,
        f0_hz=f0,
        voiced=voiced,
        cents_error=cents,
        tracker="yin_numpy",
        hop_length=hop_length,
    )


def try_crepe_track(samples: np.ndarray, sample_rate: int) -> PitchTrack | None:
    crepe_mod = get_crepe()
    if crepe_mod is None:
        return None
    try:
        times, frequency, confidence, _ = crepe_mod.predict(
            samples.astype(np.float32),
            sample_rate,
            viterbi=True,
            verbose=0,
        )
    except Exception:
        return None
    voiced = np.asarray(confidence) >= 0.5
    f0 = np.asarray(frequency, dtype=np.float64)
    f0 = np.where(voiced, f0, np.nan)
    cents = np.full_like(f0, np.nan)
    if np.any(voiced):
        cents[voiced] = cents_from_nearest_et(f0[voiced])
    hop = int(round(sample_rate * float(times[1] - times[0]))) if len(times) > 1 else 0
    return PitchTrack(
        times_sec=np.asarray(times, dtype=np.float64),
        f0_hz=f0,
        voiced=voiced,
        cents_error=cents,
        tracker="crepe",
        hop_length=hop,
    )


def track_pitch(
    samples: np.ndarray,
    sample_rate: int,
    prefer_crepe: bool = True,
    *,
    hop_length: int = 256,
    frame_length: int = 2048,
) -> PitchTrack:
    if prefer_crepe:
        crepe_track = try_crepe_track(samples, sample_rate)
        if crepe_track is not None:
            return crepe_track
    return yin_f0_hz(samples, sample_rate, frame_length=frame_length, hop_length=hop_length)
