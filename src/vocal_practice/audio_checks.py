from __future__ import annotations

import math
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

CLIP_ABS_FLOAT = 0.99
MIN_SAMPLE_RATE = 16000
RECOMMENDED_SAMPLE_RATE = 44100
MIN_DURATION_SEC = 0.4
MAX_SECTION_DURATION_SEC = 180.0


class AudioCheckError(ValueError):
    """Audio file cannot be read or fails a hard hygiene check."""


@dataclass(frozen=True)
class WavAudio:
    samples: np.ndarray
    sample_rate: int
    channels: int
    sample_format: str


@dataclass
class AudioReport:
    path: str
    readable: bool
    sample_rate: int | None
    channels: int | None
    duration_sec: float | None
    sample_format: str | None
    peak_abs: float | None
    clipped_samples: int | None
    clipped_ratio: float | None
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def ok(self) -> bool:
        return self.readable and not self.errors


def load_wav(path: Path) -> WavAudio:
    """Load a WAV as float32 mono in [-1, 1] using the stdlib wave module."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frames = handle.getnframes()
            raw = handle.readframes(frames)
    except (OSError, wave.Error) as exc:
        raise AudioCheckError(f"Cannot read WAV {path}: {exc}") from exc

    if sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        sample_format = "int16"
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
        sample_format = "int32"
    elif sample_width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        sample_format = "uint8"
    else:
        raise AudioCheckError(f"Unsupported sample width {sample_width} in {path}")

    if channels < 1:
        raise AudioCheckError(f"WAV {path} has no channels")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return WavAudio(
        samples=np.asarray(data, dtype=np.float32),
        sample_rate=int(sample_rate),
        channels=int(channels),
        sample_format=sample_format,
    )


def check_audio(path: Path) -> AudioReport:
    suffix = path.suffix.lower()
    if suffix != ".wav":
        return AudioReport(
            path=str(path),
            readable=False,
            sample_rate=None,
            channels=None,
            duration_sec=None,
            sample_format=None,
            peak_abs=None,
            clipped_samples=None,
            clipped_ratio=None,
            errors=[
                f"Phase 1 audio check only decodes WAV without extra codecs; got {suffix}. "
                "Convert a copy for analysis and keep the original in original_audio_file."
            ],
        )
    if not path.is_file():
        return AudioReport(
            path=str(path),
            readable=False,
            sample_rate=None,
            channels=None,
            duration_sec=None,
            sample_format=None,
            peak_abs=None,
            clipped_samples=None,
            clipped_ratio=None,
            errors=[f"File not found: {path}"],
        )

    try:
        wav = load_wav(path)
    except AudioCheckError as exc:
        return AudioReport(
            path=str(path),
            readable=False,
            sample_rate=None,
            channels=None,
            duration_sec=None,
            sample_format=None,
            peak_abs=None,
            clipped_samples=None,
            clipped_ratio=None,
            errors=[str(exc)],
        )

    samples = wav.samples
    duration = float(len(samples) / wav.sample_rate) if wav.sample_rate else 0.0
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    clipped = int(np.sum(np.abs(samples) >= CLIP_ABS_FLOAT))
    ratio = float(clipped / len(samples)) if len(samples) else 0.0
    warnings: list[str] = []
    errors: list[str] = []

    if wav.sample_rate < MIN_SAMPLE_RATE:
        errors.append(f"sample_rate {wav.sample_rate} Hz is below {MIN_SAMPLE_RATE} Hz")
    elif wav.sample_rate < RECOMMENDED_SAMPLE_RATE:
        warnings.append(
            f"sample_rate {wav.sample_rate} Hz is usable but below recommended {RECOMMENDED_SAMPLE_RATE} Hz"
        )
    if wav.channels != 1:
        warnings.append(f"{wav.channels} channel(s); dry vocal takes should be mono")
    if duration < MIN_DURATION_SEC:
        warnings.append(f"duration {duration:.3f}s is very short for a section take")
    if duration > MAX_SECTION_DURATION_SEC:
        warnings.append(f"duration {duration:.1f}s looks like a full song, not a section take")
    if clipped:
        warnings.append(f"clipping: {clipped} samples ({ratio:.4%}) at |x| >= {CLIP_ABS_FLOAT}")
    if peak < 0.05:
        warnings.append(f"peak {peak:.4f} is very quiet; check mic gain")

    return AudioReport(
        path=str(path),
        readable=True,
        sample_rate=wav.sample_rate,
        channels=wav.channels,
        duration_sec=duration,
        sample_format=wav.sample_format,
        peak_abs=peak,
        clipped_samples=clipped,
        clipped_ratio=ratio,
        warnings=warnings,
        errors=errors,
    )


def write_wav_mono(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    clipped = np.clip(samples.astype(np.float64), -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def rms_dbfs(samples: np.ndarray, floor_db: float = -80.0) -> float:
    if samples.size == 0:
        return floor_db
    mean_square = float(np.mean(np.square(samples.astype(np.float64))))
    if mean_square <= 0.0:
        return floor_db
    return max(20.0 * math.log10(math.sqrt(mean_square)), floor_db)
