"""Personal vocal-practice tracker: contract, CLI, and analysis skeleton."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("vocal-practice")
except PackageNotFoundError:
    __version__ = "0.1.0"

__all__ = ["__version__"]
