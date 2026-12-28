import os
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent


def _resolve_repo_root() -> Path:
    env_home = os.environ.get("VOCAL_PRACTICE_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    candidate = PACKAGE_ROOT.parents[1]
    if (candidate / "schemas").is_dir():
        return candidate
    cwd = Path.cwd().resolve()
    if (cwd / "schemas").is_dir():
        return cwd
    return candidate


REPO_ROOT = _resolve_repo_root()
SCHEMAS_DIR = REPO_ROOT / "schemas"
TAXONOMY_PATH = REPO_ROOT / "taxonomy" / "weakness_tags.json"
SONG_SCHEMA_PATH = SCHEMAS_DIR / "song.schema.json"
CURVES_SCHEMA_PATH = REPO_ROOT / "docs" / "curves.schema.json"
DATA_DIR = REPO_ROOT / "data"
SONGS_DIR = DATA_DIR / "songs"
LYRICS_DIR = DATA_DIR / "lyrics"
RECORDINGS_DIR = DATA_DIR / "recordings"
ANALYTICS_DIR = DATA_DIR / "analytics"
LOCAL_DIR = DATA_DIR / "local"
LOCAL_SONGS_DIR = LOCAL_DIR / "songs"
LOCAL_RECORDINGS_DIR = LOCAL_DIR / "recordings"
LOCAL_ANALYTICS_DIR = LOCAL_DIR / "analytics"
LOCAL_CACHE_DIR = LOCAL_DIR / "cache"
STEMS_DIR = ANALYTICS_DIR / "stems"
UI_DIR = REPO_ROOT / "ui"
