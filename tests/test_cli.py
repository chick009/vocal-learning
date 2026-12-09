from vocal_practice.cli import main
from vocal_practice.paths import SONGS_DIR


def test_filename_validate_exit_codes() -> None:
    assert main(["filename", "validate", "zai-ye-li-tiao-wu_chorus_20261128_t01.m4a"]) == 0
    assert main(["filename", "validate", "not-a-take.wav"]) == 1


def test_song_validate_sample_library() -> None:
    assert (SONGS_DIR / "zai-ye-li-tiao-wu.json").is_file()
    assert main(["song", "validate", str(SONGS_DIR / "zai-ye-li-tiao-wu.json")]) == 0
