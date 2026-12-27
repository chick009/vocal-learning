from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from vocal_practice.audio_checks import AudioCheckError, WavAudio, load_wav

SUPPORTED_EXTENSIONS = {".wav", ".m4a", ".mp3", ".aac", ".flac", ".ogg", ".aiff", ".aif", ".caf", ".mp4"}
DEFAULT_TRANSCODE_SR = 44100


@dataclass(frozen=True)
class TranscodeResult:
    wav_path: Path
    original_path: Path
    transcoded: bool
    decoder: str
    is_temp: bool


def available_decoders() -> dict[str, str | None]:
    return {
        "afconvert": shutil.which("afconvert") or ("/usr/bin/afconvert" if Path("/usr/bin/afconvert").is_file() else None),
        "ffmpeg": shutil.which("ffmpeg"),
    }


def _file_fingerprint(path: Path) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def transcode_to_wav(
    src_path: Path,
    dest_path: Path | None = None,
    *,
    sample_rate: int = DEFAULT_TRANSCODE_SR,
    channels: int | None = 1,
    cache_dir: Path | None = None,
) -> TranscodeResult:
    """Convert a non-WAV audio file (.m4a/.mp3/etc.) into PCM 16-bit WAV without touching the original."""
    src = Path(src_path).resolve()
    if not src.is_file():
        raise AudioCheckError(f"Audio file not found: {src}")

    if src.suffix.lower() == ".wav" and dest_path is None:
        return TranscodeResult(
            wav_path=src,
            original_path=src,
            transcoded=False,
            decoder="stdlib_wave",
            is_temp=False,
        )

    is_temp = False
    if dest_path is not None:
        out_path = Path(dest_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
    elif cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        ch_tag = f"ch{channels}" if channels else "orig"
        out_path = cache_dir / f"{src.stem}_{_file_fingerprint(src)}_{sample_rate}_{ch_tag}.wav"
        if out_path.is_file() and out_path.stat().st_size > 44:
            return TranscodeResult(
                wav_path=out_path,
                original_path=src,
                transcoded=True,
                decoder="cached_wav",
                is_temp=False,
            )
    else:
        fd, tmp = tempfile.mkstemp(prefix="vocal_practice_", suffix=".wav")
        Path(tmp).unlink(missing_ok=True)
        out_path = Path(tmp)
        is_temp = True

    decoders = available_decoders()
    errors: list[str] = []

    if decoders["afconvert"]:
        cmd = [
            decoders["afconvert"],
            "-f",
            "WAVE",
            "-d",
            f"LEI16@{sample_rate}",
        ]
        if channels is not None:
            cmd.extend(["-c", str(channels)])
        cmd.extend([str(src), str(out_path)])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 44:
            return TranscodeResult(
                wav_path=out_path,
                original_path=src,
                transcoded=True,
                decoder="afconvert",
                is_temp=is_temp,
            )
        errors.append(f"afconvert failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()}")
        out_path.unlink(missing_ok=True)

    if decoders["ffmpeg"]:
        cmd = [
            decoders["ffmpeg"],
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-ar",
            str(sample_rate),
        ]
        if channels is not None:
            cmd.extend(["-ac", str(channels)])
        cmd.append(str(out_path))
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 44:
            return TranscodeResult(
                wav_path=out_path,
                original_path=src,
                transcoded=True,
                decoder="ffmpeg",
                is_temp=is_temp,
            )
        errors.append(f"ffmpeg failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()}")
        out_path.unlink(missing_ok=True)

    detail = "; ".join(errors) if errors else "no afconvert or ffmpeg found in PATH"
    raise AudioCheckError(f"Cannot decode {src.name}: {detail}")


def load_wav_multichannel(path: Path) -> tuple[np.ndarray, int, int]:
    """Load a WAV preserving channels as float32 shape (n_samples, channels) in [-1, 1]."""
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
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif sample_width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise AudioCheckError(f"Unsupported sample width {sample_width} in {path}")

    if channels < 1:
        raise AudioCheckError(f"WAV {path} has no channels")
    reshaped = data.reshape(-1, channels)
    return reshaped, int(sample_rate), int(channels)


def load_audio(
    path: Path,
    *,
    sample_rate: int = DEFAULT_TRANSCODE_SR,
    cache_dir: Path | None = None,
) -> WavAudio:
    """Load any supported audio format (.wav, .m4a, .mp3, etc.) as float32 mono WavAudio."""
    src = Path(path).resolve()
    if src.suffix.lower() == ".wav":
        return load_wav(src)
    result = transcode_to_wav(src, sample_rate=sample_rate, channels=1, cache_dir=cache_dir)
    try:
        return load_wav(result.wav_path)
    finally:
        if result.is_temp:
            result.wav_path.unlink(missing_ok=True)


def load_audio_stereo(
    path: Path,
    *,
    sample_rate: int = DEFAULT_TRANSCODE_SR,
    cache_dir: Path | None = None,
) -> tuple[np.ndarray, int, int]:
    """Load any supported audio format preserving stereo channels when available."""
    src = Path(path).resolve()
    if src.suffix.lower() == ".wav":
        return load_wav_multichannel(src)
    result = transcode_to_wav(src, sample_rate=sample_rate, channels=None, cache_dir=cache_dir)
    try:
        return load_wav_multichannel(result.wav_path)
    finally:
        if result.is_temp:
            result.wav_path.unlink(missing_ok=True)
