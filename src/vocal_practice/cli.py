from __future__ import annotations

import argparse
import json
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from vocal_practice.analysis.optional_backends import describe_optional_stack
from vocal_practice.analysis.pipeline import empty_metrics, write_analysis
from vocal_practice.audio_checks import check_audio
from vocal_practice.filenames import FilenameError, build_filename, validate_filename
from vocal_practice.fixtures import write_fixture_wav
from vocal_practice.paths import DATA_DIR, REPO_ROOT, SONGS_DIR, UI_DIR
from vocal_practice.schema_validate import (
    assert_schema_matches_taxonomy,
    validate_song_file,
)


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
    try:
        result = write_analysis(
            wav,
            song_path=song,
            take_id=args.take_id,
            bpm=args.bpm,
            enable_demucs=args.demucs,
            sample_data=args.sample_data,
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


class _UiHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(REPO_ROOT), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def cmd_ui(args: argparse.Namespace) -> int:
    if not UI_DIR.is_dir():
        print(f"UI directory missing: {UI_DIR}", file=sys.stderr)
        return 1
    server = ThreadingHTTPServer(("127.0.0.1", args.port), _UiHandler)
    url = f"http://127.0.0.1:{args.port}/ui/"
    print(f"Serving {REPO_ROOT}")
    print(f"Open {url}")
    print(f"Song JSON: {DATA_DIR / 'songs'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vocalctl",
        description="Phase 1 vocal-practice CLI: filenames, song contract, audio checks, analysis skeleton.",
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

    analyze = sub.add_parser("analyze", help="Phase 2 skeleton: pitch, cents, RMS, onsets")
    analyze.add_argument("audio", help="WAV path")
    analyze.add_argument("--song", help="Song JSON to write acoustic_metrics into")
    analyze.add_argument("--take-id")
    analyze.add_argument("--bpm", type=float)
    analyze.add_argument("--demucs", action="store_true", help="Attempt optional Demucs (skipped if missing)")
    analyze.add_argument("--sample-data", action="store_true")
    analyze.set_defaults(func=cmd_analyze)

    fixtures = sub.add_parser("fixtures", help="Build synthetic sample audio (not a human take)")
    fixtures_sub = fixtures.add_subparsers(dest="fixtures_command", required=True)
    fixtures_build = fixtures_sub.add_parser("build", help="Write the A4-drift fixture and analyze it")
    fixtures_build.set_defaults(func=cmd_fixtures_build)

    stack = sub.add_parser("stack", help="Show optional analysis backends")
    stack.set_defaults(func=cmd_stack)

    empty = sub.add_parser("empty-metrics", help="Print the null acoustic_metrics template")
    empty.set_defaults(func=cmd_empty_metrics)

    ui = sub.add_parser("ui", help="Serve the Phase 3 skeleton UI")
    ui.add_argument("--port", type=int, default=8765)
    ui.set_defaults(func=cmd_ui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
