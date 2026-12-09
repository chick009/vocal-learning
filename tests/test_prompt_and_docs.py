from vocal_practice.paths import REPO_ROOT
from vocal_practice.taxonomy import tag_ids


REQUIRED_TAGS = {
    "breath_support",
    "throat_tension",
    "passaggio_break",
    "pitch_flat",
    "pitch_sharp",
    "timing_drag",
    "dynamics_flat",
    "diction",
}


def test_prompt_locks_controlled_tags() -> None:
    prompt = (REPO_ROOT / "docs" / "grok-bot-system-prompt.md").read_text(encoding="utf-8")
    for tag in tag_ids():
        assert tag in prompt
    for tag in REQUIRED_TAGS:
        assert tag in prompt
    assert "raw_text" in prompt
    assert "{song_id}_{section}_{YYYYMMDD}_{take_id}.{ext}" in prompt
    assert "0.0s" in prompt
    assert "唔好估" in prompt or "不可以發明" in prompt


def test_johnny_notes_kept_verbatim() -> None:
    song = (REPO_ROOT / "data" / "songs" / "zai-ye-li-tiao-wu.json").read_text(encoding="utf-8")
    assert "第一個字儘量輕唱（用彈唇去試下可唔可以sustain）" in song
    assert "mindful of 個線條感，要不斷撩d音，維持氣息" in song
    assert "每個字既尾音要慢慢放，not sharp cut， and 連音（eg跳舞）要連住氣息" in song
    assert "sample_data" in song
    assert "no_audio_attached" in song
