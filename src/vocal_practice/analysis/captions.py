from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path

VTT_TS = re.compile(
    r"(?:(\d{2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{2}):)?(\d{2}):(\d{2})\.(\d{3})"
)
VTT_INLINE_TAG_RE = re.compile(r"</?[^>]+>")
ASCII_WORD_RE = re.compile(r"[A-Za-z0-9]")


@dataclass(frozen=True)
class CaptionCue:
    mv_start: float
    mv_end: float
    lyric: str


def _timestamp_to_sec(hours: str | None, minutes: str, seconds: str, millis: str) -> float:
    h = int(hours or "0")
    return h * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000.0


def _join_lyric_lines(lines: list[str]) -> str:
    cleaned_parts: list[str] = []
    for raw in lines:
        stripped = html.unescape(VTT_INLINE_TAG_RE.sub("", raw)).strip()
        if stripped:
            cleaned_parts.append(stripped)
    if not cleaned_parts:
        return ""
    out = cleaned_parts[0]
    for nxt in cleaned_parts[1:]:
        if ASCII_WORD_RE.match(out[-1]) and ASCII_WORD_RE.match(nxt[0]):
            out = f"{out} {nxt}"
        else:
            out = f"{out}{nxt}"
    return out.strip()


def parse_webvtt(path: Path, skip_lyric_prefixes: tuple[str, ...] = ()) -> list[CaptionCue]:
    """Parse a WebVTT caption file into timed lyric cues.

    Handles UTF-8 BOM, CRLF line endings, inline VTT tags (``<c>``, timestamps),
    HTML entities, and skips header/NOTE blocks as well as ``skip_lyric_prefixes``.
    """
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    cues: list[CaptionCue] = []
    for block in re.split(r"\n\n+", text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        if lines[0].startswith(("WEBVTT", "Kind:", "Language:", "NOTE", "STYLE", "REGION")):
            continue
        timing = None
        lyric_lines: list[str] = []
        for line in lines:
            if "-->" in line:
                timing = line
                lyric_lines = []
                continue
            if timing is not None:
                lyric_lines.append(line)
        if timing is None or not lyric_lines:
            continue
        match = VTT_TS.search(timing)
        if not match:
            continue
        start = _timestamp_to_sec(match.group(1), match.group(2), match.group(3), match.group(4))
        end = _timestamp_to_sec(match.group(5), match.group(6), match.group(7), match.group(8))
        lyric = _join_lyric_lines(lyric_lines)
        if not lyric:
            continue
        if any(lyric.startswith(prefix) for prefix in skip_lyric_prefixes):
            continue
        cues.append(CaptionCue(mv_start=start, mv_end=end, lyric=lyric))
    return cues
