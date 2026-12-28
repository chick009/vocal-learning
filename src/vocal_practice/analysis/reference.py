from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from vocal_practice.analysis.alignment import OffsetEstimate, estimate_offset_sec
from vocal_practice.analysis.loudness import dynamic_range_db, frame_rms_db
from vocal_practice.analysis.pitch import PitchTrack, cents_from_reference, hz_to_midi, track_pitch
from vocal_practice.analysis.separation import separate_vocals


@dataclass(frozen=True)
class TranspositionEstimate:
    semitones_int: int | None
    semitones_raw: float | None
    confidence: float
    matched_frames: int
    note: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReferenceComparison:
    reference_path: str
    stem_method: str
    offset: OffsetEstimate
    transposition: TranspositionEstimate
    alignment_offset_ms: float | None
    ref_dynamic_range_db: float | None
    ref_dynamic_gap_db: float | None
    pitch_vs_ref_in_tune_pct: float | None
    pitch_vs_ref_le50_pct: float | None
    pitch_vs_ref_mean_abs_cents: float | None
    aligned_ref_f0_hz: np.ndarray
    aligned_ref_f0_transposed_hz: np.ndarray
    aligned_ref_rms_db: np.ndarray
    cents_vs_ref: np.ndarray
    ref_times_sec: np.ndarray | None = None
    ref_rms_db: np.ndarray | None = None
    ref_voiced: np.ndarray | None = None

    def summary_dict(self) -> dict[str, Any]:
        return {
            "reference_path": self.reference_path,
            "stem_method": self.stem_method,
            "offset": self.offset.as_dict(),
            "transposition": self.transposition.as_dict(),
            "alignment_offset_ms": self.alignment_offset_ms,
            "ref_dynamic_range_db": self.ref_dynamic_range_db,
            "ref_dynamic_gap_db": self.ref_dynamic_gap_db,
            "pitch_vs_ref_in_tune_pct": self.pitch_vs_ref_in_tune_pct,
            "pitch_vs_ref_le50_pct": self.pitch_vs_ref_le50_pct,
            "pitch_vs_ref_mean_abs_cents": self.pitch_vs_ref_mean_abs_cents,
        }


def estimate_transposition(
    his_f0_hz: np.ndarray,
    ref_f0_hz: np.ndarray,
    *,
    min_frames: int = 30,
) -> TranspositionEstimate:
    """Estimate integer semitone shift ``his_midi - ref_midi`` using a fine histogram peak.

    Handles male/female octave shifts cleanly by reporting the actual peak semitone offset
    (e.g., -7 semitones when singing a female song with +6 karaoke key an octave lower).
    """
    his_midi = hz_to_midi(his_f0_hz)
    ref_midi = hz_to_midi(ref_f0_hz)
    valid = np.isfinite(his_midi) & np.isfinite(ref_midi)
    n = int(np.sum(valid))
    if n < min_frames:
        return TranspositionEstimate(
            semitones_int=None,
            semitones_raw=None,
            confidence=0.0,
            matched_frames=n,
            note=f"insufficient_mutually_voiced_frames ({n} < {min_frames})",
        )

    diff = his_midi[valid] - ref_midi[valid]
    # Search across [-24, +24] semitones at 0.25-semitone resolution
    edges = np.arange(-24.125, 24.375, 0.25)
    hist, _ = np.histogram(diff, bins=edges)
    # Smooth histogram across +/- 0.5 semitones (5 bins)
    kernel = np.array([0.1, 0.2, 0.4, 0.2, 0.1])
    smooth = np.convolve(hist, kernel, mode="same")
    peak_i = int(np.argmax(smooth))
    peak_center = float(0.5 * (edges[peak_i] + edges[peak_i + 1]))

    # Refine raw median among frames within +/- 1.5 semitones of peak
    inliers = np.abs(diff - peak_center) <= 1.5
    if int(np.sum(inliers)) < max(12, min_frames // 2):
        return TranspositionEstimate(
            semitones_int=None,
            semitones_raw=None,
            confidence=0.0,
            matched_frames=n,
            note="no_clear_transposition_peak",
        )
    raw_shift = float(np.median(diff[inliers]))
    int_shift = int(round(raw_shift))
    # Confidence: fraction of mutually voiced frames within +/- 1.5 semitones of integer shift
    tight_inliers = np.abs(diff - int_shift) <= 1.5
    conf = float(np.mean(tight_inliers))
    return TranspositionEstimate(
        semitones_int=int_shift,
        semitones_raw=round(raw_shift, 2),
        confidence=round(conf, 3),
        matched_frames=n,
        note=(
            f"singer is {int_shift:+d} semitones vs reference "
            f"(raw {raw_shift:+.2f} st, {conf * 100:.1f}% frames within ±1.5 st)"
        ),
    )


def _align_series_to_singer(
    his_times: np.ndarray,
    ref_times: np.ndarray,
    ref_values: np.ndarray,
    offset_sec: float,
) -> np.ndarray:
    """Sample ``ref_values`` at ``t_ref = t_his - offset_sec`` using nearest-frame lookup to avoid NaN smearing."""
    if ref_times.size == 0 or ref_values.size == 0:
        return np.full(his_times.shape, np.nan, dtype=np.float64)
    query = his_times - offset_sec
    idx = np.searchsorted(ref_times, query)
    idx = np.clip(idx, 0, len(ref_times) - 1)
    # Check left neighbor for closer timestamp
    prev_idx = np.maximum(idx - 1, 0)
    use_prev = np.abs(ref_times[prev_idx] - query) < np.abs(ref_times[idx] - query)
    chosen = np.where(use_prev, prev_idx, idx)
    out = np.asarray(ref_values[chosen], dtype=np.float64)
    in_bounds = (query >= ref_times[0] - 0.05) & (query <= ref_times[-1] + 0.05)
    out[~in_bounds] = np.nan
    return out


def compare_against_reference(
    *,
    his_samples: np.ndarray,
    his_sr: int,
    his_track: PitchTrack,
    his_rms_db: np.ndarray,
    ref_audio_path: Path,
    offset_sec: float | None = None,
    enable_demucs: bool = False,
    prefer_crepe: bool = False,
    transpose_semitones: float | None = None,
    cache_dir: Path | None = None,
    stems_dir: Path | None = None,
) -> ReferenceComparison:
    """Align a singer take against an MV/Live reference vocal and compute transposition-aware metrics."""
    sep = separate_vocals(
        ref_audio_path,
        enable_demucs=enable_demucs,
        allow_fallback=True,
        sample_rate=min(his_sr, 22050),
        stems_dir=stems_dir,
        cache_dir=cache_dir,
    )
    ref_audio = sep.audio

    if offset_sec is None:
        offset_est = estimate_offset_sec(
            his_samples,
            his_sr,
            ref_audio.samples,
            ref_audio.sample_rate,
        )
    else:
        offset_est = OffsetEstimate(
            his_vs_ref_sec=round(float(offset_sec), 3),
            confidence=1.0,
            peak_zscore=0.0,
            method="explicit_offset",
        )

    ref_frame_len = 1024 if ref_audio.sample_rate <= 24000 else 2048
    ref_track = track_pitch(
        ref_audio.samples,
        ref_audio.sample_rate,
        prefer_crepe=prefer_crepe,
        hop_length=256,
        frame_length=ref_frame_len,
    )
    ref_hop = ref_track.hop_length or 256
    ref_rms_t, ref_rms_db = frame_rms_db(
        ref_audio.samples,
        ref_audio.sample_rate,
        hop_length=ref_hop,
        frame_length=ref_frame_len,
    )
    n_ref = min(len(ref_rms_t), len(ref_track.voiced))

    n_his = min(len(his_track.times_sec), len(his_rms_db))
    his_times = his_track.times_sec[:n_his]
    his_f0 = his_track.f0_hz[:n_his]
    his_voiced = his_track.voiced[:n_his]
    his_rms = his_rms_db[:n_his]

    aligned_ref_f0 = _align_series_to_singer(
        his_times,
        ref_track.times_sec,
        np.where(ref_track.voiced, ref_track.f0_hz, np.nan),
        offset_est.his_vs_ref_sec,
    )
    aligned_ref_rms = _align_series_to_singer(
        his_times,
        ref_rms_t,
        ref_rms_db,
        offset_est.his_vs_ref_sec,
    )

    if transpose_semitones is not None:
        trans_est = TranspositionEstimate(
            semitones_int=int(round(transpose_semitones)),
            semitones_raw=float(transpose_semitones),
            confidence=1.0,
            matched_frames=int(np.sum(np.isfinite(his_f0) & np.isfinite(aligned_ref_f0))),
            note=f"explicit transposition {transpose_semitones:+.2f} semitones",
        )
    else:
        trans_est = estimate_transposition(his_f0, aligned_ref_f0)

    shift = float(trans_est.semitones_int) if trans_est.semitones_int is not None else 0.0
    aligned_ref_f0_trans = aligned_ref_f0 * (2.0 ** (shift / 12.0))

    cents_vs_ref = np.full(n_his, np.nan, dtype=np.float64)
    in_tune_pct = None
    le50_pct = None
    mean_abs_cents = None
    if trans_est.semitones_int is not None and trans_est.confidence >= 0.25:
        raw_cents = cents_from_reference(his_f0, aligned_ref_f0, transpose_semitones=shift)
        # Fold octave jumps (±1200¢) caused by harmonic/bleed tracking into [-600, +600]¢
        folded = np.where(np.isfinite(raw_cents), ((raw_cents + 600.0) % 1200.0) - 600.0, np.nan)
        cents_vs_ref = folded
        valid_c = folded[np.isfinite(folded)]
        # Exclude gross accompaniment-bleed outliers (>250¢ away from melody) when averaging
        melody_c = valid_c[np.abs(valid_c) <= 250.0]
        if valid_c.size >= 10:
            in_tune_pct = round(float(np.mean(np.abs(valid_c) <= 25.0) * 100.0), 1)
            le50_pct = round(float(np.mean(np.abs(valid_c) <= 50.0) * 100.0), 1)
        if melody_c.size >= 10:
            mean_abs_cents = round(float(np.mean(np.abs(melody_c))), 1)

    his_dyn = dynamic_range_db(his_rms, his_voiced)
    ref_voiced_aligned = np.isfinite(aligned_ref_f0)
    ref_dyn = dynamic_range_db(aligned_ref_rms, ref_voiced_aligned)
    ref_dyn_gap = None
    if his_dyn is not None and ref_dyn is not None:
        ref_dyn_gap = round(float(his_dyn - ref_dyn), 2)

    alignment_offset_ms = round(float(offset_est.his_vs_ref_sec * 1000.0), 1)

    return ReferenceComparison(
        reference_path=str(ref_audio_path),
        stem_method=sep.method,
        offset=offset_est,
        transposition=trans_est,
        alignment_offset_ms=alignment_offset_ms,
        ref_dynamic_range_db=round(float(ref_dyn), 2) if ref_dyn is not None else None,
        ref_dynamic_gap_db=ref_dyn_gap,
        pitch_vs_ref_in_tune_pct=in_tune_pct,
        pitch_vs_ref_le50_pct=le50_pct,
        pitch_vs_ref_mean_abs_cents=mean_abs_cents,
        aligned_ref_f0_hz=aligned_ref_f0,
        aligned_ref_f0_transposed_hz=aligned_ref_f0_trans,
        aligned_ref_rms_db=aligned_ref_rms,
        cents_vs_ref=cents_vs_ref,
        ref_times_sec=ref_rms_t[:n_ref],
        ref_rms_db=ref_rms_db[:n_ref],
        ref_voiced=np.asarray(ref_track.voiced[:n_ref], dtype=bool),
    )
