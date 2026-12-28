from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any

from vocal_practice.analysis.coach import build_pre_practice_brief, cross_validate_take
from vocal_practice.analysis.pipeline import write_analysis
from vocal_practice.analysis.sentences import (
    Alignment,
    load_sentence_profile,
    run_sentence_analysis,
)
from vocal_practice.audio_checks import check_audio
from vocal_practice.audio_io import transcode_to_wav
from vocal_practice.filenames import build_filename
from vocal_practice.paths import (
    LOCAL_ANALYTICS_DIR,
    LOCAL_RECORDINGS_DIR,
    LOCAL_SONGS_DIR,
    REPO_ROOT,
)
from vocal_practice.schema_validate import validate_song_document
from vocal_practice.taxonomy import tag_ids


def _resolve_section(document: dict[str, Any], section_ref: str) -> dict[str, Any]:
    ref_norm = section_ref.strip().lower()
    for sec in document.get("sections", []):
        sec_id = str(sec.get("id", ""))
        sec_short = sec_id.removeprefix("sec_")
        sec_name = str(sec.get("name", ""))
        if ref_norm in (sec_id.lower(), sec_short.lower(), sec_name.lower()):
            return sec
    available = [f"{s.get('id')} ({s.get('name')})" for s in document.get("sections", [])]
    raise ValueError(f"Section {section_ref!r} not found. Available: {', '.join(available)}")


def _next_take_id(section: dict[str, Any]) -> str:
    existing = []
    for take in section.get("takes", []):
        tid = str(take.get("id", ""))
        if tid.startswith("t") and tid[1:].isdigit():
            existing.append(int(tid[1:]))
    nxt = (max(existing) + 1) if existing else 1
    return f"t{nxt:02d}"


def update_section_stats(section: dict[str, Any]) -> None:
    takes = section.get("takes", [])
    rpes = [t["effort_rpe"] for t in takes if isinstance(t.get("effort_rpe"), int)]
    if rpes:
        section["latest_rpe"] = rpes[-1]
    judged = [t["passed"] for t in takes if isinstance(t.get("passed"), bool)]
    if judged:
        recent = judged[-5:]
        rate = sum(1 for p in recent if p) / len(recent)
        section["consistency_rate"] = round(rate, 2)
        latest_rpe = section.get("latest_rpe")
        if len(recent) >= 3 and rate >= 0.8 and (latest_rpe is None or latest_rpe <= 6):
            section["status"] = "green"
        elif any(recent) or len(takes) >= 1:
            section["status"] = "yellow"


_update_section_stats = update_section_stats


def ingest_take(
    *,
    audio_path: Path,
    song_path: Path,
    section_ref: str,
    date_str: str | None = None,
    take_id: str | None = None,
    raw_text: str = "",
    marker_tags: list[str] | None = None,
    marker_sec: float = 0.0,
    marker_lyric: str | None = None,
    marker_fix: str | None = None,
    rpe: int | None = None,
    fatigue: int | None = None,
    warmed_up: bool | None = None,
    passed: bool | None = None,
    has_backing_bleed: bool = False,
    bpm: float | None = None,
    ref_audio_path: Path | None = None,
    live_audio_path: Path | None = None,
    offset_sec: float | None = None,
    transpose_semitones: float | None = None,
    enable_demucs: bool = False,
    vtt_path: Path | None = None,
    profile_path: Path | None = None,
    auto_align: bool = False,
    auto_pause: bool = True,
    out_song_path: Path | None = None,
    recordings_dir: Path | None = None,
    analytics_dir: Path | None = None,
    curve_uri_prefix: str = "local/analytics",
    mark_milestone: str | None = None,
) -> dict[str, Any]:
    """Zero-friction take intake: validate, transcode copy, analyze, cross-validate, and update song JSON."""
    src_audio = Path(audio_path).resolve()
    if not src_audio.is_file():
        raise FileNotFoundError(f"Audio file not found: {src_audio}")

    document = json.loads(Path(song_path).read_text(encoding="utf-8"))
    song_meta = document["song"]
    song_id = song_meta["id"]
    section = _resolve_section(document, section_ref)
    section_slug = str(section["id"]).removeprefix("sec_")

    iso_date = date_str or dt.date.today().isoformat()
    resolved_take_id = take_id or _next_take_id(section)
    orig_ext = src_audio.suffix.lstrip(".").lower() or "wav"
    canonical = build_filename(song_id, section_slug, iso_date, resolved_take_id, "wav")

    rec_dir = recordings_dir or LOCAL_RECORDINGS_DIR
    ana_dir = analytics_dir or LOCAL_ANALYTICS_DIR
    rec_dir.mkdir(parents=True, exist_ok=True)
    ana_dir.mkdir(parents=True, exist_ok=True)

    # Hygiene check on source audio (supports .m4a/.mp3/.wav)
    hygiene = check_audio(src_audio)
    if not hygiene.ok:
        raise ValueError(f"Audio failed hygiene check: {'; '.join(hygiene.errors)}")

    # Preserve original untouched; create canonical WAV working copy for reproducible analysis
    working_wav = (rec_dir / canonical.filename).resolve()
    if orig_ext == "wav":
        if src_audio != working_wav:
            shutil.copy2(src_audio, working_wav)
        original_ref: str | None = str(src_audio)
    else:
        transcode_to_wav(src_audio, dest_path=working_wav, sample_rate=44100, channels=1)
        original_ref = str(src_audio)

    # Validate tags against controlled taxonomy
    allowed_tags = set(tag_ids())
    valid_tags = [t.strip() for t in (marker_tags or []) if t.strip()]
    unknown = [t for t in valid_tags if t not in allowed_tags]
    if unknown:
        raise ValueError(f"Unknown weakness tag(s): {', '.join(unknown)}. Allowed: {', '.join(sorted(allowed_tags))}")

    markers: list[dict[str, Any]] = []
    if valid_tags:
        markers.append(
            {
                "sec": max(0.0, float(marker_sec)),
                "lyric": marker_lyric,
                "tags": valid_tags,
                "note": raw_text or "練習紀錄標記",
                "fix": marker_fix,
            }
        )

    # Run acoustic pipeline
    effective_bpm = bpm if bpm is not None else song_meta.get("bpm")
    analysis_out = write_analysis(
        working_wav,
        song_path=None,
        take_id=resolved_take_id,
        bpm=effective_bpm,
        enable_demucs=enable_demucs,
        sample_data=False,
        analytics_dir=ana_dir,
        ref_audio_path=ref_audio_path,
        offset_sec=offset_sec,
        transpose_semitones=transpose_semitones,
        curve_uri_prefix=curve_uri_prefix,
        include_runtime=True,
    )

    # Optional sentence-level analysis (reusing precomputed pitch/RMS/reference where available)
    sentence_report = None
    sentence_report_path = None
    if profile_path is not None and Path(profile_path).is_file():
        profile = load_sentence_profile(Path(profile_path))
        vtt = Path(vtt_path) if vtt_path else profile.captions
        align_obj: Alignment | None = None
        if offset_sec is not None:
            align_obj = Alignment(his_vs_mv_sec=float(offset_sec))
        elif analysis_out.get("reference_summary"):
            est_sec = analysis_out["reference_summary"]["offset"]["his_vs_ref_sec"]
            align_obj = Alignment(his_vs_mv_sec=float(est_sec))
        if vtt.is_file() and (align_obj is not None or (auto_align and ref_audio_path is not None)):
            sentence_report = run_sentence_analysis(
                vtt_path=vtt,
                alignment=align_obj,
                profile=profile,
                audio_path=working_wav,
                compute_pitch_stats=True,
                take_label=f"{song_meta['title']} {resolved_take_id} ({iso_date})",
                ref_audio_path=ref_audio_path,
                live_audio_path=live_audio_path,
                auto_align=(align_obj is None and auto_align),
                auto_pause=auto_pause,
                enable_demucs=enable_demucs,
                transpose_semitones=transpose_semitones,
                precomputed_runtime=analysis_out.get("_runtime"),
            )
            sent_name = canonical.curves_filename().replace("_curves.json", "_sentences.json")
            sentence_report_path = ana_dir / sent_name
            sentence_report_path.write_text(
                json.dumps({k: v for k, v in sentence_report.items() if k != "markdown"}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    new_take: dict[str, Any] = {
        "id": resolved_take_id,
        "date": canonical.iso_date,
        "audio_file": canonical.filename,
        "original_audio_file": original_ref,
        "audio_present": True,
        "warmed_up": warmed_up,
        "vocal_fatigue": fatigue,
        "effort_rpe": rpe,
        "passed": passed,
        "has_backing_bleed": bool(has_backing_bleed),
        "raw_text": raw_text or f"Ingested {src_audio.name}",
        "markers": markers,
        "acoustic_metrics": analysis_out["metrics"],
    }

    previous_takes = list(section.get("takes", []))
    coach_result = cross_validate_take(
        new_take,
        previous_takes=previous_takes,
        sentence_report=sentence_report,
        voice_quality=analysis_out.get("voice_quality"),
    )
    coach_name = canonical.curves_filename().replace("_curves.json", "_coach.json")
    coach_path = ana_dir / coach_name
    coach_payload = {
        "take_id": resolved_take_id,
        "date": canonical.iso_date,
        "section_id": section["id"],
        "voice_quality": analysis_out.get("voice_quality"),
        "reference_summary": analysis_out.get("reference_summary"),
        "coach": coach_result,
    }
    coach_path.write_text(json.dumps(coach_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Append or replace matching take id without ever dropping previous takes
    replaced = False
    for i, existing in enumerate(section["takes"]):
        if existing.get("id") == resolved_take_id and existing.get("date") == canonical.iso_date:
            section["takes"][i] = new_take
            replaced = True
            break
    if not replaced:
        section["takes"].append(new_take)

    if mark_milestone in ("baseline", "breakthrough", "current_best"):
        section.setdefault("milestone_takes", {})[mark_milestone] = canonical.filename

    update_section_stats(section)

    # Update materials slot honestly
    if "materials" in document:
        document["materials"]["takes"]["present"] = True
        document["materials"]["takes"]["uri"] = str(rec_dir.relative_to(REPO_ROOT)) if rec_dir.is_relative_to(REPO_ROOT) else str(rec_dir)
        if ref_audio_path is not None:
            ref_resolved = Path(ref_audio_path).resolve()
            document["materials"]["mv"]["present"] = True
            document["materials"]["mv"]["uri"] = (
                str(ref_resolved.relative_to(REPO_ROOT)) if ref_resolved.is_relative_to(REPO_ROOT) else str(ref_resolved)
            )

    # Update pre-practice brief
    document["sample_data"] = False
    existing_focus = (song_meta.get("pre_practice_brief") or {}).get("focus") or []
    song_meta["pre_practice_brief"] = build_pre_practice_brief(
        existing_focus=existing_focus,
        take=new_take,
        coach_result=coach_result,
        sentence_report=sentence_report,
    )

    errors = validate_song_document(document)
    if errors:
        raise ValueError("Ingested song JSON failed schema validation:\n" + "\n".join(errors))

    dest_song = out_song_path or (LOCAL_SONGS_DIR / Path(song_path).name)
    dest_song.parent.mkdir(parents=True, exist_ok=True)
    dest_song.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "song_path": str(dest_song),
        "section_id": section["id"],
        "take": new_take,
        "hygiene": hygiene.as_dict(),
        "curves_path": analysis_out["curves_path"],
        "ref_curves_path": analysis_out.get("ref_curves_path"),
        "sentence_report_path": str(sentence_report_path) if sentence_report_path else None,
        "coach_path": str(coach_path),
        "coach": coach_result,
        "voice_quality": analysis_out.get("voice_quality"),
        "reference_summary": analysis_out.get("reference_summary"),
        "pre_practice_brief": song_meta["pre_practice_brief"],
    }
