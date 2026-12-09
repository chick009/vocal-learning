from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

VTT_TS = re.compile(
    r"(?:(\d{2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{2}):)?(\d{2}):(\d{2})\.(\d{3})"
)


@dataclass(frozen=True)
class CaptionCue:
    mv_start: float
    mv_end: float
    lyric: str


def _timestamp_to_sec(hours: str | None, minutes: str, seconds: str, millis: str) -> float:
    h = int(hours or "0")
    return h * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000.0


def parse_webvtt(path: Path, skip_lyric_prefixes: tuple[str, ...] = ()) -> list[CaptionCue]:
    """Parse a WebVTT caption file into timed lyric cues.

    Title cards and header blocks are skipped. ``skip_lyric_prefixes`` drops
    cues such as the song-title card ``在夜裏跳舞 - 單依純``.
    """
    text = path.read_text(encoding="utf-8")
    cues: list[CaptionCue] = []
    for block in re.split(r"\n\n+", text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        if lines[0].startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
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
        lyric = "".join(lyric_lines).strip()
        if not lyric:
            continue
        if any(lyric.startswith(prefix) for prefix in skip_lyric_prefixes):
            continue
        cues.append(CaptionCue(mv_start=start, mv_end=end, lyric=lyric))
    return cues
