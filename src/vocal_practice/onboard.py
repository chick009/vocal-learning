from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from vocal_practice.analysis.captions import CaptionCue, parse_webvtt
from vocal_practice.analysis.pipeline import empty_metrics
from vocal_practice.audio_io import SUPPORTED_EXTENSIONS
from vocal_practice.filenames import slugify
from vocal_practice.paths import LOCAL_DIR, LOCAL_SONGS_DIR, LYRICS_DIR
from vocal_practice.schema_validate import validate_song_document


def _fallback_song_id(title: str) -> str:
    digest = hashlib.sha1(title.strip().encode("utf-8")).hexdigest()[:8]
    return f"song-{digest}"


def infer_sections_from_cues(cues: list[CaptionCue]) -> dict[str, float]:
    """Infer coarse song sections (主歌1 / 副歌1 / 主歌2 / 副歌2...) from repeated lyric lines & timing gaps."""
    if not cues:
        return {"主歌1": 0.0}
    counts = Counter(c.lyric.strip() for c in cues if len(c.lyric.strip()) >= 4)
    repeated = {text for text, cnt in counts.items() if cnt >= 2}

    starts: dict[str, float] = {"主歌1": round(cues[0].mv_start, 2)}
    chorus_idx = 0
    verse_idx = 1
    in_chorus = False
    last_transition_i = 0

    for i, cue in enumerate(cues):
        if i == 0:
            continue
        is_rep = cue.lyric.strip() in repeated
        gap = cue.mv_start - cues[i - 1].mv_end
        if is_rep and not in_chorus and (i - last_transition_i) >= 3:
            chorus_idx += 1
            starts[f"副歌{chorus_idx}"] = round(cue.mv_start, 2)
            in_chorus = True
            last_transition_i = i
        elif (not is_rep) and in_chorus and (gap >= 2.0 or (i - last_transition_i) >= 4):
            # Look ahead to ensure we're truly leaving the chorus
            next_block = cues[i : min(len(cues), i + 3)]
            if not any(c.lyric.strip() in repeated for c in next_block):
                verse_idx += 1
                starts[f"主歌{verse_idx}"] = round(cue.mv_start, 2)
                in_chorus = False
                last_transition_i = i
        elif is_rep and in_chorus and (i - last_transition_i) >= 8:
            # Repeated chorus back-to-back (e.g. 副歌2 -> 副歌3)
            if cue.lyric.strip() == cues[last_transition_i].lyric.strip():
                chorus_idx += 1
                starts[f"副歌{chorus_idx}"] = round(cue.mv_start, 2)
                last_transition_i = i
    return starts


def _discover_folder_assets(folder: Path) -> dict[str, Any]:
    assets: dict[str, Any] = {
        "mv": None,
        "live": None,
        "backing": None,
        "takes": [],
        "vtt": None,
    }
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.name.startswith("."):
            continue
        lower = path.name.lower()
        ext = path.suffix.lower()
        if ext == ".vtt":
            assets["vtt"] = path
            continue
        if ext not in SUPPORTED_EXTENSIONS:
            continue
        if "live" in lower:
            assets["live"] = path
        elif "mv" in lower or "official" in lower or "studio" in lower:
            assets["mv"] = path
        elif any(k in lower for k in ("karaoke", "backing", "inst", "伴奏", "ktv")):
            assets["backing"] = path
        else:
            assets["takes"].append(path)
    return assets


def fetch_youtube_vtt(youtube_url: str, out_dir: Path, song_id: str) -> Path | None:
    """Attempt to fetch zh-Hant/zh/en VTT subtitles via yt-dlp when installed."""
    yt_dlp = shutil.which("yt-dlp")
    if not yt_dlp:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    tmpl = str(out_dir / f"{song_id}.%(ext)s")
    cmd = [
        yt_dlp,
        "--skip-download",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs",
        "zh-Hant,zh-TW,zh-HK,zh,en",
        "--sub-format",
        "vtt",
        "-o",
        tmpl,
        youtube_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return None
    vtts = sorted(out_dir.glob(f"{song_id}*.vtt"))
    return vtts[0] if vtts else None


def onboard_song(
    *,
    title: str,
    artist: str = "",
    song_id: str | None = None,
    bpm: float | None = None,
    target_key: str | None = None,
    folder: Path | None = None,
    youtube_url: str | None = None,
    vtt_path: Path | None = None,
    lesson_notes: list[str] | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Create a validated UI-Ready song.json + sentence-profile.json from a local folder or YouTube URL."""
    raw_id = song_id or title
    sid = slugify(raw_id) if re.search(r"[a-zA-Z0-9]", raw_id) else _fallback_song_id(title)
    target_songs_dir = out_dir or LOCAL_SONGS_DIR
    target_lyrics_dir = LOCAL_DIR / "lyrics"
    target_songs_dir.mkdir(parents=True, exist_ok=True)
    target_lyrics_dir.mkdir(parents=True, exist_ok=True)

    discovered = _discover_folder_assets(folder.resolve()) if folder else {"mv": None, "live": None, "backing": None, "takes": [], "vtt": None}
    resolved_vtt = Path(vtt_path).resolve() if vtt_path else discovered["vtt"]

    if resolved_vtt is None and youtube_url:
        resolved_vtt = fetch_youtube_vtt(youtube_url, target_lyrics_dir, sid)

    # Check repo LYRICS_DIR for an existing matching VTT
    if resolved_vtt is None:
        candidate = LYRICS_DIR / f"{sid}.zh-Hant.vtt"
        if candidate.is_file():
            resolved_vtt = candidate

    cues: list[CaptionCue] = []
    if resolved_vtt is not None and resolved_vtt.is_file():
        cues = parse_webvtt(resolved_vtt)

    starts_mv = infer_sections_from_cues(cues) if cues else {"主歌1": 0.0, "副歌1": 45.0}
    ordered_starts = sorted(starts_mv.items(), key=lambda kv: kv[1])
    last_end = round(cues[-1].mv_end, 2) if cues else None

    sections: list[dict[str, Any]] = []
    verse_cnt = 0
    chorus_cnt = 0
    part_cnt = 0
    for idx, (sec_name, start_t) in enumerate(ordered_starts):
        end_t = ordered_starts[idx + 1][1] if idx + 1 < len(ordered_starts) else last_end
        if "主歌" in sec_name:
            verse_cnt += 1
            sec_slug = f"verse{verse_cnt}"
        elif "副歌" in sec_name:
            chorus_cnt += 1
            sec_slug = f"chorus{chorus_cnt}"
        else:
            part_cnt += 1
            sec_slug = f"part{part_cnt}"
        sec_id = f"sec_{sec_slug}"
        sections.append(
            {
                "id": sec_id,
                "name": sec_name,
                "status": "red",
                "sync_timestamps_sec": {
                    "mv": [start_t, end_t],
                    "live": [None, None],
                    "backing": [None, None],
                },
                "mv_vs_live_notes": None,
                "consistency_rate": None,
                "latest_rpe": None,
                "takes": [],
            }
        )

    notes_clean = [n.strip() for n in (lesson_notes or []) if n.strip()]
    focus_default = notes_clean[:5] if notes_clean else [
        "先聽熟原唱 MV 與 Live 嘅換氣位同動態對比",
        "錄一條乾人聲 Baseline Take（戴耳機聽伴奏）建立起點數據",
    ]

    song_doc: dict[str, Any] = {
        "schema_version": "1.0.0",
        "sample_data": False,
        "taxonomy_version": "1.0.0",
        "song": {
            "id": sid,
            "title": title,
            "artist": artist or "Unknown",
            "target_key": target_key,
            "bpm": bpm,
            "time_signature": "4/4",
            "overall_mastery": None,
            "raw_notes": "\n".join(notes_clean) if notes_clean else None,
            "pre_practice_brief": {
                "focus": focus_default,
                "last_recap": f"已完成《{title}》建檔（{len(sections)} 個段落）。尚未分析個人錄音。",
            },
        },
        "materials": {
            "mv": {"present": discovered["mv"] is not None, "uri": str(discovered["mv"]) if discovered["mv"] else None, "notes": "自動偵測素材"},
            "live": {"present": discovered["live"] is not None, "uri": str(discovered["live"]) if discovered["live"] else None, "notes": "自動偵測素材"},
            "backing": {"present": discovered["backing"] is not None, "uri": str(discovered["backing"]) if discovered["backing"] else None, "notes": "自動偵測素材"},
            "takes": {"present": bool(discovered["takes"]), "uri": str(discovered["takes"][0]) if discovered["takes"] else None, "notes": f"找到 {len(discovered['takes'])} 條本地錄音"},
            "reflections": {"present": bool(notes_clean), "uri": None, "notes": "開歌初始筆記"},
        },
        "sections": sections,
    }

    errors = validate_song_document(song_doc)
    if errors:
        raise ValueError("Onboarded song JSON failed schema:\n" + "\n".join(errors))

    song_json_path = target_songs_dir / f"{sid}.json"
    song_json_path.write_text(json.dumps(song_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Build sentence-profile.json if VTT exists
    profile_path = None
    if resolved_vtt is not None and resolved_vtt.is_file():
        three_notes = list(notes_clean[:3])
        while len(three_notes) < 3:
            three_notes.append(
                [
                    "句頭輕起、氣先到",
                    "保持樂句線條感同氣息支撐",
                    "尾音慢慢放，避免急收",
                ][len(three_notes)]
            )
        profile_doc = {
            "song_id": sid,
            "title": f"{artist}《{title}》" if artist else f"《{title}》",
            "captions": str(resolved_vtt),
            "lyric_timing_source": youtube_url or str(resolved_vtt),
            "skip_lyric_prefixes": [f"{title} -"],
            "section_scheme": {
                "id": "lyric_structure_inferred",
                "inferred": True,
                "note": "段落標籤按歌詞重複結構自動推斷（inferred）。",
                "starts_mv": starts_mv,
            },
            "lesson_notes": three_notes,
            "dance_pin_substring": "",
            "pitch_policy": {
                "include_in_markdown": False,
                "allow_verdict": False,
                "reason": "未對齊原唱移調前，逐句報告省略音高結論。",
            },
            "takes": {},
        }
        profile_path = target_lyrics_dir / f"{sid}.sentence-profile.json"
        profile_path.write_text(json.dumps(profile_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "song_id": sid,
        "song_path": str(song_json_path),
        "profile_path": str(profile_path) if profile_path else None,
        "vtt_path": str(resolved_vtt) if resolved_vtt else None,
        "cues_count": len(cues),
        "sections": [s["name"] for s in sections],
        "discovered_audio": {
            "mv": str(discovered["mv"]) if discovered["mv"] else None,
            "live": str(discovered["live"]) if discovered["live"] else None,
            "backing": str(discovered["backing"]) if discovered["backing"] else None,
            "takes": [str(p) for p in discovered["takes"]],
        },
        "empty_metrics_template": empty_metrics("no_audio_attached"),
    }
