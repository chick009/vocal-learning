from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from importlib.util import find_spec
from typing import Any


@lru_cache(maxsize=8)
def _lazy_import(module_name: str) -> Any | None:
    try:
        return import_module(module_name)
    except Exception:
        return None


def get_crepe() -> Any | None:
    return _lazy_import("crepe")


def get_parselmouth() -> Any | None:
    return _lazy_import("parselmouth")


def get_demucs() -> Any | None:
    return _lazy_import("demucs")


def __getattr__(name: str) -> Any:
    if name == "crepe_mod":
        return get_crepe()
    if name == "parselmouth_mod":
        return get_parselmouth()
    if name == "demucs_mod":
        return get_demucs()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def probe(module_name: str) -> bool:
    try:
        return find_spec(module_name) is not None
    except Exception:
        return False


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
            "CREPE/RMVPE and Demucs are optional. Default tracking uses NumPy/SciPy YIN; "
            "if a heavy backend is missing, related metrics stay null with unavailable_reasons."
        ),
    }
