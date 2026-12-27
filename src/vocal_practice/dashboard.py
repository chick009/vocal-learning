from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from vocal_practice.paths import DATA_DIR, LOCAL_SONGS_DIR, SONGS_DIR
from vocal_practice.taxonomy import load_taxonomy

NOTE_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")


def _hz_to_note_bucket(hz: float) -> str | None:
    if hz <= 0 or not math.isfinite(hz):
        return None
    midi = int(round(69.0 + 12.0 * math.log2(hz / 440.0)))
    if midi < 36 or midi > 96:
        return None
    octave = (midi // 12) - 1
    return f"{NOTE_NAMES[midi % 12]}{octave}"


def discover_song_files() -> list[tuple[Path, str]]:
    """Return list of (path, source) where source is 'local' or 'repo'. Local overrides repo by filename."""
    found: dict[str, tuple[Path, str]] = {}
    if SONGS_DIR.is_dir():
        for p in sorted(SONGS_DIR.glob("*.json")):
            found[p.name] = (p, "repo")
    if LOCAL_SONGS_DIR.is_dir():
        for p in sorted(LOCAL_SONGS_DIR.glob("*.json")):
            found[p.name] = (p, "local")
    return list(found.values())


def build_cross_song_dashboard(*, include_sample_data: bool = True) -> dict[str, Any]:
    """Build Proposal §5 Cross-Song Vocal Bottleneck Profile + RPE/Accuracy Trend + Trigger Pitch Zones."""
    taxonomy = {item["id"]: item for item in load_taxonomy().get("tags", [])}
    tag_counts: Counter[str] = Counter()
    tag_songs: dict[str, set[str]] = defaultdict(set)
    trend_points: list[dict[str, Any]] = []
    trigger_zone_counts: Counter[str] = Counter()
    song_summaries: list[dict[str, Any]] = []

    for path, source in discover_song_files():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        is_sample = bool(doc.get("sample_data"))
        if is_sample and not include_sample_data:
            continue
        song = doc.get("song") or {}
        song_title = song.get("title") or path.stem
        song_id = song.get("id") or path.stem

        sec_status = Counter()
        total_takes = 0
        for sec in doc.get("sections", []):
            sec_status[sec.get("status", "red")] += 1
            for take in sec.get("takes", []):
                total_takes += 1
                for marker in take.get("markers", []):
                    for tag in marker.get("tags", []):
                        tag_counts[tag] += 1
                        tag_songs[tag].add(song_title)

                metrics = take.get("acoustic_metrics") or {}
                trend_points.append(
                    {
                        "date": take.get("date"),
                        "song_id": song_id,
                        "song_title": song_title,
                        "section": sec.get("name"),
                        "take_id": take.get("id"),
                        "effort_rpe": take.get("effort_rpe"),
                        "passed": take.get("passed"),
                        "pitch_in_tune_pct": metrics.get("pitch_in_tune_pct"),
                        "mean_abs_cents_error": metrics.get("mean_abs_cents_error"),
                        "dynamic_range_db": metrics.get("dynamic_range_db"),
                        "sample_data": is_sample,
                    }
                )

                # Extract pitch trigger zones (>30 cents deviation) from curves if available
                curve_uri = metrics.get("curve_data_uri")
                if curve_uri:
                    curve_path = DATA_DIR / curve_uri
                    if curve_path.is_file():
                        try:
                            curves = json.loads(curve_path.read_text(encoding="utf-8"))
                            f0s = curves.get("f0_hz") or []
                            cents = curves.get("cents_error") or []
                            for f0_v, c_v in zip(f0s, cents):
                                if f0_v is not None and c_v is not None and abs(float(c_v)) >= 30.0:
                                    note = _hz_to_note_bucket(float(f0_v))
                                    if note:
                                        trigger_zone_counts[note] += 1
                        except Exception:
                            pass

        song_summaries.append(
            {
                "id": song_id,
                "title": song_title,
                "artist": song.get("artist"),
                "source": source,
                "sample_data": is_sample,
                "overall_mastery": song.get("overall_mastery"),
                "sections_total": len(doc.get("sections", [])),
                "status_counts": dict(sec_status),
                "takes_total": total_takes,
            }
        )

    bottleneck_ranking = [
        {
            "tag": tag,
            "zh": (taxonomy.get(tag) or {}).get("zh", tag),
            "count": count,
            "songs": sorted(tag_songs[tag]),
        }
        for tag, count in tag_counts.most_common()
    ]

    trigger_zones = [
        {"note": note, "off_pitch_frames": cnt}
        for note, cnt in trigger_zone_counts.most_common(12)
    ]

    trend_points.sort(key=lambda item: (str(item.get("date") or ""), str(item.get("take_id") or "")))
    return {
        "songs": song_summaries,
        "bottleneck_ranking": bottleneck_ranking,
        "trend": trend_points,
        "trigger_zones": trigger_zones,
    }
