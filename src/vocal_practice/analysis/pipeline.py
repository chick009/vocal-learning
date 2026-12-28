from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from vocal_practice.analysis.loudness import dynamic_range_db, frame_rms_db
from vocal_practice.analysis.onset import detect_onsets_sec, mean_timing_offset_ms
from vocal_practice.analysis.optional_backends import (
    describe_optional_stack,
    get_parselmouth,
)
from vocal_practice.analysis.pitch import PitchTrack, track_pitch
from vocal_practice.analysis.reference import ReferenceComparison, compare_against_reference
from vocal_practice.analysis.separation import separate_vocals
from vocal_practice.analysis.voice_quality import analyze_voice_quality
from vocal_practice.audio_checks import load_wav
from vocal_practice.audio_io import load_audio
from vocal_practice.filenames import parse_filename
from vocal_practice.paths import ANALYTICS_DIR, LOCAL_CACHE_DIR, REPO_ROOT, STEMS_DIR
from vocal_practice.schema_validate import validate_curves_document, validate_song_document

IN_TUNE_CENTS = 25.0
MIN_SUSTAIN_SEC = 0.6
NULL_METRICS = (
    "alignment_offset_ms",
    "pitch_in_tune_pct",
    "mean_abs_cents_error",
    "sustain_pitch_drift_cents",
    "vibrato_rate_hz",
    "dynamic_range_db",
    "ref_dynamic_gap_db",
    "avg_timing_offset_ms",
    "hnr_db",
    "tension_flag_windows",
)


def empty_metrics(reason: str) -> dict[str, Any]:
    payload: dict[str, Any] = {name: None for name in NULL_METRICS}
    payload["curve_data_uri"] = None
    payload["pitch_tracker"] = None
    payload["stem_separation"] = None
    payload["unavailable_reasons"] = {"all": reason}
    return payload


def _longest_voiced_run(voiced: np.ndarray) -> tuple[int, int] | None:
    best: tuple[int, int] | None = None
    start = None
    for i, flag in enumerate(voiced.tolist()):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if best is None or (i - start) > (best[1] - best[0]):
                best = (start, i)
            start = None
    if start is not None:
        end = len(voiced)
        if best is None or (end - start) > (best[1] - best[0]):
            best = (start, end)
    return best


def _longest_steady_note_run(track: PitchTrack, max_step_cents: float = 90.0) -> tuple[int, int] | None:
    """Find the longest voiced run staying within one melodic note (avoids spanning whole phrases)."""
    voiced = track.voiced
    f0 = track.f0_hz
    best: tuple[int, int] | None = None
    start: int | None = None
    anchor_hz: float | None = None
    for i in range(len(voiced)):
        valid = bool(voiced[i]) and np.isfinite(f0[i]) and f0[i] > 0
        if valid and start is None:
            start = i
            anchor_hz = float(f0[i])
        elif valid and start is not None and anchor_hz is not None:
            diff_c = abs(1200.0 * np.log2(float(f0[i]) / anchor_hz))
            if diff_c > max_step_cents:
                if best is None or (i - start) > (best[1] - best[0]):
                    best = (start, i)
                start = i
                anchor_hz = float(f0[i])
        elif (not valid) and start is not None:
            if best is None or (i - start) > (best[1] - best[0]):
                best = (start, i)
            start = None
            anchor_hz = None
    if start is not None:
        end = len(voiced)
        if best is None or (end - start) > (best[1] - best[0]):
            best = (start, end)
    return best


def sustain_pitch_drift_cents(track: PitchTrack) -> float | None:
    run = _longest_steady_note_run(track)
    if run is None:
        return None
    start, end = run
    duration = float(track.times_sec[end - 1] - track.times_sec[start]) if end > start else 0.0
    if duration < MIN_SUSTAIN_SEC:
        return None
    f0 = track.f0_hz[start:end]
    voiced = track.voiced[start:end]
    values = f0[voiced]
    if values.size < 8:
        return None
    head = values[: max(4, len(values) // 5)]
    tail = values[-max(4, len(values) // 5) :]
    head_hz = float(np.median(head))
    tail_hz = float(np.median(tail))
    if head_hz <= 0 or tail_hz <= 0:
        return None
    return float(1200.0 * np.log2(tail_hz / head_hz))


def vibrato_rate_hz(track: PitchTrack) -> float | None:
    # Analyze a single sustained note run on continuous relative cents (avoids +/-100c ET wrap jumps).
    run = _longest_steady_note_run(track, max_step_cents=150.0)
    if run is None:
        return None
    start, end = run
    duration = float(track.times_sec[end - 1] - track.times_sec[start]) if end > start else 0.0
    if duration < MIN_SUSTAIN_SEC:
        return None
    f0 = track.f0_hz[start:end]
    voiced = track.voiced[start:end]
    valid_f0 = f0[voiced]
    valid_f0 = valid_f0[np.isfinite(valid_f0) & (valid_f0 > 0)]
    if valid_f0.size < 24:
        return None
    med_hz = float(np.median(valid_f0))
    series = 1200.0 * np.log2(valid_f0 / med_hz)
    trend_x = np.arange(len(series), dtype=np.float64)
    slope, intercept = np.polyfit(trend_x, series, 1)
    series = series - (slope * trend_x + intercept)
    if float(np.std(series)) < 12.0:
        return None
    hop_sec = float(np.median(np.diff(track.times_sec))) if len(track.times_sec) > 1 else 0.0
    if hop_sec <= 0:
        return None
    spectrum = np.abs(np.fft.rfft(series * np.hanning(len(series))))
    power = spectrum * spectrum
    freqs = np.fft.rfftfreq(len(series), d=hop_sec)
    ac_mask = freqs >= 1.5
    band = (freqs >= 4.0) & (freqs <= 8.0)
    if not np.any(band) or not np.any(ac_mask):
        return None
    band_power = power[band]
    total_ac_power = float(np.sum(power[ac_mask]))
    if total_ac_power <= 1e-12:
        return None
    peak_idx = int(np.argmax(band_power))
    # Require a genuinely periodic modulation in 4-8 Hz rather than broadband pitch wobble.
    if float(band_power[peak_idx]) / total_ac_power < 0.25:
        return None
    peak = freqs[band][peak_idx]
    return float(peak)


def tension_windows(track: PitchTrack) -> list[dict[str, Any]] | None:
    if track.voiced.sum() < 8:
        return None
    flags: list[dict[str, Any]] = []
    run = _longest_steady_note_run(track)
    if run is None:
        return []
    start, end = run
    drift = sustain_pitch_drift_cents(track)
    if drift is not None and drift <= -20.0:
        flags.append(
            {
                "start_sec": round(float(track.times_sec[start]), 2),
                "end_sec": round(float(track.times_sec[end - 1]), 2),
                "reason": "pitch_sag",
            }
        )
    return flags


def maybe_hnr_db(samples: np.ndarray, sample_rate: int) -> tuple[float | None, str | None]:
    parselmouth_mod = get_parselmouth()
    if parselmouth_mod is None:
        return None, "parselmouth_not_installed"
    try:
        sound = parselmouth_mod.Sound(samples.astype(np.float64), sampling_frequency=sample_rate)
        harmonicity = sound.to_harmonicity()
        values = harmonicity.values[harmonicity.values > -20]
        if values.size == 0:
            return None, "hnr_no_voiced_frames"
        return float(np.median(values)), None
    except Exception as exc:
        return None, f"parselmouth_hnr_failed:{exc}"


def _merge_tension_windows(
    pitch_windows: list[dict[str, Any]],
    harsh_windows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    used_harsh: set[int] = set()
    for pw in pitch_windows:
        overlapped = False
        s0, e0 = float(pw["start_sec"]), float(pw["end_sec"])
        for idx, hw in enumerate(harsh_windows):
            hs, he = float(hw["start_sec"]), float(hw["end_sec"])
            if min(e0, he) > max(s0, hs):
                overlapped = True
                used_harsh.add(idx)
                s0 = min(s0, hs)
                e0 = max(e0, he)
        merged.append(
            {
                "start_sec": round(s0, 2),
                "end_sec": round(e0, 2),
                "reason": "pitch_sag_and_spectral_harshness" if overlapped else pw["reason"],
            }
        )
    for idx, hw in enumerate(harsh_windows):
        if idx not in used_harsh:
            merged.append(hw)
    merged.sort(key=lambda item: item["start_sec"])
    return merged


def maybe_separate_vocals(
    wav_path: Path,
    enable_demucs: bool,
    *,
    stems_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> tuple[Path, str | None, str | None]:
    if not enable_demucs:
        return wav_path, "skipped", None
    res = separate_vocals(
        wav_path,
        enable_demucs=True,
        allow_fallback=False,
        stems_dir=stems_dir or STEMS_DIR,
        cache_dir=cache_dir or LOCAL_CACHE_DIR,
    )
    if res.wav_path is not None:
        return res.wav_path, res.method, res.reason
    return wav_path, res.method, res.reason


def analyze_wav(
    wav_path: Path,
    *,
    bpm: float | None = None,
    enable_demucs: bool = False,
    prefer_crepe: bool = True,
    sample_data: bool = False,
    ref_audio_path: Path | None = None,
    offset_sec: float | None = None,
    transpose_semitones: float | None = None,
    sample_rate: int | None = None,
) -> dict[str, Any]:
    wav_path = wav_path.resolve()
    work_path, stem_status, stem_reason = maybe_separate_vocals(wav_path, enable_demucs)
    if work_path.suffix.lower() == ".wav" and sample_rate is None:
        audio = load_wav(work_path)
    else:
        audio = load_audio(
            work_path,
            sample_rate=sample_rate or 44100,
            cache_dir=LOCAL_CACHE_DIR,
        )

    hop_length = 256 if audio.sample_rate <= 24000 else 512 if len(audio.samples) / audio.sample_rate > 25.0 else 256
    frame_length = 1024 if audio.sample_rate <= 24000 else 2048
    track = track_pitch(
        audio.samples,
        audio.sample_rate,
        prefer_crepe=prefer_crepe,
        hop_length=hop_length,
        frame_length=frame_length,
    )
    rms_times, rms_db = frame_rms_db(
        audio.samples,
        audio.sample_rate,
        hop_length=track.hop_length or hop_length,
        frame_length=frame_length,
    )
    n = min(len(track.times_sec), len(rms_db))
    times = track.times_sec[:n]
    f0 = track.f0_hz[:n]
    voiced = track.voiced[:n]
    cents = track.cents_error[:n]
    rms = rms_db[:n]
    onsets = detect_onsets_sec(audio.samples, audio.sample_rate, hop_length=track.hop_length or hop_length)

    reasons: dict[str, str] = {}
    if stem_reason:
        reasons["stem_separation"] = stem_reason

    ref_comparison: ReferenceComparison | None = None
    if ref_audio_path is not None:
        ref_comparison = compare_against_reference(
            his_samples=audio.samples,
            his_sr=audio.sample_rate,
            his_track=track,
            his_rms_db=rms_db,
            ref_audio_path=Path(ref_audio_path).resolve(),
            offset_sec=offset_sec,
            enable_demucs=enable_demucs,
            prefer_crepe=prefer_crepe,
            transpose_semitones=transpose_semitones,
            cache_dir=LOCAL_CACHE_DIR,
            stems_dir=STEMS_DIR,
        )

    in_tune = None
    mean_abs = None
    if (
        ref_comparison is not None
        and ref_comparison.transposition.confidence >= 0.40
        and ref_comparison.pitch_vs_ref_in_tune_pct is not None
        and ref_comparison.pitch_vs_ref_mean_abs_cents is not None
    ):
        in_tune = ref_comparison.pitch_vs_ref_in_tune_pct
        mean_abs = ref_comparison.pitch_vs_ref_mean_abs_cents
    elif voiced.any():
        voiced_cents = cents[voiced]
        voiced_cents = voiced_cents[np.isfinite(voiced_cents)]
        if voiced_cents.size:
            in_tune = float(np.mean(np.abs(voiced_cents) <= IN_TUNE_CENTS) * 100.0)
            mean_abs = float(np.mean(np.abs(voiced_cents)))
            if ref_comparison is not None and ref_comparison.transposition.confidence < 0.40:
                reasons["pitch_vs_reference"] = (
                    f"low_transposition_confidence ({ref_comparison.transposition.confidence:.2f}); "
                    "using nearest-12TET fallback until clean stem separation (Demucs) is available"
                )
        else:
            reasons["pitch_in_tune_pct"] = "no_finite_cents"
            reasons["mean_abs_cents_error"] = "no_finite_cents"
    else:
        reasons["pitch_in_tune_pct"] = "no_voiced_frames"
        reasons["mean_abs_cents_error"] = "no_voiced_frames"

    drift = sustain_pitch_drift_cents(track)
    if drift is None:
        reasons["sustain_pitch_drift_cents"] = "no_sustain_run_over_0.6s"

    vibrato = vibrato_rate_hz(track)
    if vibrato is None:
        reasons["vibrato_rate_hz"] = "no_4_to_8hz_modulation_on_sustain"

    dyn = dynamic_range_db(rms, voiced)
    if dyn is None:
        reasons["dynamic_range_db"] = "not_enough_rms_frames"

    timing = mean_timing_offset_ms(onsets, bpm)
    if timing is None:
        reasons["avg_timing_offset_ms"] = (
            "bpm_missing_or_no_onsets; offset is vs isochronous grid from section 0.0 not backing beat grid"
        )

    hnr, hnr_reason = maybe_hnr_db(audio.samples, audio.sample_rate)
    if hnr is None and hnr_reason:
        reasons["hnr_db"] = hnr_reason

    if ref_comparison is not None:
        alignment_offset_ms = ref_comparison.alignment_offset_ms
        ref_dyn_gap = ref_comparison.ref_dynamic_gap_db
        if ref_dyn_gap is None:
            reasons["ref_dynamic_gap_db"] = "reference_dynamic_range_unavailable"
    else:
        alignment_offset_ms = None
        ref_dyn_gap = None
        reasons["alignment_offset_ms"] = "no_reference_or_backing_track"
        reasons["ref_dynamic_gap_db"] = "no_reference_envelope"

    vq = analyze_voice_quality(
        audio.samples,
        audio.sample_rate,
        times,
        rms,
        voiced,
        f0,
        hop_length=track.hop_length or hop_length,
    )

    windows = tension_windows(track)
    if windows is None:
        reasons["tension_flag_windows"] = "no_voiced_frames"
        windows_out: list[dict[str, Any]] | None = None
    else:
        windows_out = _merge_tension_windows(windows, vq.harshness_windows)

    parsed = None
    try:
        parsed = parse_filename(wav_path.name)
        curves_name = parsed.curves_filename()
    except ValueError:
        curves_name = f"{wav_path.stem}_curves.json"
        reasons["filename"] = "audio filename is not the Phase 1 convention; curves still written"

    # Downsample very long full-song curves to <=2400 frames for responsive browser charts
    step = max(1, math.ceil(n / 2400)) if n > 2400 else 1
    idx_slice = slice(0, n, step)
    c_times = times[idx_slice]
    c_f0 = f0[idx_slice]
    c_voiced = voiced[idx_slice]
    c_cents = cents[idx_slice]
    c_rms = rms[idx_slice]

    curves = {
        "schema_version": "1.0.0",
        "sample_data": sample_data,
        "time_base": "section_relative",
        "audio_file": wav_path.name,
        "sample_rate": audio.sample_rate,
        "hop_length": int((track.hop_length or hop_length) * step),
        "pitch_tracker": track.tracker,
        "times_sec": [round(float(x), 4) for x in c_times],
        "f0_hz": [None if not c_voiced[i] or not np.isfinite(c_f0[i]) else round(float(c_f0[i]), 2) for i in range(len(c_times))],
        "cents_error": [
            None if not c_voiced[i] or not np.isfinite(c_cents[i]) else round(float(c_cents[i]), 2) for i in range(len(c_times))
        ],
        "voiced": [bool(v) for v in c_voiced],
        "rms_db": [None if not np.isfinite(c_rms[i]) else round(float(c_rms[i]), 2) for i in range(len(c_times))],
        "onsets_sec": [round(float(x), 4) for x in onsets],
        "notes": "Frame times are seconds from file start, which must be the section start (0.0s).",
    }
    curve_errors = validate_curves_document(curves)
    if curve_errors:
        raise ValueError("curves JSON failed schema: " + "; ".join(curve_errors))

    ref_curves_sidecar = None
    if ref_comparison is not None:
        r_f0 = ref_comparison.aligned_ref_f0_transposed_hz[:n][idx_slice]
        r_rms = ref_comparison.aligned_ref_rms_db[:n][idx_slice]
        r_cents = ref_comparison.cents_vs_ref[:n][idx_slice]
        ref_curves_sidecar = {
            "reference_path": ref_comparison.reference_path,
            "stem_method": ref_comparison.stem_method,
            "offset_sec": ref_comparison.offset.his_vs_ref_sec,
            "transposition": ref_comparison.transposition.as_dict(),
            "times_sec": curves["times_sec"],
            "ref_f0_transposed_hz": [None if not np.isfinite(v) else round(float(v), 2) for v in r_f0],
            "ref_rms_db": [None if not np.isfinite(v) else round(float(v), 2) for v in r_rms],
            "cents_vs_ref": [None if not np.isfinite(v) else round(float(v), 2) for v in r_cents],
        }

    metrics = {
        "alignment_offset_ms": alignment_offset_ms,
        "pitch_in_tune_pct": in_tune,
        "mean_abs_cents_error": mean_abs,
        "sustain_pitch_drift_cents": drift,
        "vibrato_rate_hz": vibrato,
        "dynamic_range_db": dyn,
        "ref_dynamic_gap_db": ref_dyn_gap,
        "avg_timing_offset_ms": timing,
        "hnr_db": hnr,
        "tension_flag_windows": windows_out,
        "curve_data_uri": f"analytics/{curves_name}",
        "pitch_tracker": track.tracker,
        "stem_separation": stem_status,
        "unavailable_reasons": reasons,
        "optional_stack": describe_optional_stack(),
    }
    return {
        "metrics": metrics,
        "curves": curves,
        "curves_name": curves_name,
        "parsed": parsed,
        "voice_quality": vq.as_dict(),
        "reference_summary": ref_comparison.summary_dict() if ref_comparison else None,
        "ref_curves": ref_curves_sidecar,
        "_runtime": {
            "samples": audio.samples,
            "sample_rate": audio.sample_rate,
            "times_sec": times,
            "rms_db": rms,
            "voiced": voiced,
            "pitch_track": track,
            "ref_comparison": ref_comparison,
        },
    }


def _relpath(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def write_analysis(
    wav_path: Path,
    *,
    song_path: Path | None = None,
    take_id: str | None = None,
    bpm: float | None = None,
    enable_demucs: bool = False,
    sample_data: bool = False,
    analytics_dir: Path | None = None,
    ref_audio_path: Path | None = None,
    offset_sec: float | None = None,
    transpose_semitones: float | None = None,
    curve_uri_prefix: str = "analytics",
    include_runtime: bool = False,
) -> dict[str, Any]:
    result = analyze_wav(
        wav_path,
        bpm=bpm,
        enable_demucs=enable_demucs,
        sample_data=sample_data,
        ref_audio_path=ref_audio_path,
        offset_sec=offset_sec,
        transpose_semitones=transpose_semitones,
    )
    out_dir = analytics_dir or ANALYTICS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    curves_path = out_dir / result["curves_name"]
    curves_path.write_text(json.dumps(result["curves"], indent=2), encoding="utf-8")

    result["metrics"]["curve_data_uri"] = f"{curve_uri_prefix.rstrip('/')}/{result['curves_name']}"

    ref_curves_path = None
    if result.get("ref_curves") is not None:
        ref_name = result["curves_name"].replace("_curves.json", "_ref_curves.json")
        if ref_name == result["curves_name"]:
            ref_name = f"{Path(result['curves_name']).stem}_ref.json"
        ref_curves_path = out_dir / ref_name
        ref_curves_path.write_text(json.dumps(result["ref_curves"], indent=2), encoding="utf-8")

    updated_song = None
    if song_path is not None:
        document = json.loads(song_path.read_text(encoding="utf-8"))
        metrics = {k: v for k, v in result["metrics"].items() if k != "optional_stack"}
        matched = _patch_take_metrics(document, metrics, take_id=take_id, wav_name=wav_path.name)
        if not matched:
            raise ValueError(f"No take in {song_path} matched {wav_path.name} (take_id={take_id!r})")
        errors = validate_song_document(document)
        if errors:
            raise ValueError("Updated song JSON failed contract:\n" + "\n".join(errors))
        song_path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        updated_song = _relpath(song_path)

    payload: dict[str, Any] = {
        "audio": str(wav_path),
        "curves_path": _relpath(curves_path),
        "ref_curves_path": _relpath(ref_curves_path) if ref_curves_path else None,
        "song_path": updated_song,
        "metrics": {k: v for k, v in result["metrics"].items() if k != "optional_stack"},
        "voice_quality": result.get("voice_quality"),
        "reference_summary": result.get("reference_summary"),
        "pitch_tracker": result["metrics"]["pitch_tracker"],
        "optional_stack": result["metrics"]["optional_stack"],
    }
    if include_runtime:
        payload["_runtime"] = result.get("_runtime")
    return payload


def _patch_take_metrics(
    document: dict[str, Any],
    metrics: dict[str, Any],
    *,
    take_id: str | None,
    wav_name: str,
) -> bool:
    for section in document.get("sections") or []:
        for take in section.get("takes") or []:
            if take_id and take.get("id") != take_id:
                continue
            audio_file = take.get("audio_file", "")
            if take_id or audio_file == wav_name or Path(audio_file).stem == Path(wav_name).stem:
                take["acoustic_metrics"] = metrics
                return True
    return False
