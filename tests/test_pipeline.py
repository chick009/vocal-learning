from pathlib import Path

import numpy as np

from vocal_practice.analysis.pipeline import analyze_wav, write_analysis
from vocal_practice.audio_checks import write_wav_mono
from vocal_practice.fixtures import synthesize_a4_drift, write_fixture_wav
from vocal_practice.paths import SONGS_DIR
from vocal_practice.schema_validate import validate_curves_document, validate_song_file


def test_fixture_pitch_drift_is_negative_and_not_invented(tmp_path: Path) -> None:
    wav = tmp_path / "fixture-a4-drift_sustain_20261209_t01.wav"
    write_wav_mono(wav, synthesize_a4_drift(), 44100)
    result = analyze_wav(wav, bpm=60.0, prefer_crepe=False, sample_data=True)
    metrics = result["metrics"]
    assert metrics["pitch_tracker"] == "yin_numpy"
    assert metrics["mean_abs_cents_error"] is not None
    assert metrics["pitch_in_tune_pct"] is not None
    assert metrics["sustain_pitch_drift_cents"] is not None
    assert metrics["sustain_pitch_drift_cents"] < -15
    assert metrics["dynamic_range_db"] is not None
    assert metrics["hnr_db"] is None
    assert "parselmouth" in metrics["unavailable_reasons"]["hnr_db"]
    assert metrics["alignment_offset_ms"] is None
    assert "no_reference" in metrics["unavailable_reasons"]["alignment_offset_ms"]
    assert metrics["ref_dynamic_gap_db"] is None
    errors = validate_curves_document(result["curves"])
    assert errors == []
    voiced = [hz for hz in result["curves"]["f0_hz"] if hz is not None]
    assert voiced
    assert min(voiced) < 435


def test_write_analysis_updates_song_json(tmp_path: Path) -> None:
    wav = write_fixture_wav(tmp_path / "fixture-a4-drift_sustain_20261209_t01.wav")
    song_src = (SONGS_DIR / "fixture-a4-drift.json").read_text(encoding="utf-8")
    song_path = tmp_path / "fixture-a4-drift.json"
    song_path.write_text(song_src, encoding="utf-8")
    analytics = tmp_path / "analytics"
    payload = write_analysis(
        wav,
        song_path=song_path,
        take_id="t01",
        bpm=60.0,
        sample_data=True,
        analytics_dir=analytics,
    )
    curves_file = analytics / Path(payload["curves_path"]).name
    assert curves_file.is_file()
    _document, errors = validate_song_file(song_path)
    assert errors == []
    document, _ = validate_song_file(song_path)
    metrics = document["sections"][0]["takes"][0]["acoustic_metrics"]
    assert metrics["curve_data_uri"].endswith("_curves.json")
    assert metrics["sustain_pitch_drift_cents"] is not None


def test_pure_a4_is_near_zero_cents(tmp_path: Path) -> None:
    sr = 44100
    t = np.arange(int(sr * 1.5)) / sr
    samples = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    wav = tmp_path / "fixture-a4-drift_sustain_20261209_t02.wav"
    write_wav_mono(wav, samples, sr)
    metrics = analyze_wav(wav, prefer_crepe=False)["metrics"]
    assert metrics["mean_abs_cents_error"] is not None
    assert metrics["mean_abs_cents_error"] < 15
    assert metrics["pitch_in_tune_pct"] is not None
    assert metrics["pitch_in_tune_pct"] > 80
