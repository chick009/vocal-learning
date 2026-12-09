from pathlib import Path

import pytest

from vocal_practice.filenames import (
    FilenameError,
    build_filename,
    parse_filename,
    validate_filename,
)


def test_valid_filename_roundtrip() -> None:
    name = "zai-ye-li-tiao-wu_chorus_20261128_t01.m4a"
    parsed = validate_filename(name)
    assert parsed.song_id == "zai-ye-li-tiao-wu"
    assert parsed.section == "chorus"
    assert parsed.section_id == "sec_chorus"
    assert parsed.iso_date == "2026-11-28"
    assert parsed.take_id == "t01"
    assert parsed.filename == name
    assert parsed.curves_filename() == "zai-ye-li-tiao-wu_chorus_20261128_t01_curves.json"


def test_rejects_underscore_in_song_id() -> None:
    with pytest.raises(FilenameError):
        parse_filename("song_001_bridge_20261209_t03.m4a")


def test_normalize_from_messy_inputs() -> None:
    parsed = build_filename("Zai Ye Li Tiao Wu", "sec_Chorus", "2026-11-28", "1", "WAV")
    assert parsed.filename == "zai-ye-li-tiao-wu_chorus_20261128_t01.wav"


def test_validate_accepts_path() -> None:
    parsed = validate_filename(str(Path("recordings") / "fixture-a4-drift_sustain_20261209_t01.wav"))
    assert parsed.ext == "wav"
