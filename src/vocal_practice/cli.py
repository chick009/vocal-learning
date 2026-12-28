from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from vocal_practice.analysis.captions import parse_webvtt
from vocal_practice.analysis.compare import compare_sentence_reports, compare_song_takes, load_json
from vocal_practice.analysis.optional_backends import describe_optional_stack
from vocal_practice.analysis.pipeline import empty_metrics, write_analysis
from vocal_practice.analysis.sentences import (
    Alignment,
    default_zai_ye_li_profile,
    load_sentence_profile,
    run_sentence_analysis,
    sentence_windows,
)
from vocal_practice.audio_checks import check_audio
from vocal_practice.dashboard import build_cross_song_dashboard
from vocal_practice.filenames import FilenameError, build_filename, validate_filename
from vocal_practice.fixtures import write_fixture_wav
from vocal_practice.ingest import ingest_take
from vocal_practice.onboard import onboard_song
from vocal_practice.paths import LOCAL_SONGS_DIR, SONGS_DIR
from vocal_practice.schema_validate import (
    assert_schema_matches_taxonomy,
    validate_song_file,
)
from vocal_practice.server import serve_studio


def _print_json(payload: Any) -> None:
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def cmd_filename_validate(args: argparse.Namespace) -> int:
    try:
        parsed = validate_filename(args.name)
    except FilenameError as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    _print_json(
        {
            "ok": True,
            "filename": parsed.filename,
            "song_id": parsed.song_id,
            "section": parsed.section,
            "section_id": parsed.section_id,
            "date": parsed.iso_date,
            "take_id": parsed.take_id,
            "ext": parsed.ext,
            "curves_filename": parsed.curves_filename(),
        }
    )
    return 0


def cmd_filename_normalize(args: argparse.Namespace) -> int:
    try:
        parsed = build_filename(args.song_id, args.section, args.date, args.take_id, args.ext)
    except FilenameError as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    print(parsed.filename)
    return 0


def cmd_song_validate(args: argparse.Namespace) -> int:
    assert_schema_matches_taxonomy()
    paths = [Path(args.path)] if args.path else sorted(SONGS_DIR.glob("*.json"))
    failed = 0
    reports = []
    for path in paths:
        document, errors = validate_song_file(path)
        ok = not errors
        if not ok:
            failed += 1
        reports.append(
            {
                "path": str(path),
                "ok": ok,
                "sample_data": bool(document.get("sample_data")),
                "title": (document.get("song") or {}).get("title"),
                "errors": errors,
            }
        )
    _print_json({"ok": failed == 0, "files": reports})
    return 1 if failed else 0


def cmd_audio_check(args: argparse.Namespace) -> int:
    report = check_audio(Path(args.path))
    _print_json(report.as_dict())
    return 0 if report.ok else 1


def cmd_analyze(args: argparse.Namespace) -> int:
    wav = Path(args.audio)
    song = Path(args.song) if args.song else None
    ref_audio = Path(args.ref_audio) if getattr(args, "ref_audio", None) else None
    try:
        result = write_analysis(
            wav,
            song_path=song,
            take_id=args.take_id,
            bpm=args.bpm,
            enable_demucs=args.demucs,
            sample_data=args.sample_data,
            ref_audio_path=ref_audio,
            offset_sec=getattr(args, "offset", None),
            transpose_semitones=getattr(args, "transpose", None),
        )
    except Exception as exc:
        print(f"analyze failed: {exc}", file=sys.stderr)
        return 1
    _print_json(result)
    return 0


def cmd_fixtures_build(args: argparse.Namespace) -> int:
    wav = write_fixture_wav()
    song = SONGS_DIR / "fixture-a4-drift.json"
    result = write_analysis(
        wav,
        song_path=song if song.is_file() else None,
        take_id="t01",
        bpm=60.0,
        sample_data=True,
    )
    result["fixture_wav"] = str(wav)
    _print_json(result)
    return 0


def cmd_stack(_args: argparse.Namespace) -> int:
    _print_json(describe_optional_stack())
    return 0


def cmd_empty_metrics(_args: argparse.Namespace) -> int:
    _print_json(empty_metrics("no_analysis_pipeline_output"))
    return 0


def _load_profile(args: argparse.Namespace):
    if args.profile:
        return load_sentence_profile(Path(args.profile))
    return default_zai_ye_li_profile()


def _parse_pause_arg(pause_arg: str | None) -> tuple[float, float] | None:
    if not pause_arg:
        return None
    parts = [float(x) for x in pause_arg.split(",")]
    if len(parts) != 2:
        raise ValueError("--pause-his must be start,end on the singer timeline")
    return (parts[0], parts[1])


def _alignment_from_args(args: argparse.Namespace, profile) -> Alignment:
    take_id = getattr(args, "take", None)
    offset = getattr(args, "offset", None)
    pause_arg = getattr(args, "pause_his", None)
    if take_id:
        alignment = profile.alignment_for_take(take_id)
        if offset is not None or pause_arg:
            pause = _parse_pause_arg(pause_arg) if pause_arg else alignment.pause_his_sec
            alignment = Alignment(
                his_vs_mv_sec=float(offset) if offset is not None else alignment.his_vs_mv_sec,
                pause_his_sec=pause,
                pause_note=alignment.pause_note,
            )
        return alignment
    if offset is None:
        raise ValueError(
            "Alignment offset is required (--offset seconds). "
            "Take 1202 measured +5.596s (recording later than MV); pass --take 1202 "
            "with the song profile, or pass --offset explicitly. "
            "Do not bury a take lag in code."
        )
    return Alignment(his_vs_mv_sec=float(offset), pause_his_sec=_parse_pause_arg(pause_arg))


def cmd_sentences_windows(args: argparse.Namespace) -> int:
    try:
        profile = _load_profile(args)
        alignment = _alignment_from_args(args, profile)
    except ValueError as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    vtt = Path(args.vtt) if args.vtt else profile.captions
    cues = parse_webvtt(vtt, skip_lyric_prefixes=profile.skip_lyric_prefixes)
    rows = sentence_windows(cues, alignment, profile.section_scheme)
    _print_json(
        {
            "n": len(rows),
            "alignment": {
                "his_vs_mv_sec": alignment.his_vs_mv_sec,
                "pause_his_sec": list(alignment.pause_his_sec) if alignment.pause_his_sec else None,
            },
            "section_starts_mv": profile.section_scheme.starts_mv,
            "section_note": profile.section_scheme.note,
            "rows": rows,
        }
    )
    return 0


def cmd_sentences_analyze(args: argparse.Namespace) -> int:
    try:
        profile = _load_profile(args)
        auto_align = bool(getattr(args, "auto_align", False))
        ref_audio = Path(args.ref_audio) if getattr(args, "ref_audio", None) else None
        if auto_align and ref_audio is not None and not getattr(args, "take", None) and getattr(args, "offset", None) is None:
            alignment = None
        else:
            alignment = _alignment_from_args(args, profile)
    except ValueError as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    vtt = Path(args.vtt) if args.vtt else profile.captions
    audio = Path(args.audio) if args.audio else None
    if audio is None and not args.allow_missing_audio:
        print(
            "no audio: pass --audio PATH or --allow-missing-audio to emit time windows only. "
            "Do not commit personal recordings to the repo.",
            file=sys.stderr,
        )
        return 1
    take_label = None
    if args.take:
        take_label = (profile.takes.get(args.take) or {}).get("label", args.take)
    elif audio is not None:
        take_label = audio.stem
    try:
        report = run_sentence_analysis(
            vtt_path=vtt,
            alignment=alignment,
            profile=profile,
            audio_path=audio,
            compute_pitch_stats=args.include_pitch_stats,
            take_label=take_label,
            ref_audio_path=ref_audio,
            live_audio_path=Path(args.live_audio) if getattr(args, "live_audio", None) else None,
            auto_align=auto_align,
            auto_pause=bool(getattr(args, "auto_pause", False)),
            enable_demucs=bool(getattr(args, "demucs", False)),
            transpose_semitones=getattr(args, "transpose", None),
        )
    except Exception as exc:
        print(f"sentences analyze failed: {exc}", file=sys.stderr)
        return 1
    if args.out_json:
        payload = {k: v for k, v in report.items() if k != "markdown"}
        Path(args.out_json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    if args.out_md:
        Path(args.out_md).write_text(report["markdown"], encoding="utf-8")
    if args.format == "md":
        sys.stdout.write(report["markdown"])
        if not report["markdown"].endswith("\n"):
            sys.stdout.write("\n")
    else:
        _print_json({k: v for k, v in report.items() if k != "markdown"})
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    tags = [t.strip() for t in (args.tags or "").split(",") if t.strip()]
    warmed_up = True if args.warmed_up else (False if args.no_warmed_up else None)
    passed = True if args.passed else (False if args.failed else None)
    try:
        result = ingest_take(
            audio_path=Path(args.audio),
            song_path=Path(args.song),
            section_ref=args.section,
            date_str=args.date,
            take_id=args.take_id,
            raw_text=args.note or "",
            marker_tags=tags or None,
            marker_sec=args.marker_sec,
            marker_lyric=args.marker_lyric,
            marker_fix=args.marker_fix,
            rpe=args.rpe,
            fatigue=args.fatigue,
            warmed_up=warmed_up,
            passed=passed,
            has_backing_bleed=args.bleed,
            bpm=args.bpm,
            ref_audio_path=Path(args.ref_audio) if args.ref_audio else None,
            live_audio_path=Path(args.live_audio) if getattr(args, "live_audio", None) else None,
            offset_sec=args.offset,
            transpose_semitones=args.transpose,
            enable_demucs=args.demucs,
            vtt_path=Path(args.vtt) if args.vtt else None,
            profile_path=Path(args.profile) if args.profile else None,
            auto_align=args.auto_align,
            out_song_path=Path(args.out_song) if args.out_song else None,
            mark_milestone=args.milestone,
        )
    except Exception as exc:
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 1
    _print_json(result)
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    try:
        if args.song:
            doc = load_json(Path(args.song))
            result = compare_song_takes(doc, args.a, args.b, section_id=args.section)
            _print_json(result)
            return 0
        rep_a = load_json(Path(args.a))
        rep_b = load_json(Path(args.b))
        result = compare_sentence_reports(rep_a, rep_b)
        if args.out_md:
            Path(args.out_md).write_text(result["markdown"], encoding="utf-8")
        if args.format == "md":
            sys.stdout.write(result["markdown"])
        else:
            _print_json({k: v for k, v in result.items() if k != "markdown"})
        return 0
    except Exception as exc:
        print(f"compare failed: {exc}", file=sys.stderr)
        return 1


def cmd_onboard(args: argparse.Namespace) -> int:
    try:
        result = onboard_song(
            title=args.title,
            artist=args.artist or "",
            song_id=args.song_id,
            bpm=args.bpm,
            target_key=args.key,
            folder=Path(args.folder) if args.folder else None,
            youtube_url=args.youtube,
            vtt_path=Path(args.vtt) if args.vtt else None,
            lesson_notes=args.note or [],
            out_dir=Path(args.out_dir) if args.out_dir else LOCAL_SONGS_DIR,
        )
    except Exception as exc:
        print(f"onboard failed: {exc}", file=sys.stderr)
        return 1
    _print_json(result)
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    payload = build_cross_song_dashboard(include_sample_data=not args.no_sample)
    _print_json(payload)
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    return serve_studio(host="127.0.0.1", port=args.port)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vocalctl",
        description="Vocal Practice CLI: filename/schema checks, acoustic analysis, ingest, compare, onboard, dashboard, and Studio UI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    filename = sub.add_parser("filename", help="Validate or build recording filenames")
    filename_sub = filename.add_subparsers(dest="filename_command", required=True)
    validate = filename_sub.add_parser("validate", help="Check a filename against the convention")
    validate.add_argument("name")
    validate.set_defaults(func=cmd_filename_validate)

    normalize = filename_sub.add_parser("normalize", help="Build a canonical filename")
    normalize.add_argument("--song-id", required=True)
    normalize.add_argument("--section", required=True)
    normalize.add_argument("--date", required=True, help="YYYYMMDD or YYYY-MM-DD")
    normalize.add_argument("--take-id", required=True)
    normalize.add_argument("--ext", default="wav")
    normalize.set_defaults(func=cmd_filename_normalize)

    song = sub.add_parser("song", help="Validate UI-Ready song JSON")
    song_sub = song.add_subparsers(dest="song_command", required=True)
    song_validate = song_sub.add_parser("validate", help="Validate one file or data/songs/*.json")
    song_validate.add_argument("path", nargs="?", help="Song JSON path (default: all in data/songs)")
    song_validate.set_defaults(func=cmd_song_validate)

    audio = sub.add_parser("audio", help="Basic recording hygiene checks")
    audio_sub = audio.add_subparsers(dest="audio_command", required=True)
    audio_check = audio_sub.add_parser("check", help="sample rate, channels, duration, clipping")
    audio_check.add_argument("path")
    audio_check.set_defaults(func=cmd_audio_check)

    analyze = sub.add_parser("analyze", help="Acoustic analysis: pitch, cents, RMS, onsets, reference diff")
    analyze.add_argument("audio", help="Audio path (.wav, .m4a, .mp3, etc.)")
    analyze.add_argument("--song", help="Song JSON to write acoustic_metrics into")
    analyze.add_argument("--take-id")
    analyze.add_argument("--bpm", type=float)
    analyze.add_argument("--demucs", action="store_true", help="Attempt optional Demucs (skipped if missing)")
    analyze.add_argument("--ref-audio", help="Reference MV/Live vocal audio for alignment, transposition & dynamics diff")
    analyze.add_argument("--offset", type=float, help="Explicit his_vs_ref offset in seconds")
    analyze.add_argument("--transpose", type=float, help="Explicit transposition semitones (singer - reference)")
    analyze.add_argument("--sample-data", action="store_true")
    analyze.set_defaults(func=cmd_analyze)

    ingest = sub.add_parser("ingest", help="Plan A zero-friction intake: decode, check, analyze, coach & update song JSON")
    ingest.add_argument("audio", help="Recording path (.m4a, .wav, .mp3, etc.)")
    ingest.add_argument("--song", required=True, help="Song JSON path")
    ingest.add_argument("--section", required=True, help="Section id or name (e.g. chorus, sec_chorus, 副歌)")
    ingest.add_argument("--date", help="ISO date YYYY-MM-DD (default: today)")
    ingest.add_argument("--take-id", help="Explicit take id (default: next tXX)")
    ingest.add_argument("--note", default="", help="Raw spoken/typed practice reflection")
    ingest.add_argument("--tags", help="Comma-separated controlled weakness tags")
    ingest.add_argument("--marker-sec", type=float, default=0.0, help="Section-relative marker seconds")
    ingest.add_argument("--marker-lyric", help="Optional lyric excerpt for marker")
    ingest.add_argument("--marker-fix", help="Optional concrete fix cue for marker")
    ingest.add_argument("--rpe", type=int, help="Effort RPE 1-10")
    ingest.add_argument("--fatigue", type=int, help="Vocal fatigue 0-10")
    ingest.add_argument("--warmed-up", action="store_true")
    ingest.add_argument("--no-warmed-up", action="store_true")
    ingest.add_argument("--passed", action="store_true")
    ingest.add_argument("--failed", action="store_true")
    ingest.add_argument("--bleed", action="store_true", help="Recording has speaker backing bleed")
    ingest.add_argument("--bpm", type=float)
    ingest.add_argument("--ref-audio", help="MV reference track for alignment & transposition comparison")
    ingest.add_argument("--live-audio", help="Live MP3/WAV reference track for MV vs Live sentence comparison")
    ingest.add_argument("--offset", type=float, help="Explicit singer-minus-ref offset seconds")
    ingest.add_argument("--transpose", type=float, help="Explicit transposition semitones")
    ingest.add_argument("--demucs", action="store_true")
    ingest.add_argument("--vtt", help="WebVTT captions path")
    ingest.add_argument("--profile", help="Sentence profile JSON path")
    ingest.add_argument("--auto-align", action="store_true", help="Auto-estimate offset against --ref-audio")
    ingest.add_argument("--out-song", help="Output song JSON path (default: data/local/songs/<name>)")
    ingest.add_argument("--milestone", choices=("baseline", "breakthrough", "current_best"))
    ingest.set_defaults(func=cmd_ingest)

    compare = sub.add_parser("compare", help="Compare two sentence reports or two takes in a song JSON")
    compare.add_argument("a", help="Earlier sentence report JSON path (or take_id A when --song is passed)")
    compare.add_argument("b", help="Newer sentence report JSON path (or take_id B when --song is passed)")
    compare.add_argument("--song", help="Song JSON path to compare two take IDs")
    compare.add_argument("--section", help="Optional section id/name when using --song")
    compare.add_argument("--format", choices=("json", "md"), default="md")
    compare.add_argument("--out-md", help="Optional path to save Markdown comparison")
    compare.set_defaults(func=cmd_compare)

    onboard = sub.add_parser("onboard", help="Onboard a new song from a local folder or YouTube URL")
    onboard.add_argument("--title", required=True, help="Song title")
    onboard.add_argument("--artist", default="", help="Artist name")
    onboard.add_argument("--song-id", help="Canonical hyphenated song_id")
    onboard.add_argument("--bpm", type=float)
    onboard.add_argument("--key", help="Target key (e.g. Gb, Original)")
    onboard.add_argument("--folder", help="Local folder containing MV/Live/Backing/Takes/VTT")
    onboard.add_argument("--youtube", help="YouTube URL to fetch captions via yt-dlp if installed")
    onboard.add_argument("--vtt", help="Explicit WebVTT captions path")
    onboard.add_argument("--note", action="append", help="Initial lesson/focus note (repeatable)")
    onboard.add_argument("--out-dir", help="Output directory for song JSON (default: data/local/songs)")
    onboard.set_defaults(func=cmd_onboard)

    dash = sub.add_parser("dashboard", help="Cross-song Vocal Bottleneck Profile & RPE/accuracy trends")
    dash.add_argument("--no-sample", action="store_true", help="Exclude sample_data fixtures")
    dash.set_defaults(func=cmd_dashboard)

    fixtures = sub.add_parser("fixtures", help="Build synthetic sample audio (not a human take)")
    fixtures_sub = fixtures.add_subparsers(dest="fixtures_command", required=True)
    fixtures_build = fixtures_sub.add_parser("build", help="Write the A4-drift fixture and analyze it")
    fixtures_build.set_defaults(func=cmd_fixtures_build)

    stack = sub.add_parser("stack", help="Show optional analysis backends")
    stack.set_defaults(func=cmd_stack)

    empty = sub.add_parser("empty-metrics", help="Print the null acoustic_metrics template")
    empty.set_defaults(func=cmd_empty_metrics)

    sentences = sub.add_parser(
        "sentences",
        help="Sentence-level analysis from timed lyrics + constant MV/recording offset",
    )
    sentences_sub = sentences.add_subparsers(dest="sentences_command", required=True)
    sent_windows = sentences_sub.add_parser(
        "windows",
        help="Parse WebVTT and emit MV / singer / section-relative windows (no audio)",
    )
    sent_windows.add_argument("--vtt", help="WebVTT path (default: profile captions)")
    sent_windows.add_argument("--profile", help="Sentence profile JSON")
    sent_windows.add_argument(
        "--offset",
        type=float,
        help="Singer minus MV seconds (positive = recording later). Required unless --take.",
    )
    sent_windows.add_argument("--take", help="Take id in the profile (e.g. 1202)")
    sent_windows.add_argument(
        "--pause-his",
        help="Singer-timeline pause window start,end (does not add a second offset)",
    )
    sent_windows.set_defaults(func=cmd_sentences_windows)

    sent_analyze = sentences_sub.add_parser(
        "analyze",
        help="Per-sentence onset, ending fade, mid-phrase breaks; no pitch verdict",
    )
    sent_analyze.add_argument("--vtt", help="WebVTT path (default: profile captions)")
    sent_analyze.add_argument("--profile", help="Sentence profile JSON")
    sent_analyze.add_argument("--offset", type=float)
    sent_analyze.add_argument("--take", help="Take id in the profile (e.g. 1202)")
    sent_analyze.add_argument("--pause-his", help="Singer-timeline pause window start,end")
    sent_analyze.add_argument("--audio", help="Local audio of the take (.wav, .m4a, .mp3; not stored in git)")
    sent_analyze.add_argument("--ref-audio", help="Reference MV audio for auto-align & comparison")
    sent_analyze.add_argument("--live-audio", help="Reference Live audio for section-aligned MV vs Live comparison")
    sent_analyze.add_argument("--auto-align", action="store_true", help="Auto-estimate his_vs_mv offset against --ref-audio")
    sent_analyze.add_argument("--auto-pause", action="store_true", help="Auto-detect long non-singing pauses on singer timeline")
    sent_analyze.add_argument("--demucs", action="store_true", help="Use Demucs for reference vocal separation if installed")
    sent_analyze.add_argument("--transpose", type=float, help="Explicit transposition semitones (singer - reference)")
    sent_analyze.add_argument(
        "--allow-missing-audio",
        action="store_true",
        help="Emit time windows and 未能判斷 acoustics when no recording is attached",
    )
    sent_analyze.add_argument(
        "--include-pitch-stats",
        action="store_true",
        help="Store raw per-line cents stats in JSON only; never a 偏低/偏高 verdict",
    )
    sent_analyze.add_argument("--out-json")
    sent_analyze.add_argument("--out-md")
    sent_analyze.add_argument("--format", choices=("json", "md"), default="json")
    sent_analyze.set_defaults(func=cmd_sentences_analyze)

    ui = sub.add_parser("ui", help="Serve the local Vocal Practice Studio UI")
    ui.add_argument("--port", type=int, default=8765)
    ui.set_defaults(func=cmd_ui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
