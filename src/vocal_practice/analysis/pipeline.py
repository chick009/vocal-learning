from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from vocal_practice.analysis.loudness import dynamic_range_db, frame_rms_db
from vocal_practice.analysis.onset import detect_onsets_sec, mean_timing_offset_ms
from vocal_practice.analysis.optional_backends import (
    demucs_mod,
    describe_optional_stack,
    parselmouth_mod,
)
from vocal_practice.analysis.pitch import PitchTrack, track_pitch
from vocal_practice.audio_checks import load_wav
from vocal_practice.filenames import parse_filename
from vocal_practice.paths import ANALYTICS_DIR, REPO_ROOT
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


def sustain_pitch_drift_cents(track: PitchTrack) -> float | None:
    run = _longest_voiced_run(track.voiced)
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
    run = _longest_voiced_run(track.voiced)
    if run is None:
        return None
    start, end = run
    cents = track.cents_error[start:end]
    voiced = track.voiced[start:end]
    series = cents[voiced]
    if series.size < 24 or not np.all(np.isfinite(series)):
        return None
    trend_x = np.arange(len(series), dtype=np.float64)
    slope, intercept = np.polyfit(trend_x, series, 1)
    series = series - (slope * trend_x + intercept)
    if float(np.std(series)) < 12.0:
        return None
    hop_sec = float(np.median(np.diff(track.times_sec))) if len(track.times_sec) > 1 else 0.0
    if hop_sec <= 0:
        return None
    spectrum = np.abs(np.fft.rfft(series * np.hanning(len(series))))
    freqs = np.fft.rfftfreq(len(series), d=hop_sec)
    band = (freqs >= 4.0) & (freqs <= 8.0)
    if not np.any(band):
        return None
    peak = freqs[band][int(np.argmax(spectrum[band]))]
    return float(peak)


def tension_windows(track: PitchTrack) -> list[dict[str, Any]] | None:
    if track.voiced.sum() < 8:
        return None
    flags: list[dict[str, Any]] = []
    run = _longest_voiced_run(track.voiced)
    if run is None:
        return []
    start, end = run
    drift = sustain_pitch_drift_cents(track)
    if drift is not None and drift <= -20.0:
        flags.append(
            {
                "start_sec": float(track.times_sec[start]),
                "end_sec": float(track.times_sec[end - 1]),
                "reason": "pitch_sag",
            }
        )
    return flags


def maybe_hnr_db(samples: np.ndarray, sample_rate: int) -> tuple[float | None, str | None]:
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


def maybe_separate_vocals(wav_path: Path, enable_demucs: bool) -> tuple[Path, str | None, str | None]:
    if not enable_demucs:
        return wav_path, "skipped", None
    if demucs_mod is None:
        return wav_path, "skipped", "demucs_not_installed"
    return wav_path, "skipped", "demucs_installed_but_not_invoked_in_skeleton"


def analyze_wav(
    wav_path: Path,
    *,
    bpm: float | None = None,
    enable_demucs: bool = False,
    prefer_crepe: bool = True,
    sample_data: bool = False,
) -> dict[str, Any]:
    wav_path = wav_path.resolve()
    audio = load_wav(wav_path)
    work_path, stem_status, stem_reason = maybe_separate_vocals(wav_path, enable_demucs)
    if work_path != wav_path:
        audio = load_wav(work_path)

    track = track_pitch(audio.samples, audio.sample_rate, prefer_crepe=prefer_crepe)
    rms_times, rms_db = frame_rms_db(audio.samples, audio.sample_rate, hop_length=track.hop_length or 256)
    n = min(len(track.times_sec), len(rms_db))
    times = track.times_sec[:n]
    f0 = track.f0_hz[:n]
    voiced = track.voiced[:n]
    cents = track.cents_error[:n]
    rms = rms_db[:n]
    onsets = detect_onsets_sec(audio.samples, audio.sample_rate, hop_length=track.hop_length or 256)

    reasons: dict[str, str] = {}
    if stem_reason:
        reasons["stem_separation"] = stem_reason

    in_tune = None
    mean_abs = None
    if voiced.any():
        voiced_cents = cents[voiced]
        voiced_cents = voiced_cents[np.isfinite(voiced_cents)]
        if voiced_cents.size:
            in_tune = float(np.mean(np.abs(voiced_cents) <= IN_TUNE_CENTS) * 100.0)
            mean_abs = float(np.mean(np.abs(voiced_cents)))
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

    reasons["alignment_offset_ms"] = "no_reference_or_backing_track"
    reasons["ref_dynamic_gap_db"] = "no_reference_envelope"

    windows = tension_windows(track)
    if windows is None:
        reasons["tension_flag_windows"] = "no_voiced_frames"
        windows_out: list[dict[str, Any]] | None = None
    else:
        windows_out = windows

    parsed = None
    try:
        parsed = parse_filename(wav_path.name)
        curves_name = parsed.curves_filename()
    except ValueError:
        curves_name = f"{wav_path.stem}_curves.json"
        reasons["filename"] = "audio filename is not the Phase 1 convention; curves still written"

    curves = {
        "schema_version": "1.0.0",
        "sample_data": sample_data,
        "time_base": "section_relative",
        "audio_file": wav_path.name,
        "sample_rate": audio.sample_rate,
        "hop_length": int(track.hop_length or 256),
        "pitch_tracker": track.tracker,
        "times_sec": [float(x) for x in times],
        "f0_hz": [None if not voiced[i] or not np.isfinite(f0[i]) else float(f0[i]) for i in range(n)],
        "cents_error": [
            None if not voiced[i] or not np.isfinite(cents[i]) else float(cents[i]) for i in range(n)
        ],
        "voiced": [bool(v) for v in voiced],
        "rms_db": [None if not np.isfinite(rms[i]) else float(rms[i]) for i in range(n)],
        "onsets_sec": [float(x) for x in onsets],
        "notes": "Frame times are seconds from file start, which must be the section start (0.0s).",
    }
    curve_errors = validate_curves_document(curves)
    if curve_errors:
        raise ValueError("curves JSON failed schema: " + "; ".join(curve_errors))

    metrics = {
        "alignment_offset_ms": None,
        "pitch_in_tune_pct": in_tune,
        "mean_abs_cents_error": mean_abs,
        "sustain_pitch_drift_cents": drift,
        "vibrato_rate_hz": vibrato,
        "dynamic_range_db": dyn,
        "ref_dynamic_gap_db": None,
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
) -> dict[str, Any]:
    result = analyze_wav(
        wav_path,
        bpm=bpm,
        enable_demucs=enable_demucs,
        sample_data=sample_data,
    )
    out_dir = analytics_dir or ANALYTICS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    curves_path = out_dir / result["curves_name"]
    curves_path.write_text(json.dumps(result["curves"], indent=2), encoding="utf-8")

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

    return {
        "audio": str(wav_path),
        "curves_path": _relpath(curves_path),
        "song_path": updated_song,
        "metrics": {k: v for k, v in result["metrics"].items() if k != "optional_stack"},
        "pitch_tracker": result["metrics"]["pitch_tracker"],
        "optional_stack": result["metrics"]["optional_stack"],
    }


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
