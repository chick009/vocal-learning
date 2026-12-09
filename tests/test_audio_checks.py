from pathlib import Path

import numpy as np

from vocal_practice.audio_checks import check_audio, write_wav_mono


def test_reports_sample_rate_channels_duration_and_clipping(tmp_path: Path) -> None:
    sr = 44100
    t = np.arange(int(sr * 1.0)) / sr
    clean = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    path = tmp_path / "clean.wav"
    write_wav_mono(path, clean, sr)
    report = check_audio(path)
    assert report.ok
    assert report.sample_rate == sr
    assert report.channels == 1
    assert report.duration_sec is not None and 0.9 < report.duration_sec < 1.1
    assert report.clipped_samples == 0

    clipped = np.clip(clean * 8.0, -1.0, 1.0)
    clipped_path = tmp_path / "clipped.wav"
    write_wav_mono(clipped_path, clipped, sr)
    clipped_report = check_audio(clipped_path)
    assert clipped_report.readable
    assert clipped_report.clipped_samples and clipped_report.clipped_samples > 0
    assert any("clipping" in item for item in clipped_report.warnings)


def test_non_wav_is_a_hard_error(tmp_path: Path) -> None:
    path = tmp_path / "take.m4a"
    path.write_bytes(b"not a wav")
    report = check_audio(path)
    assert not report.ok
    assert report.errors
