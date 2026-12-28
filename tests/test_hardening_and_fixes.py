from __future__ import annotations

import json
import threading
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import pytest
from scipy.io import wavfile

from vocal_practice import server as server_mod
from vocal_practice.analysis.captions import parse_webvtt
from vocal_practice.analysis.coach import build_pre_practice_brief
from vocal_practice.analysis.pipeline import tension_windows, vibrato_rate_hz
from vocal_practice.analysis.pitch import PitchTrack, cents_from_nearest_et
from vocal_practice.analysis.sentences import Alignment, LessonNotes, SectionScheme, render_markdown
from vocal_practice.audio_checks import check_audio, load_wav, write_wav_mono
from vocal_practice.audio_io import load_wav_multichannel
from vocal_practice.ingest import ingest_take
from vocal_practice.onboard import onboard_song
from vocal_practice.paths import SONGS_DIR


def _start_test_server() -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server_mod.StudioHandler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, port


def test_server_blocks_repo_files_and_non_audio_paths() -> None:
    srv, port = _start_test_server()
    try:
        for blocked in (
            "/pyproject.toml",
            "/.git/HEAD",
            "/src/vocal_practice/cli.py",
            "/ui/../pyproject.toml",
            "/api/audio?path=pyproject.toml",
            "/api/audio?path=.git/HEAD",
            "/api/audio?path=../pyproject.toml",
            "/api/curves?uri=songs/zai-ye-li-tiao-wu.json",
            "/api/curves?uri=../pyproject.toml",
        ):
            with pytest.raises(HTTPError) as exc_info:
                urlopen(f"http://127.0.0.1:{port}{blocked}")
            assert exc_info.value.code == 404, f"Expected 404 for {blocked}"

        # UI assets and analytics curves still work
        with urlopen(f"http://127.0.0.1:{port}/ui/") as resp:
            assert resp.status == 200
            assert b"Vocal Practice Studio" in resp.read()

        with urlopen(
            f"http://127.0.0.1:{port}/api/curves?uri=analytics/fixture-a4-drift_sustain_20261209_t01_curves.json"
        ) as resp:
            assert resp.status == 200
            curves = json.loads(resp.read().decode("utf-8"))
            assert curves["schema_version"] == "1.0.0"
    finally:
        srv.shutdown()
        srv.server_close()


def test_server_http_range_edge_cases() -> None:
    srv, port = _start_test_server()
    url = f"http://127.0.0.1:{port}/api/audio?path=data/recordings/fixture-a4-drift_sustain_20261209_t01.wav"
    try:
        # Suffix byte range
        req = Request(url, headers={"Range": "bytes=-256"})
        with urlopen(req) as resp:
            assert resp.status == 206
            assert len(resp.read()) == 256

        # Unsatisfiable range -> 416
        req_bad = Request(url, headers={"Range": "bytes=999999999-"})
        with pytest.raises(HTTPError) as exc_info:
            urlopen(req_bad)
        assert exc_info.value.code == 416

        # Empty range bounds -> 416
        req_empty = Request(url, headers={"Range": "bytes=-"})
        with pytest.raises(HTTPError) as exc_info2:
            urlopen(req_empty)
        assert exc_info2.value.code == 416
    finally:
        srv.shutdown()
        srv.server_close()


def test_server_post_security_validation_and_section_stats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    local_songs = tmp_path / "local_songs"
    local_songs.mkdir()
    monkeypatch.setattr(server_mod, "LOCAL_SONGS_DIR", local_songs)
    # Also redirect discover_song_files so writes land in tmp_path
    src_doc = (SONGS_DIR / "zai-ye-li-tiao-wu.json").read_text(encoding="utf-8")
    tmp_song = local_songs / "zai-ye-li-tiao-wu.json"
    tmp_song.write_text(src_doc, encoding="utf-8")
    monkeypatch.setattr(server_mod, "discover_song_files", lambda: [(tmp_song, "local")])

    srv, port = _start_test_server()
    post_url = f"http://127.0.0.1:{port}/api/song/zai-ye-li-tiao-wu/update"
    try:
        # 1. Cross-origin POST rejected with 403
        req_csrf = Request(
            post_url,
            data=b'{"section_id":"sec_verse1","take_id":"t01","effort_rpe":5}',
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_csrf:
            urlopen(req_csrf)
        assert exc_csrf.value.code == 403

        # 2. Non-JSON Content-Type rejected with 415
        req_ct = Request(
            post_url,
            data=b'{"section_id":"sec_verse1","take_id":"t01"}',
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_ct:
            urlopen(req_ct)
        assert exc_ct.value.code == 415

        # 3. Invalid field type returns 400 cleanly
        req_bad_type = Request(
            post_url,
            data=b'{"section_id":"sec_verse1","take_id":"t01","effort_rpe":"not-a-number"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_bad:
            urlopen(req_bad_type)
        assert exc_bad.value.code == 400

        # 4. Valid update saves atomically and recomputes section stats
        payload = json.dumps(
            {
                "section_id": "sec_verse1",
                "take_id": "t01",
                "effort_rpe": 5,
                "passed": True,
                "marker": {"sec": 1.2, "tags": ["breath_support"], "note": "支撐穩咗"},
            }
        ).encode("utf-8")
        req_ok = Request(
            post_url,
            data=payload,
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
            method="POST",
        )
        with urlopen(req_ok) as resp:
            assert resp.status == 200
            out = json.loads(resp.read().decode("utf-8"))
            assert out["ok"] is True
            sec = out["payload"]["document"]["sections"][0]
            assert sec["latest_rpe"] == 5
            assert sec["consistency_rate"] == 1.0
    finally:
        srv.shutdown()
        srv.server_close()


def test_24bit_pcm_and_32bit_float_wav_loading(tmp_path: Path) -> None:
    sr = 44100
    t = np.arange(int(sr * 0.6)) / sr
    tone = (0.3 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)

    # 24-bit PCM WAV
    pcm24_path = tmp_path / "pcm24.wav"
    ints = np.clip(np.round(tone * 8388607.0), -8388608, 8388607).astype(np.int32)
    b0 = (ints & 0xFF).astype(np.uint8)
    b1 = ((ints >> 8) & 0xFF).astype(np.uint8)
    b2 = ((ints >> 16) & 0xFF).astype(np.uint8)
    raw24 = np.stack([b0, b1, b2], axis=1).tobytes()
    with wave.open(str(pcm24_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(3)
        wf.setframerate(sr)
        wf.writeframes(raw24)

    wav24 = load_wav(pcm24_path)
    assert wav24.sample_format == "int24"
    assert wav24.sample_rate == sr
    assert float(np.max(np.abs(wav24.samples - tone))) < 1e-4
    arr24, sr24, ch24 = load_wav_multichannel(pcm24_path)
    assert sr24 == sr and ch24 == 1 and arr24.shape == (len(tone), 1)
    assert check_audio(pcm24_path).ok

    # 32-bit IEEE float WAV
    f32_path = tmp_path / "float32.wav"
    wavfile.write(str(f32_path), sr, tone)
    wavf = load_wav(f32_path)
    assert wavf.sample_rate == sr
    assert float(np.max(np.abs(wavf.samples - tone))) < 1e-5
    arrf, srf, chf = load_wav_multichannel(f32_path)
    assert srf == sr and chf == 1 and arrf.shape == (len(tone), 1)
    assert check_audio(f32_path).ok


def test_vibrato_across_semitone_wrap_and_rejects_random_wobble() -> None:
    times = np.arange(0.0, 2.0, 0.01)
    # 6.0 Hz vibrato centered at +45c with +/-40c swing crosses the +50c ET wrap boundary every cycle
    cents_true = 45.0 + 40.0 * np.sin(2.0 * np.pi * 6.0 * times)
    f0 = 440.0 * (2.0 ** (cents_true / 1200.0))
    voiced = np.ones_like(times, dtype=bool)
    track = PitchTrack(
        times_sec=times,
        f0_hz=f0,
        voiced=voiced,
        cents_error=cents_from_nearest_et(f0),
        tracker="test",
        hop_length=256,
    )
    rate = vibrato_rate_hz(track)
    assert rate is not None
    assert rate == pytest.approx(6.0, abs=0.5)

    # Non-periodic broadband noise should NOT report a bogus vibrato rate
    rng = np.random.default_rng(42)
    noisy_f0 = 440.0 * (2.0 ** (rng.normal(0.0, 22.0, size=len(times)) / 1200.0))
    noisy_track = PitchTrack(
        times_sec=times,
        f0_hz=noisy_f0,
        voiced=voiced,
        cents_error=cents_from_nearest_et(noisy_f0),
        tracker="test",
        hop_length=256,
    )
    assert vibrato_rate_hz(noisy_track) is None


def test_tension_windows_matches_steady_note_run() -> None:
    times = np.arange(0.0, 4.0, 0.01)
    f0 = np.full_like(times, np.nan)
    voiced = np.zeros_like(times, dtype=bool)
    # 0.2..2.0s: fast-changing melody (long voiced run, NO steady note > 0.6s)
    m1 = (times >= 0.2) & (times < 2.0)
    idx1 = np.where(m1)[0]
    voiced[idx1] = True
    # Alternate notes every 0.3s so steady runs are <= 0.3s
    f0[idx1] = np.where(((times[idx1] // 0.3) % 2) == 0, 330.0, 440.0)
    # 2.5..3.6s: steady note sagging -40 cents
    m2 = (times >= 2.5) & (times < 3.6)
    idx2 = np.where(m2)[0]
    voiced[idx2] = True
    f0[idx2] = 440.0 * (2.0 ** (np.linspace(0.0, -40.0, len(idx2)) / 1200.0))

    track = PitchTrack(
        times_sec=times,
        f0_hz=f0,
        voiced=voiced,
        cents_error=cents_from_nearest_et(f0),
        tracker="test",
        hop_length=256,
    )
    flags = tension_windows(track)
    assert flags and len(flags) == 1
    assert flags[0]["reason"] == "pitch_sag"
    assert flags[0]["start_sec"] == pytest.approx(2.5, abs=0.05)
    assert flags[0]["end_sec"] == pytest.approx(3.6, abs=0.05)


def test_webvtt_handles_bom_crlf_inline_tags_and_english_spacing(tmp_path: Path) -> None:
    vtt = tmp_path / "sample.vtt"
    content = (
        "\ufeffWEBVTT\r\n"
        "Kind: captions\r\n"
        "\r\n"
        "00:00:01.000 --> 00:00:03.500\r\n"
        "<c>Dancing</c><00:00:01.500> in the\r\n"
        "night &amp; stars\r\n"
        "\r\n"
        "00:00:04.000 --> 00:00:06.000\r\n"
        "<i>我在</i>\r\n"
        "夜裏跳舞\r\n"
    )
    vtt.write_bytes(content.encode("utf-8"))
    cues = parse_webvtt(vtt)
    assert len(cues) == 2
    assert cues[0].lyric == "Dancing in the night & stars"
    assert cues[1].lyric == "我在夜裏跳舞"


def test_onboard_section_slugs_and_unique_cjk_song_ids(tmp_path: Path) -> None:
    ob1 = onboard_song(title="夜曲", artist="周杰倫", out_dir=tmp_path)
    ob2 = onboard_song(title="晴天", artist="周杰倫", out_dir=tmp_path)
    assert ob1["song_id"] != ob2["song_id"]
    doc1 = json.loads(Path(ob1["song_path"]).read_text(encoding="utf-8"))
    assert [s["id"] for s in doc1["sections"]] == ["sec_verse1", "sec_chorus1"]


def test_pre_practice_brief_refreshes_when_existing_focus_is_full() -> None:
    brief = build_pre_practice_brief(
        existing_focus=[
            "自訂提示1",
            "自訂提示2",
            "自訂提示3",
            "重點 A-B Loop：第1句「舊句」（尾音急收）",
            "2 分鐘彈唇（Lip Trill）練長音 sustain，保持腹部微外擴支撐到句尾",
        ],
        take={"id": "t02", "date": "2026-12-28", "effort_rpe": 5, "acoustic_metrics": {}},
        coach_result={
            "insights": [],
            "top_drill_sentences": [{"i": 11, "lyric": "我在夜裏跳舞", "reasons": ["尾音急收 (0.08s)"]}],
            "recommended_drills": ["每個字尾音慢慢放（>0.20s 淡出），唔好 sharp cut，連音保持母音流暢"],
        },
    )
    assert len(brief["focus"]) <= 5
    assert any("第11句「我在夜裏跳舞」" in item for item in brief["focus"])
    assert not any("第1句「舊句」" in item for item in brief["focus"])


def test_reingest_canonical_wav_in_place_does_not_raise_samefile(tmp_path: Path) -> None:
    ob = onboard_song(title="Test", song_id="test-samefile", out_dir=tmp_path / "songs")
    song_json = Path(ob["song_path"])
    rec_dir = tmp_path / "rec"
    rec_dir.mkdir()
    sr = 22050
    t = np.arange(int(sr * 0.8)) / sr
    sig = (0.25 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    canonical_wav = rec_dir / "test-samefile_verse1_20261228_t01.wav"
    write_wav_mono(canonical_wav, sig, sr)

    res = ingest_take(
        audio_path=canonical_wav,
        song_path=song_json,
        section_ref="verse1",
        date_str="2026-12-28",
        take_id="t01",
        out_song_path=song_json,
        recordings_dir=rec_dir,
        analytics_dir=tmp_path / "ana",
    )
    assert res["take"]["audio_file"] == canonical_wav.name


def test_render_markdown_handles_negative_offset() -> None:
    md = render_markdown(
        title="測試歌",
        take_label="t01",
        alignment=Alignment(his_vs_mv_sec=-2.35),
        scheme=SectionScheme(starts_mv={"主歌1": 0.0}),
        lesson_notes=LessonNotes(notes=("a", "b", "c"), dance_pin_substring=""),
        rows=[],
    )
    assert "比 MV 早 2.35 秒" in md
    assert "2026-11-28" not in md
