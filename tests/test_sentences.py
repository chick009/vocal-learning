from pathlib import Path

import numpy as np
import pytest

from vocal_practice.analysis.captions import parse_webvtt
from vocal_practice.analysis.pitch import PitchTrack
from vocal_practice.analysis.sentence_metrics import (
    SHARP_FADE_SEC,
    fade_label,
    mid_phrase_breaks,
    onset_softness,
    phrase_end_fade,
)
from vocal_practice.analysis.sentences import (
    Alignment,
    PITCH_VERDICT_FORBIDDEN,
    analyze_sentences,
    default_zai_ye_li_profile,
    render_markdown,
    run_sentence_analysis,
    sentence_windows,
)
from vocal_practice.cli import main
from vocal_practice.paths import LYRICS_DIR, SONGS_DIR


OFFSET = 5.596
PAUSE = (100.0, 118.8)


def _profile_cues():
    profile = default_zai_ye_li_profile()
    cues = parse_webvtt(profile.captions, skip_lyric_prefixes=profile.skip_lyric_prefixes)
    alignment = Alignment(his_vs_mv_sec=OFFSET, pause_his_sec=PAUSE)
    return profile, cues, alignment


def test_vtt_parses_fifty_one_lyric_lines_and_skips_title_card() -> None:
    profile, cues, _alignment = _profile_cues()
    assert profile.captions == LYRICS_DIR / "zai-ye-li-tiao-wu.zh-Hant.vtt"
    assert len(cues) == 51
    assert cues[0].lyric == "我已做好了所有準備"
    assert cues[0].mv_start == 9.0
    assert not any(c.lyric.startswith("在夜裏跳舞 -") for c in cues)
    assert cues[10].lyric == "我在夜裏跳舞"
    assert cues[21].lyric == "總有人與我同舞"
    assert cues[39].lyric == "我在夜裏跳舞"


def test_constant_offset_and_section_relative_times() -> None:
    profile, cues, alignment = _profile_cues()
    rows = sentence_windows(cues, alignment, profile.section_scheme)
    assert rows[0]["section"] == "主歌1"
    assert rows[0]["section_rel_start"] == 0.0
    assert rows[0]["his_start"] == round(9.0 + OFFSET, 2)

    chorus1 = rows[10]
    assert chorus1["i"] == 11
    assert chorus1["section"] == "副歌1"
    assert chorus1["mv_start"] == 52.33
    assert chorus1["his_start"] == round(52.33 + OFFSET, 2)
    assert chorus1["his_start"] == 57.93
    assert chorus1["section_rel_start"] == 0.0

    verse2 = rows[22]
    assert verse2["lyric"].startswith("將你溶解")
    assert verse2["section"] == "主歌2"
    assert verse2["mv_start"] == 113.35
    assert verse2["section_rel_start"] == 0.0

    chorus3 = rows[39]
    assert chorus3["i"] == 40
    assert chorus3["section"] == "副歌3"
    assert chorus3["mv_start"] == 177.12
    assert chorus3["his_start"] == round(177.12 + OFFSET, 2)
    assert chorus3["his_start"] == 182.72
    assert chorus3["section_rel_start"] == 0.0

    by_section = {row["section"] for row in rows}
    assert by_section == {"主歌1", "副歌1", "主歌2", "副歌2", "副歌3"}


def test_pause_is_not_a_second_offset_and_line_22_abstains() -> None:
    profile, cues, alignment = _profile_cues()
    assert alignment.his_vs_mv_sec == OFFSET
    line22 = cues[21]
    his0 = alignment.to_his(line22.mv_start)
    his1 = alignment.to_his(line22.mv_end)
    assert line22.mv_start == 90.93
    assert line22.mv_end == 113.35
    assert his0 == pytest.approx(90.93 + OFFSET)
    assert his1 == pytest.approx(113.35 + OFFSET)
    # Same lag after the pause: 主歌2 still uses +5.596s.
    verse2 = cues[22]
    assert alignment.to_his(verse2.mv_start) - verse2.mv_start == pytest.approx(OFFSET)

    n = 400
    times = np.linspace(his0, his1, n)
    rms = np.full(n, -70.0)
    voiced = np.zeros(n, dtype=bool)
    rows = analyze_sentences(
        cues=[line22],
        alignment=alignment,
        scheme=profile.section_scheme,
        lesson_notes=profile.lesson_notes,
        times_sec=times,
        rms_db=rms,
        voiced=voiced,
    )
    assert rows[0].judge == "skip"
    assert rows[0].pause_overlap_frac > 0.5
    assert "未能判斷" in rows[0].acoustic
    assert "停唱" in rows[0].acoustic


def test_sample_song_json_keeps_coarse_sections() -> None:
    song = (SONGS_DIR / "zai-ye-li-tiao-wu.json").read_text(encoding="utf-8")
    assert '"name": "主歌一"' in song
    assert '"name": "主歌二"' in song
    assert '"name": "副歌"' in song
    assert '"name": "主歌三"' in song
    assert "主歌1" not in song
    profile = default_zai_ye_li_profile()
    assert "唔會覆蓋" in profile.section_scheme.note


def test_lesson_notes_wording_and_dance_pins() -> None:
    profile, cues, alignment = _profile_cues()
    assert profile.lesson_notes.notes == (
        "第一個字儘量輕唱 （用彈唇去試下可唔可以sustain）",
        "mindful of 個線條感，要不斷撩d音，維持氣息",
        "每個字既尾音要慢慢放，not sharp cut， and 連音（eg跳舞）要連住氣息",
    )
    rows = analyze_sentences(
        cues=cues,
        alignment=alignment,
        scheme=profile.section_scheme,
        lesson_notes=profile.lesson_notes,
    )
    assert profile.lesson_notes.first_word in rows[0].lesson_pins
    dance = [row for row in rows if "跳舞" in row.lyric]
    assert len(dance) >= 2
    assert all(profile.lesson_notes.endings in row.lesson_pins for row in dance)
    eleven = next(row for row in rows if row.i == 11)
    forty = next(row for row in rows if row.i == 40)
    assert eleven.lyric == "我在夜裏跳舞"
    assert forty.lyric == "我在夜裏跳舞"
    assert eleven.his_start == 57.93
    assert forty.his_start == 182.72


def test_sharp_fade_threshold_and_onset() -> None:
    sr_hop = 0.01
    t0, t1 = 0.0, 2.0
    times = np.arange(t0, t1 + 0.2, sr_hop)
    db = np.full_like(times, -20.0)
    # Peak near the end, then drop 12 dB in 0.08s → 急收.
    peak_t = 1.85
    db[times >= peak_t] = -8.0
    db[times >= peak_t + 0.08] = -22.0
    fade = phrase_end_fade(times, db, t0, t1)
    assert fade is not None
    assert fade.fade_sec is not None
    assert fade.fade_sec < SHARP_FADE_SEC
    assert fade.sharp is True
    assert fade_label(fade.fade_sec) == "急收"

    slow = np.full_like(times, -12.0)
    slow[(times >= 1.5) & (times < 1.9)] = np.linspace(-8.0, -22.0, int(np.sum((times >= 1.5) & (times < 1.9))))
    slow[times >= 1.9] = -22.0
    fade_slow = phrase_end_fade(times, slow, t0, t1)
    assert fade_slow is not None and fade_slow.fade_sec is not None
    assert fade_slow.sharp is False
    assert fade_label(0.08) == "急收"
    assert fade_label(0.16) == "偏急"
    assert fade_label(0.30) == "慢慢放"

    loud_head = np.full_like(times, -20.0)
    loud_head[times < 0.25] = -8.0
    loud_head[(times >= 0.8) & (times < 1.4)] = -18.0
    onset = onset_softness(times, loud_head, t0, t1)
    assert onset is not None
    assert onset.head_minus_mid_db > 2

    voiced = times < 0.7
    voiced |= times > 1.2
    breaks = mid_phrase_breaks(times, voiced, t0, t1)
    assert breaks is not None
    assert breaks.count >= 1


def test_pitch_stats_never_become_a_verdict() -> None:
    profile, cues, alignment = _profile_cues()
    cue = cues[0]
    his0 = alignment.to_his(cue.mv_start)
    his1 = alignment.to_his(cue.mv_end)
    n = 80
    times = np.linspace(his0, his1, n)
    rms = np.full(n, -16.0)
    voiced = np.ones(n, dtype=bool)
    cents = np.full(n, -88.0)
    pitch = PitchTrack(
        times_sec=times,
        f0_hz=np.full(n, 220.0),
        voiced=voiced,
        cents_error=cents,
        tracker="test",
        hop_length=256,
    )
    rows = analyze_sentences(
        cues=[cue],
        alignment=alignment,
        scheme=profile.section_scheme,
        lesson_notes=profile.lesson_notes,
        times_sec=times,
        rms_db=rms,
        voiced=voiced,
        pitch=pitch,
        compute_pitch_stats=True,
    )
    assert rows[0].pitch_vs_reference is not None
    assert rows[0].pitch_vs_reference["median"] < -50
    assert rows[0].pitch_verdict is None
    markdown = render_markdown(
        title=profile.title,
        take_label="test",
        alignment=alignment,
        scheme=profile.section_scheme,
        lesson_notes=profile.lesson_notes,
        rows=rows,
    )
    for token in PITCH_VERDICT_FORBIDDEN:
        assert token not in rows[0].acoustic
    for token in ("偏低", "偏高", "跑調", "大致貼線", "out of tune"):
        assert token not in markdown
    assert "唔列入逐句結論" in markdown


def test_cli_requires_offset_unless_take_profile() -> None:
    assert main(["sentences", "windows"]) == 1
    assert main(["sentences", "windows", "--take", "1202"]) == 0
    assert main(["sentences", "windows", "--offset", "5.596"]) == 0


def test_cli_analyze_without_audio_emits_windows(tmp_path: Path) -> None:
    out_md = tmp_path / "out.md"
    out_json = tmp_path / "out.json"
    assert (
        main(
            [
                "sentences",
                "analyze",
                "--take",
                "1202",
                "--allow-missing-audio",
                "--format",
                "md",
                "--out-md",
                str(out_md),
                "--out-json",
                str(out_json),
            ]
        )
        == 0
    )
    text = out_md.read_text(encoding="utf-8")
    assert "第一個字儘量輕唱 （用彈唇去試下可唔可以sustain）" in text
    assert "總有人與我同舞" in text
    assert "未能判斷" in text
    for token in ("偏低", "偏高", "跑調"):
        assert token not in text
    payload = out_json.read_text(encoding="utf-8")
    assert "his_vs_mv_sec" in payload
    assert "5.596" in payload
