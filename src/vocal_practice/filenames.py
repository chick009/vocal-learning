from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

SONG_OR_SECTION = r"[a-z0-9]+(?:-[a-z0-9]+)*"
TAKE_ID = r"t\d{2,}"
EXTENSIONS = frozenset({"wav", "flac", "aiff", "aif", "m4a", "mp3", "ogg", "caf", "aac", "mp4"})
FILENAME_RE = re.compile(
    rf"^(?P<song_id>{SONG_OR_SECTION})_(?P<section>{SONG_OR_SECTION})_"
    rf"(?P<date>\d{{8}})_(?P<take_id>{TAKE_ID})\.(?P<ext>[a-z0-9]+)$"
)
SLUG_UNSAFE_RE = re.compile(r"[^a-z0-9]+")


class FilenameError(ValueError):
    """Raised when a recording name does not match the Phase 1 convention."""


@dataclass(frozen=True)
class RecordingName:
    song_id: str
    section: str
    date: date
    take_id: str
    ext: str

    @property
    def filename(self) -> str:
        return (
            f"{self.song_id}_{self.section}_"
            f"{self.date.strftime('%Y%m%d')}_{self.take_id}.{self.ext}"
        )

    @property
    def iso_date(self) -> str:
        return self.date.isoformat()

    @property
    def section_id(self) -> str:
        return f"sec_{self.section}"

    def curves_filename(self) -> str:
        stem = self.filename.rsplit(".", 1)[0]
        return f"{stem}_curves.json"


def slugify(value: str) -> str:
    lowered = value.strip().lower().replace("_", "-")
    slug = SLUG_UNSAFE_RE.sub("-", lowered).strip("-")
    if not slug or not re.fullmatch(SONG_OR_SECTION, slug):
        raise FilenameError(f"Cannot slugify into song_id/section token: {value!r}")
    return slug


def normalize_take_id(value: str) -> str:
    text = value.strip().lower()
    if text.startswith("t"):
        text = text[1:]
    if not text.isdigit():
        raise FilenameError(f"take_id must be numeric or tNN, got {value!r}")
    return f"t{int(text):02d}"


def parse_date_token(value: str) -> date:
    compact = value.strip().replace("-", "")
    try:
        return datetime.strptime(compact, "%Y%m%d").date()
    except ValueError as exc:
        raise FilenameError(f"Invalid date token {value!r}") from exc


def parse_filename(name: str) -> RecordingName:
    base = Path(name).name
    match = FILENAME_RE.fullmatch(base)
    if not match:
        raise FilenameError(
            f"{base!r} does not match "
            "{song_id}_{section}_{YYYYMMDD}_{take_id}.{ext}. "
            "Use hyphens inside song_id and section; no extra underscores."
        )
    ext = match.group("ext")
    if ext not in EXTENSIONS:
        raise FilenameError(f"Unsupported extension .{ext}. Allowed: {sorted(EXTENSIONS)}")
    return RecordingName(
        song_id=match.group("song_id"),
        section=match.group("section"),
        date=parse_date_token(match.group("date")),
        take_id=match.group("take_id"),
        ext=ext,
    )


def validate_filename(name: str) -> RecordingName:
    parsed = parse_filename(name)
    rebuilt = parsed.filename
    if Path(name).name != rebuilt:
        raise FilenameError(f"Filename {name!r} is not canonical; expected {rebuilt}")
    return parsed


def build_filename(
    song_id: str,
    section: str,
    take_date: str,
    take_id: str,
    ext: str,
) -> RecordingName:
    ext_norm = ext.lower().lstrip(".")
    if ext_norm not in EXTENSIONS:
        raise FilenameError(f"Unsupported extension .{ext_norm}")
    parsed = RecordingName(
        song_id=slugify(song_id),
        section=slugify(section.removeprefix("sec_")),
        date=parse_date_token(take_date),
        take_id=normalize_take_id(take_id),
        ext=ext_norm,
    )
    return parsed
