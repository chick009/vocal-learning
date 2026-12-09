from __future__ import annotations

from importlib import import_module
from typing import Any

try:
    import crepe as crepe_mod
except Exception:
    crepe_mod = None

try:
    import parselmouth as parselmouth_mod
except Exception:
    parselmouth_mod = None

try:
    import demucs as demucs_mod
except Exception:
    demucs_mod = None


def probe(module_name: str) -> bool:
    try:
        import_module(module_name)
    except Exception:
        return False
    return True


def describe_optional_stack() -> dict[str, Any]:
    return {
        "librosa": probe("librosa"),
        "crepe": probe("crepe"),
        "demucs": probe("demucs"),
        "parselmouth": probe("parselmouth"),
        "pyloudnorm": probe("pyloudnorm"),
        "soundfile": probe("soundfile"),
        "default_pitch_tracker": "yin_numpy",
        "notes": (
            "CREPE/RMVPE and Demucs are optional. This skeleton uses a YIN "
            "fallback in NumPy/SciPy. If a backend is missing, related metrics stay null."
        ),
    }
