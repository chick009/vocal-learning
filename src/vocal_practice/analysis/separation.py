from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

from vocal_practice.analysis.optional_backends import get_demucs
from vocal_practice.audio_checks import WavAudio, load_wav, write_wav_mono
from vocal_practice.audio_io import load_audio, load_audio_stereo
from vocal_practice.paths import STEMS_DIR


@dataclass(frozen=True)
class SeparationResult:
    wav_path: Path | None
    audio: WavAudio
    method: str  # "demucs" | "center_bandpass_fallback" | "none" | "skipped"
    reason: str | None = None


def _stem_cache_key(path: Path) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _vocal_bandpass(samples: np.ndarray, sample_rate: int, low_hz: float = 85.0, high_hz: float = 4200.0) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float64)
    if arr.size < 32 or sample_rate <= 0:
        return arr.astype(np.float32)
    nyq = sample_rate * 0.5
    hi = min(high_hz, nyq * 0.92)
    lo = min(low_hz, hi * 0.5)
    sos = butter(4, [lo / nyq, hi / nyq], btype="bandpass", output="sos")
    filtered = sosfiltfilt(sos, arr)
    peak = float(np.max(np.abs(filtered))) if filtered.size else 0.0
    if peak > 0.98:
        filtered = filtered * (0.95 / peak)
    return filtered.astype(np.float32)


def center_bandpass_vocals(audio_path: Path, *, sample_rate: int = 22050, cache_dir: Path | None = None) -> WavAudio:
    """Zero-dependency fallback vocal emphasis for stereo mixes: center-weighted mid minus attenuated side + vocal bandpass."""
    channels_data, sr, n_ch = load_audio_stereo(audio_path, sample_rate=sample_rate, cache_dir=cache_dir)
    if n_ch >= 2:
        left = channels_data[:, 0].astype(np.float64)
        right = channels_data[:, 1].astype(np.float64)
        mid = 0.5 * (left + right)
        side = 0.5 * (left - right)
        # Emphasize center-panned lead vocal while mildly suppressing wide stereo accompaniment.
        mid_rms = np.sqrt(np.mean(mid * mid)) + 1e-8
        side_rms = np.sqrt(np.mean(side * side)) + 1e-8
        # Spectral-domain soft center mask per frame
        hop = 512
        n_fft = 2048
        if len(mid) >= n_fft:
            n_frames = 1 + (len(mid) - n_fft) // hop
            win = np.hanning(n_fft)
            out = np.zeros(len(mid), dtype=np.float64)
            norm = np.zeros(len(mid), dtype=np.float64)
            for i in range(n_frames):
                s = i * hop
                m_f = np.fft.rfft(mid[s : s + n_fft] * win)
                s_f = np.fft.rfft(side[s : s + n_fft] * win)
                m_mag = np.abs(m_f)
                s_mag = np.abs(s_f)
                # Wiener-like center-panning mask
                mask = (m_mag * m_mag) / (m_mag * m_mag + 1.5 * (s_mag * s_mag) + 1e-12)
                recon = np.fft.irfft(m_f * mask, n=n_fft) * win
                out[s : s + n_fft] += recon
                norm[s : s + n_fft] += win * win
            valid = norm > 1e-8
            out[valid] /= norm[valid]
            mono = out
        else:
            mono = mid - 0.35 * (mid_rms / side_rms) * side
    else:
        mono = channels_data[:, 0].astype(np.float64)

    bandpassed = _vocal_bandpass(mono, sr)
    return WavAudio(samples=bandpassed, sample_rate=sr, channels=1, sample_format="float32")


def separate_vocals(
    audio_path: Path,
    *,
    enable_demucs: bool = False,
    allow_fallback: bool = True,
    sample_rate: int = 22050,
    stems_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> SeparationResult:
    """Extract vocals using Demucs if installed & enabled, else optional center-bandpass fallback."""
    src = Path(audio_path).resolve()
    out_root = stems_dir or STEMS_DIR
    cache_key = _stem_cache_key(src)
    fallback_reason = "demucs_disabled_used_center_bandpass_fallback"

    if enable_demucs:
        demucs_bin = shutil.which("demucs")
        demucs_mod = get_demucs()
        if demucs_mod is not None or demucs_bin is not None:
            cached_vocal = out_root / f"{src.stem}_{cache_key}_demucs_vocals.wav"
            if cached_vocal.is_file():
                return SeparationResult(
                    wav_path=cached_vocal,
                    audio=load_wav(cached_vocal),
                    method="demucs",
                    reason=None,
                )
            out_root.mkdir(parents=True, exist_ok=True)
            tmp_out = out_root / f"_demucs_{cache_key}"
            cmd = (
                [demucs_bin, "--two-stems=vocals", "-o", str(tmp_out), str(src)]
                if demucs_bin
                else [sys.executable, "-m", "demucs", "--two-stems=vocals", "-o", str(tmp_out), str(src)]
            )
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            vocals_candidates = list(tmp_out.rglob("vocals.wav")) if proc.returncode == 0 else []
            if vocals_candidates:
                shutil.copy2(vocals_candidates[0], cached_vocal)
                shutil.rmtree(tmp_out, ignore_errors=True)
                return SeparationResult(
                    wav_path=cached_vocal,
                    audio=load_wav(cached_vocal),
                    method="demucs",
                    reason=None,
                )
            shutil.rmtree(tmp_out, ignore_errors=True)
            fail_msg = f"demucs_failed:{(proc.stderr or proc.stdout).strip()[:160]}"
            fallback_reason = f"{fail_msg};used_center_bandpass_fallback"
            if not allow_fallback:
                return SeparationResult(
                    wav_path=None,
                    audio=load_audio(src, sample_rate=sample_rate, cache_dir=cache_dir),
                    method="skipped",
                    reason=fail_msg,
                )
        else:
            fallback_reason = "demucs_not_installed_used_center_bandpass_fallback"
            if not allow_fallback:
                return SeparationResult(
                    wav_path=None,
                    audio=load_audio(src, sample_rate=sample_rate, cache_dir=cache_dir),
                    method="skipped",
                    reason="demucs_not_installed",
                )

    if allow_fallback:
        cached_fb = out_root / f"{src.stem}_{cache_key}_center_vocals.wav"
        if cached_fb.is_file():
            return SeparationResult(
                wav_path=cached_fb,
                audio=load_wav(cached_fb),
                method="center_bandpass_fallback",
                reason=fallback_reason,
            )
        audio = center_bandpass_vocals(src, sample_rate=sample_rate, cache_dir=cache_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        write_wav_mono(cached_fb, audio.samples, audio.sample_rate)
        return SeparationResult(
            wav_path=cached_fb,
            audio=audio,
            method="center_bandpass_fallback",
            reason=fallback_reason,
        )

    return SeparationResult(
        wav_path=None,
        audio=load_audio(src, sample_rate=sample_rate, cache_dir=cache_dir),
        method="none",
        reason=None,
    )
