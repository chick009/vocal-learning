from copy import deepcopy

from vocal_practice.paths import SONGS_DIR
from vocal_practice.schema_validate import (
    assert_schema_matches_taxonomy,
    validate_song_document,
    validate_song_file,
)


def test_taxonomy_and_schema_share_the_same_tags() -> None:
    assert_schema_matches_taxonomy()


def test_sample_songs_validate() -> None:
    files = list(SONGS_DIR.glob("*.json"))
    assert files
    for path in files:
        _document, errors = validate_song_file(path)
        assert errors == [], path


def test_unknown_tag_is_rejected() -> None:
    document, errors = validate_song_file(SONGS_DIR / "zai-ye-li-tiao-wu.json")
    assert errors == []
    mutated = deepcopy(document)
    mutated["sections"][0]["takes"][0]["markers"][0]["tags"] = ["pitch_low"]
    found = validate_song_document(mutated)
    assert any("pitch_low" in item or "is not one of" in item for item in found)


def test_filename_must_match_song_section_take() -> None:
    document, _errors = validate_song_file(SONGS_DIR / "zai-ye-li-tiao-wu.json")
    mutated = deepcopy(document)
    mutated["sections"][2]["takes"][0]["audio_file"] = "zai-ye-li-tiao-wu_verse1_20261128_t01.m4a"
    found = validate_song_document(mutated)
    assert any("section" in item for item in found)
