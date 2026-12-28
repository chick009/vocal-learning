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


def decode_pcm_bytes(raw: bytes, sample_width: int, path: Path) -> tuple[np.ndarray, str]:
    """Decode signed/unsigned PCM byte stream (8, 16, 24, or 32 bit) into float32 in [-1, 1]."""
    if sample_width == 2:
        return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0, "int16"
    if sample_width == 3:
        raw_u8 = np.frombuffer(raw, dtype=np.uint8)
        if raw_u8.size % 3 != 0:
            raise AudioCheckError(f"Truncated 24-bit PCM data in {path}")
        triplets = raw_u8.reshape(-1, 3).astype(np.int32)
        signed = triplets[:, 0] | (triplets[:, 1] << 8) | (triplets[:, 2] << 16)
        signed = np.where(signed >= 0x800000, signed - 0x1000000, signed)
        return signed.astype(np.float32) / 8388608.0, "int24"
    if sample_width == 4:
        return np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0, "int32"
    if sample_width == 1:
        return (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0, "uint8"
    raise AudioCheckError(f"Unsupported sample width {sample_width} in {path}")


def load_wav(path: Path) -> WavAudio:
    """Load a WAV as float32 mono in [-1, 1], supporting 8/16/24/32-bit PCM and IEEE float WAV."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frames = handle.getnframes()
            raw = handle.readframes(frames)
    except (OSError, wave.Error) as exc:
        # Fallback for IEEE float WAV (format tag 3) via soundfile or scipy.io.wavfile
        try:
            import soundfile as sf  # type: ignore[import-not-found]

            arr, sr = sf.read(str(path), dtype="float32", always_2d=True)
            channels = int(arr.shape[1])
            mono = arr.mean(axis=1) if channels > 1 else arr[:, 0]
            return WavAudio(
                samples=np.asarray(mono, dtype=np.float32),
                sample_rate=int(sr),
                channels=channels,
                sample_format="float32",
            )
        except Exception:
            pass
        try:
            from scipy.io import wavfile

            sr, arr = wavfile.read(str(path))
            if np.issubdtype(arr.dtype, np.floating):
                data = arr.astype(np.float32)
                sample_format = str(arr.dtype)
            elif arr.dtype == np.uint8:
                data = (arr.astype(np.float32) - 128.0) / 128.0
                sample_format = "uint8"
            elif arr.dtype == np.int16:
                data = arr.astype(np.float32) / 32768.0
                sample_format = "int16"
            elif arr.dtype == np.int32:
                data = arr.astype(np.float32) / 2147483648.0
                sample_format = "int32"
            else:
                raise AudioCheckError(f"Unsupported WAV dtype {arr.dtype} in {path}")
            channels = int(data.shape[1]) if data.ndim > 1 else 1
            if data.ndim > 1:
                data = data.mean(axis=1)
            return WavAudio(
                samples=np.asarray(data, dtype=np.float32),
                sample_rate=int(sr),
                channels=channels,
                sample_format=sample_format,
            )
        except Exception:
            raise AudioCheckError(f"Cannot read WAV {path}: {exc}") from exc

    data, sample_format = decode_pcm_bytes(raw, sample_width, path)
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

    warnings: list[str] = []
    errors: list[str] = []
    source_sr: int | None = None
    source_channels: int | None = None

    try:
        if suffix == ".wav":
            wav = load_wav(path)
        else:
            from vocal_practice.audio_io import SUPPORTED_EXTENSIONS, load_audio, probe_audio_metadata

            if suffix not in SUPPORTED_EXTENSIONS:
                raise AudioCheckError(
                    f"Unsupported audio format {suffix}; supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}."
                )
            probed = probe_audio_metadata(path)
            if probed is not None:
                source_sr = probed.sample_rate
                source_channels = probed.channels
            wav = load_audio(path)
            warnings.append(
                f"decoded {suffix} via transcoder copy; keep the original file in original_audio_file"
            )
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
    reported_sr = source_sr or wav.sample_rate
    reported_channels = source_channels or wav.channels
    duration = float(len(samples) / wav.sample_rate) if wav.sample_rate else 0.0
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    clipped = int(np.sum(np.abs(samples) >= CLIP_ABS_FLOAT))
    ratio = float(clipped / len(samples)) if len(samples) else 0.0

    if reported_sr < MIN_SAMPLE_RATE:
        errors.append(f"sample_rate {reported_sr} Hz is below {MIN_SAMPLE_RATE} Hz")
    elif reported_sr < RECOMMENDED_SAMPLE_RATE:
        warnings.append(
            f"sample_rate {reported_sr} Hz is usable but below recommended {RECOMMENDED_SAMPLE_RATE} Hz"
        )
    if reported_channels != 1:
        warnings.append(f"{reported_channels} channel(s); dry vocal takes should be mono")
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
        sample_rate=reported_sr,
        channels=reported_channels,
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
