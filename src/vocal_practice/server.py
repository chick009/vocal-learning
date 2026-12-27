from __future__ import annotations

import json
import mimetypes
import re
import sys
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from vocal_practice.analysis.coach import cross_validate_take
from vocal_practice.dashboard import build_cross_song_dashboard, discover_song_files
from vocal_practice.paths import (
    ANALYTICS_DIR,
    DATA_DIR,
    LOCAL_ANALYTICS_DIR,
    LOCAL_RECORDINGS_DIR,
    LOCAL_SONGS_DIR,
    RECORDINGS_DIR,
    REPO_ROOT,
    UI_DIR,
)
from vocal_practice.schema_validate import validate_song_document
from vocal_practice.taxonomy import load_taxonomy

MIME_OVERRIDES = {
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
}


def _find_song_entry(song_id: str) -> tuple[Path, str] | None:
    for path, source in discover_song_files():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if (doc.get("song") or {}).get("id") == song_id or path.stem == song_id:
            return path, source
    return None


def _safe_resolve_repo_path(raw: str | None) -> Path | None:
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = (REPO_ROOT / p).resolve()
    else:
        p = p.resolve()
    try:
        p.relative_to(REPO_ROOT.resolve())
    except ValueError:
        return None
    return p if p.is_file() else None


def _audio_url_for(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        rel = str(path.resolve().relative_to(REPO_ROOT.resolve()))
    except ValueError:
        return None
    return f"/api/audio?path={quote(rel)}"


def _resolve_take_audio(take: dict[str, Any]) -> Path | None:
    candidates: list[Path] = []
    audio_file = take.get("audio_file")
    if audio_file:
        candidates.extend([LOCAL_RECORDINGS_DIR / audio_file, RECORDINGS_DIR / audio_file])
    orig = take.get("original_audio_file")
    if orig:
        p = Path(orig)
        candidates.append(p if p.is_absolute() else REPO_ROOT / p)
    for cand in candidates:
        resolved = _safe_resolve_repo_path(str(cand))
        if resolved is not None:
            return resolved
    return None


def _find_sidecar(curve_uri: str | None, suffix: str) -> Path | None:
    if not curve_uri:
        return None
    curve_path = DATA_DIR / curve_uri
    cand_name = curve_path.name.replace("_curves.json", suffix)
    for folder in (curve_path.parent, LOCAL_ANALYTICS_DIR, ANALYTICS_DIR):
        cand = folder / cand_name
        if cand.is_file():
            return cand
    return None


def _enrich_song_payload(doc: dict[str, Any], source: str) -> dict[str, Any]:
    materials = doc.get("materials") or {}
    audio_tracks: dict[str, str | None] = {}
    for key in ("mv", "live", "backing"):
        slot = materials.get(key) or {}
        audio_tracks[key] = _audio_url_for(_safe_resolve_repo_path(slot.get("uri")))

    take_extras: dict[str, dict[str, Any]] = {}
    latest_sentences: dict[str, Any] | None = None
    latest_coach: dict[str, Any] | None = None

    for sec in doc.get("sections", []):
        takes = sec.get("takes", [])
        for idx, take in enumerate(takes):
            af = take.get("audio_file") or f"{sec['id']}_{take['id']}"
            metrics = take.get("acoustic_metrics") or {}
            curve_uri = metrics.get("curve_data_uri")
            audio_p = _resolve_take_audio(take)
            ref_curves_p = _find_sidecar(curve_uri, "_ref_curves.json")
            sent_p = _find_sidecar(curve_uri, "_sentences.json")
            coach_p = _find_sidecar(curve_uri, "_coach.json")

            sent_data = None
            if sent_p:
                try:
                    sent_data = json.loads(sent_p.read_text(encoding="utf-8"))
                    latest_sentences = sent_data
                except Exception:
                    pass

            coach_data = None
            if coach_p:
                try:
                    coach_data = json.loads(coach_p.read_text(encoding="utf-8"))
                    latest_coach = coach_data
                except Exception:
                    pass
            if coach_data is None:
                coach_data = {
                    "take_id": take.get("id"),
                    "section_id": sec.get("id"),
                    "coach": cross_validate_take(take, previous_takes=takes[:idx], sentence_report=sent_data),
                }
                if latest_coach is None:
                    latest_coach = coach_data

            ref_curves_uri = None
            if ref_curves_p:
                try:
                    ref_curves_uri = str(ref_curves_p.relative_to(DATA_DIR))
                except ValueError:
                    ref_curves_uri = None

            take_extras[af] = {
                "audio_url": _audio_url_for(audio_p),
                "ref_curves_uri": ref_curves_uri,
                "has_sentences": sent_data is not None,
                "sentences": sent_data,
                "coach": coach_data,
            }

    return {
        "source": source,
        "document": doc,
        "audio_tracks": audio_tracks,
        "take_extras": take_extras,
        "latest_sentences": latest_sentences,
        "latest_coach": latest_coach,
        "taxonomy": load_taxonomy().get("tags", []),
    }


class StudioHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(REPO_ROOT), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _stream_audio(self, path: Path) -> None:
        size = path.stat().st_size
        mime = MIME_OVERRIDES.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        range_hdr = self.headers.get("Range")
        start = 0
        end = size - 1
        status = HTTPStatus.OK

        if range_hdr:
            m = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip())
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
                if start >= size or start > end:
                    self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    return
                status = HTTPStatus.PARTIAL_CONTENT

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()

        with path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except BrokenPipeError:
                    break
                remaining -= len(chunk)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/ui/")
            self.end_headers()
            return

        if parsed.path == "/api/songs":
            items = []
            for path, source in discover_song_files():
                try:
                    doc = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                song = doc.get("song") or {}
                items.append(
                    {
                        "id": song.get("id") or path.stem,
                        "title": song.get("title") or path.stem,
                        "artist": song.get("artist") or "",
                        "sample_data": bool(doc.get("sample_data")),
                        "source": source,
                        "takes_count": sum(len(s.get("takes", [])) for s in doc.get("sections", [])),
                    }
                )
            self._send_json({"songs": items})
            return

        if parsed.path.startswith("/api/song/"):
            song_id = unquote(parsed.path.removeprefix("/api/song/").strip("/"))
            found = _find_song_entry(song_id)
            if not found:
                self._send_json({"error": f"song not found: {song_id}"}, HTTPStatus.NOT_FOUND)
                return
            path, source = found
            doc = json.loads(path.read_text(encoding="utf-8"))
            self._send_json(_enrich_song_payload(doc, source))
            return

        if parsed.path == "/api/dashboard":
            qs = parse_qs(parsed.query)
            include_sample = qs.get("include_sample", ["1"])[0] != "0"
            payload = build_cross_song_dashboard(include_sample_data=include_sample)
            payload["taxonomy"] = load_taxonomy().get("tags", [])
            self._send_json(payload)
            return

        if parsed.path == "/api/audio":
            qs = parse_qs(parsed.query)
            raw_path = (qs.get("path") or [None])[0]
            audio_p = _safe_resolve_repo_path(raw_path)
            if audio_p is None:
                self._send_json({"error": "audio not found or outside workspace"}, HTTPStatus.NOT_FOUND)
                return
            self._stream_audio(audio_p)
            return

        super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        m = re.match(r"^/api/song/([^/]+)/update$", parsed.path)
        if not m:
            self._send_json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
            return
        song_id = unquote(m.group(1))
        found = _find_song_entry(song_id)
        if not found:
            self._send_json({"error": f"song not found: {song_id}"}, HTTPStatus.NOT_FOUND)
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length)
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            self._send_json({"error": f"invalid JSON: {exc}"}, HTTPStatus.BAD_REQUEST)
            return

        path, _source = found
        doc = json.loads(path.read_text(encoding="utf-8"))
        section_id = body.get("section_id")
        take_id = body.get("take_id")

        target_sec = next((s for s in doc.get("sections", []) if s.get("id") == section_id), None)
        if not target_sec:
            self._send_json({"error": f"section not found: {section_id}"}, HTTPStatus.BAD_REQUEST)
            return
        target_take = next((t for t in target_sec.get("takes", []) if t.get("id") == take_id), None)
        if not target_take:
            self._send_json({"error": f"take not found: {take_id}"}, HTTPStatus.BAD_REQUEST)
            return

        # Apply updates safely
        if "effort_rpe" in body and body["effort_rpe"] is not None:
            target_take["effort_rpe"] = int(body["effort_rpe"])
            target_sec["latest_rpe"] = int(body["effort_rpe"])
        if "vocal_fatigue" in body and body["vocal_fatigue"] is not None:
            target_take["vocal_fatigue"] = int(body["vocal_fatigue"])
        if "passed" in body and body["passed"] is not None:
            target_take["passed"] = bool(body["passed"])
        if body.get("milestone") in ("baseline", "breakthrough", "current_best"):
            target_sec.setdefault("milestone_takes", {})[body["milestone"]] = target_take["audio_file"]
        if body.get("marker"):
            mk = body["marker"]
            tags = [t for t in (mk.get("tags") or []) if t]
            if not tags:
                self._send_json({"error": "marker requires at least one controlled weakness tag"}, HTTPStatus.BAD_REQUEST)
                return
            target_take.setdefault("markers", []).append(
                {
                    "sec": max(0.0, float(mk.get("sec", 0.0))),
                    "lyric": mk.get("lyric") or None,
                    "tags": tags,
                    "note": str(mk.get("note") or ""),
                    "fix": mk.get("fix") or None,
                }
            )

        errors = validate_song_document(doc)
        if errors:
            self._send_json({"error": "schema validation failed", "details": errors}, HTTPStatus.BAD_REQUEST)
            return

        # Save edits to data/local/songs/ so git-tracked samples are never polluted
        LOCAL_SONGS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = LOCAL_SONGS_DIR / path.name
        out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self._send_json({"ok": True, "saved_to": str(out_path), "payload": _enrich_song_payload(doc, "local")})


def serve_studio(host: str = "127.0.0.1", port: int = 8765) -> int:
    if not UI_DIR.is_dir():
        print(f"UI directory missing: {UI_DIR}", file=sys.stderr)
        return 1
    server = ThreadingHTTPServer((host, port), StudioHandler)
    url = f"http://{host}:{port}/ui/"
    print(f"Vocal Practice Studio serving {REPO_ROOT}")
    print(f"Open {url}")
    print(f"Repo songs:  {DATA_DIR / 'songs'}")
    print(f"Local songs: {LOCAL_SONGS_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0
