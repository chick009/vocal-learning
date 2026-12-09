from __future__ import annotations

from pathlib import Path

import numpy as np

from vocal_practice.audio_checks import write_wav_mono
from vocal_practice.paths import RECORDINGS_DIR

FIXTURE_SONG_ID = "fixture-a4-drift"
FIXTURE_SECTION = "sustain"
FIXTURE_DATE = "20261209"
FIXTURE_TAKE = "t01"
FIXTURE_SR = 44100
FIXTURE_SECONDS = 3.0


def fixture_wav_name() -> str:
    return f"{FIXTURE_SONG_ID}_{FIXTURE_SECTION}_{FIXTURE_DATE}_{FIXTURE_TAKE}.wav"


def fixture_wav_path(recordings_dir: Path | None = None) -> Path:
    return (recordings_dir or RECORDINGS_DIR) / fixture_wav_name()


def synthesize_a4_drift(
    sample_rate: int = FIXTURE_SR,
    duration_sec: float = FIXTURE_SECONDS,
    start_hz: float = 440.0,
    drift_cents: float = -50.0,
) -> np.ndarray:
    """Dry synthetic vocal-like take: silence, one sustain drifting flat, silence.

    This is labelled sample/fixture data. It is not a human recording.
    """
    n = int(sample_rate * duration_sec)
    t = np.arange(n) / sample_rate
    start = 0.20
    end = 2.80
    voiced = (t >= start) & (t <= end)
    local = np.clip(t - start, 0, None)
    span = end - start
    cents = np.where(voiced, drift_cents * (local / span), 0.0)
    freq = start_hz * (2.0 ** (cents / 1200.0))
    phase = np.cumsum(2.0 * np.pi * freq / sample_rate)
    # Mild harmonic + amplitude swell so RMS/dynamic-range are non-trivial.
    amp = np.zeros_like(t)
    amp[voiced] = 0.18 + 0.22 * np.sin(np.pi * (t[voiced] - start) / span) ** 2
    tone = np.sin(phase) + 0.18 * np.sin(2.0 * phase)
    samples = (amp * tone).astype(np.float64)
    fade = int(0.01 * sample_rate)
    voice_idx = np.where(voiced)[0]
    if fade > 0 and len(voice_idx):
        samples[voice_idx[:fade]] *= np.linspace(0, 1, fade)
        samples[voice_idx[-fade:]] *= np.linspace(1, 0, fade)
    return samples.astype(np.float32)


def write_fixture_wav(path: Path | None = None) -> Path:
    target = path or fixture_wav_path()
    samples = synthesize_a4_drift()
    write_wav_mono(target, samples, FIXTURE_SR)
    return target
