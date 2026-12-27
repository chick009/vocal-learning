from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
import pytest

from vocal_practice.analysis.alignment import detect_long_pauses, estimate_offset_sec
from vocal_practice.analysis.coach import cross_validate_take
from vocal_practice.analysis.compare import compare_sentence_reports, compare_song_takes
from vocal_practice.analysis.pitch import cents_from_reference, yin_f0_hz
from vocal_practice.analysis.reference import estimate_transposition
from vocal_practice.analysis.voice_quality import analyze_voice_quality
from vocal_practice.audio_checks import write_wav_mono
from vocal_practice.cli import main
from vocal_practice.dashboard import build_cross_song_dashboard
from vocal_practice.ingest import ingest_take
from vocal_practice.onboard import onboard_song
from vocal_practice.paths import SONGS_DIR
from vocal_practice.schema_validate import validate_song_file
from vocal_practice.server import StudioHandler


def _synth_melody(sr: int, freqs: list[float], note_sec: float | list[float] = 0.5) -> np.ndarray:
    chunks = []
    durations = [note_sec] * len(freqs) if isinstance(note_sec, (int, float)) else note_sec
    for f, dur in zip(freqs, durations):
        t = np.arange(int(sr * dur)) / sr
        env = np.minimum(1.0, t / 0.03) * np.minimum(1.0, (dur - t) / 0.05)
        sig = 0.35 * env * (np.sin(2 * np.pi * f * t) + 0.3 * np.sin(2 * np.pi * 2 * f * t))
        chunks.append(sig)
    return np.concatenate(chunks).astype(np.float32)


def test_yin_first_local_minimum_avoids_octave_drop() -> None:
    sr = 22050
    t = np.arange(int(sr * 1.2)) / sr
    # Rich harmonic tone at 440 Hz (A4) where subharmonic at 220 Hz also dips in CMND
    sig = (0.3 * np.sin(2 * np.pi * 440 * t) + 0.25 * np.sin(2 * np.pi * 880 * t)).astype(np.float32)
    track = yin_f0_hz(sig, sr)
    voiced = track.f0_hz[track.voiced]
    assert voiced.size > 20
    assert float(np.median(voiced)) == pytest.approx(440.0, abs=5.0)


def test_auto_offset_and_transposition_estimation() -> None:
    sr = 22050
    ref_freqs = [330.0, 392.0, 440.0, 392.0, 349.23, 330.0, 293.66, 330.0]
    durs = [0.42, 0.22, 0.68, 0.28, 0.55, 0.18, 0.72, 0.40]
    ref_sig = _synth_melody(sr, ref_freqs, note_sec=durs)

    # Shift singer 7 semitones lower and delay by +1.25s
    shift_st = -7
    his_freqs = [f * (2.0 ** (shift_st / 12.0)) for f in ref_freqs]
    delay = np.zeros(int(sr * 1.25), dtype=np.float32)
    his_sig = np.concatenate([delay, _synth_melody(sr, his_freqs, note_sec=durs)])

    est = estimate_offset_sec(his_sig, sr, ref_sig, sr, max_lag_sec=5.0)
    assert est.his_vs_ref_sec == pytest.approx(1.25, abs=0.06)
    assert est.confidence > 0.2

    # Check transposition estimation on aligned f0
    his_f0 = np.array(his_freqs * 10, dtype=np.float64)
    ref_f0 = np.array(ref_freqs * 10, dtype=np.float64)
    trans = estimate_transposition(his_f0, ref_f0)
    assert trans.semitones_int == -7
    assert trans.confidence > 0.9

    cents = cents_from_reference(his_f0, ref_f0, transpose_semitones=-7)
    assert float(np.nanmean(np.abs(cents))) < 1.0


def test_detect_long_pauses_finds_middle_silence() -> None:
    times = np.linspace(0.0, 60.0, 3000)
    voiced = np.ones_like(times, dtype=bool)
    voiced[(times >= 22.0) & (times <= 35.0)] = False
    pauses = detect_long_pauses(times, voiced, min_pause_sec=8.0)
    assert len(pauses) == 1
    assert 20.0 <= pauses[0][0] <= 24.0
    assert 33.0 <= pauses[0][1] <= 37.0


def test_voice_quality_legato_and_spectral_features() -> None:
    sr = 22050
    sig = _synth_melody(sr, [261.63, 293.66, 329.63], note_sec=0.6)
    track = yin_f0_hz(sig, sr)
    rms = np.full(len(track.times_sec), -18.0)
    vq = analyze_voice_quality(sig, sr, track.times_sec, rms, track.voiced, track.f0_hz, hop_length=track.hop_length)
    assert vq.spectral_centroid_hz is not None and vq.spectral_centroid_hz > 100
    assert vq.spectral_tilt_db is not None
    assert vq.legato_continuity_score is not None and vq.legato_continuity_score > 70.0

    # V2 calibration: smooth connected phrase must score clearly higher than choppy deep-dip phrase
    from vocal_practice.analysis.voice_quality import compute_legato_detail

    t = np.arange(0.0, 3.0, 0.01)
    voiced = np.ones_like(t, dtype=bool)
    # 80ms unvoiced consonant gap should NOT count as a true breath break
    voiced[(t >= 1.0) & (t < 1.08)] = False
    smooth_rms = -18.0 + 1.5 * np.sin(2 * np.pi * 0.7 * t)
    choppy_rms = np.where((np.floor(t * 2.0) % 2) == 0, -14.0, -34.0)
    choppy_voiced = (np.floor(t * 2.0) % 2) == 0
    leg_smooth = compute_legato_detail(t, smooth_rms, voiced)
    leg_choppy = compute_legato_detail(t, choppy_rms, choppy_voiced)
    assert leg_smooth is not None and leg_choppy is not None
    assert leg_smooth.true_breaks_count == 0
    assert leg_smooth.score > leg_choppy.score + 20.0


def test_coach_cross_validation_triggers_all_three_patterns() -> None:
    # 1. True progress
    prog = cross_validate_take(
        {
            "effort_rpe": 5,
            "passed": True,
            "markers": [],
            "acoustic_metrics": {"pitch_in_tune_pct": 88.0, "mean_abs_cents_error": 12.0},
        },
        previous_takes=[{"effort_rpe": 8}],
    )
    assert any(i["kind"] == "true_progress" for i in prog["insights"])

    # 2. Compensation warning
    comp = cross_validate_take(
        {
            "effort_rpe": 8,
            "passed": True,
            "markers": [{"tags": ["throat_tension"]}],
            "acoustic_metrics": {
                "pitch_in_tune_pct": 85.0,
                "tension_flag_windows": [{"start_sec": 2.0, "end_sec": 3.0, "reason": "spectral_harshness"}],
            },
        }
    )
    assert any(i["kind"] == "compensation_warning" for i in comp["insights"])

    # 3. Hidden blind spot
    blind = cross_validate_take(
        {
            "effort_rpe": 4,
            "passed": True,
            "markers": [],
            "acoustic_metrics": {"sustain_pitch_drift_cents": -28.0, "ref_dynamic_gap_db": -5.0},
        }
    )
    assert any(i["kind"] == "hidden_blind_spot" for i in blind["insights"])


def test_compare_sentence_reports_and_song_takes() -> None:
    rep_a = {
        "take": "Take 1",
        "rows": [
            {"i": 1, "section": "副歌", "lyric": "我在夜裏跳舞", "judge": "ok", "fade": {"fade_sec": 0.08, "sharp": True}, "onset": {"head_minus_mid_db": 6.0}, "breaks": {"count": 1}},
        ],
    }
    rep_b = {
        "take": "Take 2",
        "rows": [
            {"i": 1, "section": "副歌", "lyric": "我在夜裏跳舞", "judge": "ok", "fade": {"fade_sec": 0.30, "sharp": False}, "onset": {"head_minus_mid_db": 1.0}, "breaks": {"count": 0}},
        ],
    }
    diff = compare_sentence_reports(rep_a, rep_b)
    assert diff["summary"]["sharp_fade_delta"] == -1
    assert diff["summary"]["total_breaks_delta"] == -1
    assert len(diff["improved_fade"]) == 1
    assert len(diff["improved_onset"]) == 1
    assert "我在夜裏跳舞" in diff["markdown"]

    song_doc = {
        "song": {"title": "Test"},
        "sections": [
            {
                "id": "sec_chorus",
                "name": "副歌",
                "takes": [
                    {"id": "t01", "date": "2026-12-01", "effort_rpe": 8, "passed": False, "acoustic_metrics": {"pitch_in_tune_pct": 70.0}},
                    {"id": "t02", "date": "2026-12-09", "effort_rpe": 5, "passed": True, "acoustic_metrics": {"pitch_in_tune_pct": 88.0}},
                ],
            }
        ],
    }
    take_diff = compare_song_takes(song_doc, "t01", "t02")
    assert take_diff["deltas"]["effort_rpe_delta"] == -3
    assert take_diff["deltas"]["pitch_in_tune_pct_delta"] == 18.0


def test_ingest_and_onboard_end_to_end(tmp_path: Path) -> None:
    # Onboard from a synthetic folder
    folder = tmp_path / "my_song"
    folder.mkdir()
    sr = 22050
    ref_wav = folder / "demo_MV.wav"
    take_wav = folder / "take_01.wav"
    write_wav_mono(ref_wav, _synth_melody(sr, [330.0, 392.0, 440.0, 392.0], note_sec=0.5), sr)
    write_wav_mono(take_wav, _synth_melody(sr, [330.0, 392.0, 440.0, 392.0], note_sec=0.5), sr)

    ob = onboard_song(
        title="測試歌曲",
        artist="測試歌手",
        song_id="test-song",
        bpm=80,
        folder=folder,
        out_dir=tmp_path / "songs",
    )
    song_json = Path(ob["song_path"])
    assert song_json.is_file()
    _doc, errs = validate_song_file(song_json)
    assert errs == []

    # Ingest a take against the onboarded song + reference
    res = ingest_take(
        audio_path=take_wav,
        song_path=song_json,
        section_ref="verse1",
        date_str="2026-12-12",
        raw_text="試唱第一段，尾音順咗",
        marker_tags=["breath_support"],
        rpe=5,
        fatigue=2,
        warmed_up=True,
        passed=True,
        ref_audio_path=ref_wav,
        auto_align=True,
        out_song_path=song_json,
        recordings_dir=tmp_path / "rec",
        analytics_dir=tmp_path / "ana",
        mark_milestone="baseline",
    )
    assert res["take"]["id"] == "t01"
    assert res["take"]["acoustic_metrics"]["alignment_offset_ms"] is not None
    assert res["take"]["acoustic_metrics"]["ref_dynamic_gap_db"] is not None
    _doc2, errs2 = validate_song_file(song_json)
    assert errs2 == []


def test_studio_api_endpoints_and_range_streaming() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), StudioHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/songs") as resp:
            assert resp.status == 200
            songs = json.loads(resp.read().decode("utf-8"))["songs"]
            assert any(s["id"] == "zai-ye-li-tiao-wu" for s in songs)

        with urlopen(f"http://127.0.0.1:{port}/api/song/zai-ye-li-tiao-wu") as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["document"]["song"]["id"] == "zai-ye-li-tiao-wu"

        with urlopen(f"http://127.0.0.1:{port}/api/dashboard") as resp:
            assert resp.status == 200
            dash = json.loads(resp.read().decode("utf-8"))
            assert "bottleneck_ranking" in dash

        # Range request against fixture WAV
        req = Request(
            f"http://127.0.0.1:{port}/api/audio?path=data/recordings/fixture-a4-drift_sustain_20261209_t01.wav",
            headers={"Range": "bytes=0-1023"},
        )
        with urlopen(req) as resp:
            assert resp.status == 206
            assert len(resp.read()) == 1024
    finally:
        server.shutdown()
        server.server_close()


def test_cli_dashboard_command() -> None:
    assert main(["dashboard"]) == 0
    assert build_cross_song_dashboard()["songs"]
