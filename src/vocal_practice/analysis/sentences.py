from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from vocal_practice.analysis.captions import CaptionCue, parse_webvtt
from vocal_practice.analysis.loudness import frame_rms_db
from vocal_practice.analysis.pitch import PitchTrack, track_pitch
from vocal_practice.analysis.sentence_metrics import (
    LONG_CUE_SEC,
    LOW_VOICED_RATIO,
    PAUSE_SKIP_FRAC,
    WEAK_VOICED_RATIO,
    mid_phrase_breaks,
    onset_softness,
    overlap_frac,
    phrase_end_fade,
    voiced_ratio,
    window_cents_stats,
)
from vocal_practice.audio_checks import load_wav
from vocal_practice.paths import DATA_DIR, REPO_ROOT

PITCH_VERDICT_OMITTED = (
    "逐句音高中位多數偏負，但同全曲折叠後中位接近 0 唔一致；"
    "karaoke 檔名標 +6，對 MV／Live 人聲約差 −7 個半音。key 未定。"
    "逐句報告省略音高結論，亦唔好標成跑調／偏低／偏高。"
)
PITCH_VERDICT_FORBIDDEN = ("偏低", "偏高", "跑調", "大致貼線", "out of tune", "flat", "sharp")


@dataclass(frozen=True)
class Alignment:
    """Constant lag between the singer timeline and the MV/caption timeline.

    Positive ``his_vs_mv_sec`` means the recording is later than the MV.
    A pause on the singer timeline is a skip window, not a second offset.
    """

    his_vs_mv_sec: float
    pause_his_sec: tuple[float, float] | None = None
    pause_note: str | None = None

    def to_his(self, mv_sec: float) -> float:
        return mv_sec + self.his_vs_mv_sec

    def section_relative(self, mv_sec: float, section_start_mv: float) -> float:
        return self.to_his(mv_sec) - self.to_his(section_start_mv)


@dataclass(frozen=True)
class SectionScheme:
    starts_mv: dict[str, float]
    inferred: bool = True
    note: str = "段落標籤按歌詞結構／副歌重複推斷（inferred）"

    def label(self, mv_start: float) -> str:
        chosen: str | None = None
        for name, start in sorted(self.starts_mv.items(), key=lambda item: item[1]):
            if mv_start + 1e-9 >= start:
                chosen = name
        if chosen is None:
            first = min(self.starts_mv.items(), key=lambda item: item[1])
            return first[0]
        return chosen

    def start_of(self, name: str) -> float:
        return float(self.starts_mv[name])


@dataclass(frozen=True)
class LessonNotes:
    notes: tuple[str, str, str]
    dance_pin_substring: str = "跳舞"

    @property
    def first_word(self) -> str:
        return self.notes[0]

    @property
    def line_feel(self) -> str:
        return self.notes[1]

    @property
    def endings(self) -> str:
        return self.notes[2]


@dataclass(frozen=True)
class SentenceProfile:
    song_id: str
    title: str
    captions: Path
    skip_lyric_prefixes: tuple[str, ...]
    section_scheme: SectionScheme
    lesson_notes: LessonNotes
    pitch_policy: dict[str, Any]
    lyric_timing_source: str
    takes: dict[str, Any]

    def alignment_for_take(self, take_id: str) -> Alignment:
        take = self.takes.get(take_id)
        if not take:
            known = ", ".join(sorted(self.takes)) or "(none)"
            raise ValueError(f"Unknown take {take_id!r} in profile; known: {known}")
        pause = take.get("pause_his_sec")
        pause_pair = (float(pause[0]), float(pause[1])) if pause else None
        return Alignment(
            his_vs_mv_sec=float(take["his_vs_mv_sec"]),
            pause_his_sec=pause_pair,
            pause_note=take.get("pause_note"),
        )


def load_sentence_profile(path: Path) -> SentenceProfile:
    raw = json.loads(path.read_text(encoding="utf-8"))
    scheme = raw["section_scheme"]
    notes = tuple(raw["lesson_notes"])
    if len(notes) != 3:
        raise ValueError("lesson_notes must be exactly three strings")
    captions = Path(raw["captions"])
    if not captions.is_absolute():
        captions = REPO_ROOT / captions
    return SentenceProfile(
        song_id=raw["song_id"],
        title=raw["title"],
        captions=captions,
        skip_lyric_prefixes=tuple(raw.get("skip_lyric_prefixes") or ()),
        section_scheme=SectionScheme(
            starts_mv={k: float(v) for k, v in scheme["starts_mv"].items()},
            inferred=bool(scheme.get("inferred", True)),
            note=str(scheme.get("note", "")),
        ),
        lesson_notes=LessonNotes(
            notes=(notes[0], notes[1], notes[2]),
            dance_pin_substring=str(raw.get("dance_pin_substring") or "跳舞"),
        ),
        pitch_policy=dict(raw.get("pitch_policy") or {}),
        lyric_timing_source=str(raw.get("lyric_timing_source") or ""),
        takes=dict(raw.get("takes") or {}),
    )


def default_zai_ye_li_profile() -> SentenceProfile:
    return load_sentence_profile(DATA_DIR / "lyrics" / "zai-ye-li-tiao-wu.sentence-profile.json")


@dataclass
class SentenceRow:
    i: int
    lyric: str
    section: str
    section_inferred: bool
    mv_start: float
    mv_end: float
    his_start: float
    his_end: float
    section_rel_start: float
    section_rel_end: float
    voiced_ratio: float | None
    pause_overlap_frac: float
    onset: dict[str, Any] | None
    fade: dict[str, Any] | None
    breaks: dict[str, Any] | None
    pitch_vs_reference: dict[str, Any] | None
    pitch_verdict: None
    pitch_verdict_omitted_reason: str
    acoustic: str
    judge: str
    timing_confidence: str
    lesson_pins: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def _timing_confidence(mv_start: float, mv_end: float) -> str:
    duration = mv_end - mv_start
    if duration < 8:
        return "high"
    if duration < LONG_CUE_SEC:
        return "medium"
    return "low_long_cue"


def sentence_windows(
    cues: list[CaptionCue],
    alignment: Alignment,
    scheme: SectionScheme,
) -> list[dict[str, Any]]:
    """MV / singer / section-relative times with inferred lyric-structure labels."""
    rows = []
    for index, cue in enumerate(cues, start=1):
        section = scheme.label(cue.mv_start)
        sec0 = scheme.start_of(section)
        his0 = alignment.to_his(cue.mv_start)
        his1 = alignment.to_his(cue.mv_end)
        rows.append(
            {
                "i": index,
                "lyric": cue.lyric,
                "section": section,
                "section_inferred": scheme.inferred,
                "mv_start": _round(cue.mv_start),
                "mv_end": _round(cue.mv_end),
                "his_start": _round(his0),
                "his_end": _round(his1),
                "section_rel_start": _round(alignment.section_relative(cue.mv_start, sec0)),
                "section_rel_end": _round(alignment.section_relative(cue.mv_end, sec0)),
                "pause_overlap_frac": _round(overlap_frac(his0, his1, alignment.pause_his_sec), 3),
                "timing_confidence": _timing_confidence(cue.mv_start, cue.mv_end),
            }
        )
    return rows


def _voiced_from_rms(rms_db: np.ndarray, floor: float = -55.0) -> np.ndarray:
    return np.isfinite(rms_db) & (rms_db > floor)


def _skip_reason(
    pause_frac: float,
    vr: float,
    timing_confidence: str,
    pause_his: tuple[float, float] | None,
) -> str | None:
    long_cue = timing_confidence == "low_long_cue"
    if pause_frac > PAUSE_SKIP_FRAC or (long_cue and vr < WEAK_VOICED_RATIO * 2):
        if pause_his is not None and pause_frac > 0:
            lo, hi = pause_his
            return (
                f"未能判斷：字幕跨間奏，而且同你大約 {lo:.0f}–{hi:.0f} 秒停唱重疊，人聲好少。"
            )
        return "未能判斷（停唱／人聲好少）"
    if vr < LOW_VOICED_RATIO:
        return "未能判斷（停唱／人聲好少）"
    if vr < WEAK_VOICED_RATIO:
        return "未能判斷（有聲比例太低）"
    return None


def _pin_lessons(lyric: str, index: int, notes: LessonNotes) -> list[str]:
    pins: list[str] = []
    if index == 1:
        pins.append(notes.first_word)
    if notes.dance_pin_substring in lyric:
        pins.append(notes.endings)
    return pins


def analyze_sentences(
    *,
    cues: list[CaptionCue],
    alignment: Alignment,
    scheme: SectionScheme,
    lesson_notes: LessonNotes,
    times_sec: np.ndarray | None = None,
    rms_db: np.ndarray | None = None,
    voiced: np.ndarray | None = None,
    pitch: PitchTrack | None = None,
    compute_pitch_stats: bool = False,
) -> list[SentenceRow]:
    windows = sentence_windows(cues, alignment, scheme)
    has_audio = times_sec is not None and rms_db is not None
    rows: list[SentenceRow] = []
    for window, cue in zip(windows, cues, strict=True):
        his0 = alignment.to_his(cue.mv_start)
        his1 = alignment.to_his(cue.mv_end)
        pause_frac = float(window["pause_overlap_frac"])
        vr: float | None = None
        onset_dict = None
        fade_dict = None
        breaks_dict = None
        pitch_stats = None
        parts: list[str] = []
        judge = "skip"

        if has_audio:
            assert times_sec is not None and rms_db is not None
            voiced_mask = voiced if voiced is not None else _voiced_from_rms(rms_db)
            vr = voiced_ratio(times_sec, voiced_mask, his0, his1)
            skip = _skip_reason(pause_frac, vr, window["timing_confidence"], alignment.pause_his_sec)
            onset = onset_softness(times_sec, rms_db, his0, his1)
            fade = phrase_end_fade(times_sec, rms_db, his0, his1)
            breaks = mid_phrase_breaks(times_sec, voiced_mask, his0, his1)
            if onset is not None:
                onset_dict = {
                    "head_minus_mid_db": onset.head_minus_mid_db,
                    "head_db": onset.head_db,
                    "mid_db": onset.mid_db,
                }
            if fade is not None:
                fade_dict = {
                    "fade_sec": fade.fade_sec,
                    "sharp": fade.sharp,
                    "peak_db": fade.peak_db,
                    "drop_db": fade.drop_db,
                    "note": fade.note,
                }
            if breaks is not None:
                breaks_dict = {"count": breaks.count, "gaps": [list(g) for g in breaks.gaps]}
            if compute_pitch_stats and pitch is not None:
                pitch_stats = window_cents_stats(pitch.times_sec, pitch.cents_error, his0, his1)
            if skip:
                parts = [skip]
                judge = "skip"
            else:
                judge = "ok"
                if onset is not None:
                    parts.append(onset.summary_zh())
                else:
                    parts.append("句頭：未能判斷")
                if fade is not None:
                    parts.append(fade.summary_zh())
                else:
                    parts.append("尾音：未能判斷")
                if breaks is not None:
                    parts.append(breaks.summary_zh())
                else:
                    parts.append("句中：未能判斷")
        else:
            parts = ["未能判斷：未附錄音，只輸出時間窗"]
            judge = "skip"

        acoustic = "；".join(parts) if judge == "ok" else parts[0]
        if any(token in acoustic for token in PITCH_VERDICT_FORBIDDEN):
            raise RuntimeError("pitch verdict leaked into sentence acoustic summary")

        rows.append(
            SentenceRow(
                i=window["i"],
                lyric=window["lyric"],
                section=window["section"],
                section_inferred=window["section_inferred"],
                mv_start=window["mv_start"],
                mv_end=window["mv_end"],
                his_start=window["his_start"],
                his_end=window["his_end"],
                section_rel_start=window["section_rel_start"],
                section_rel_end=window["section_rel_end"],
                voiced_ratio=None if vr is None else _round(vr, 3),
                pause_overlap_frac=pause_frac,
                onset=onset_dict,
                fade=fade_dict,
                breaks=breaks_dict,
                pitch_vs_reference=pitch_stats,
                pitch_verdict=None,
                pitch_verdict_omitted_reason=PITCH_VERDICT_OMITTED,
                acoustic=acoustic,
                judge=judge,
                timing_confidence=window["timing_confidence"],
                lesson_pins=_pin_lessons(window["lyric"], window["i"], lesson_notes),
            )
        )
    return rows


def render_markdown(
    *,
    title: str,
    take_label: str | None,
    alignment: Alignment,
    scheme: SectionScheme,
    lesson_notes: LessonNotes,
    rows: list[SentenceRow],
    extra_caveats: list[str] | None = None,
) -> str:
    lines: list[str] = []
    heading = f"# {title}逐句報告"
    if take_label:
        heading += f"（{take_label}）"
    lines.append(heading + "\n")
    lines.append(
        "歌詞時間來自官方動態歌詞 MV 嘅繁中字幕。段落係按歌詞結構推斷。"
        f"你嘅時間軸比 MV 遲 {alignment.his_vs_mv_sec:.2f} 秒。"
        "段內秒由該段開頭 0.0 秒計。\n"
    )
    lines.append(
        "呢份只寫每句嘅時間、句頭輕重、尾音同句中斷。"
        "逐句音高中位多數偏負，但同之前全曲折叠後中位接近 0 唔一致，key 亦未定，所以唔列入逐句結論。\n"
    )
    if alignment.pause_note:
        lines.append(f"{alignment.pause_note}\n")
    lines.append(f"{scheme.note}\n")
    for caveat in extra_caveats or []:
        lines.append(f"- {caveat}\n")

    lines.append("\n## 心得（2026-11-28）\n")
    for index, note in enumerate(lesson_notes.notes, start=1):
        lines.append(f"{index}. {note}\n")

    current_section = None
    for row in rows:
        if row.section != current_section:
            current_section = row.section
            lines.append(f"\n## {current_section}\n")
        lines.append(f"\n### {row.i}. {row.lyric}\n")
        lines.append(
            f"- 時間：MV {row.mv_start:.1f}–{row.mv_end:.1f} 秒；"
            f"你 {row.his_start:.1f}–{row.his_end:.1f} 秒；"
            f"段內 {row.section_rel_start:.1f}–{row.section_rel_end:.1f} 秒\n"
        )
        if row.judge != "ok":
            lines.append(f"- {row.acoustic}\n")
        else:
            for part in row.acoustic.split("；"):
                lines.append(f"- {part}\n")
        for pin in row.lesson_pins:
            lines.append(f"- 對應心得：{pin}\n")
    lines.append("\n\\*段落為推斷。段內秒＝該段開頭為 0.0s（用你嘅時間軸）。\n")
    return "".join(lines)


def _envelope_from_wav(path: Path) -> tuple[np.ndarray, np.ndarray, PitchTrack]:
    wav = load_wav(path)
    track = track_pitch(wav.samples, wav.sample_rate, prefer_crepe=False)
    hop = track.hop_length or 256
    times, rms = frame_rms_db(wav.samples, wav.sample_rate, hop_length=hop)
    return times, rms, track


def run_sentence_analysis(
    *,
    vtt_path: Path,
    alignment: Alignment,
    profile: SentenceProfile,
    audio_path: Path | None = None,
    compute_pitch_stats: bool = False,
    take_label: str | None = None,
) -> dict[str, Any]:
    cues = parse_webvtt(vtt_path, skip_lyric_prefixes=profile.skip_lyric_prefixes)
    times = rms = voiced = None
    pitch = None
    if audio_path is not None:
        times, rms, pitch = _envelope_from_wav(audio_path)
        if len(pitch.voiced) == len(times):
            voiced = np.asarray(pitch.voiced[: len(times)], dtype=bool)
        else:
            voiced = _voiced_from_rms(rms)
    rows = analyze_sentences(
        cues=cues,
        alignment=alignment,
        scheme=profile.section_scheme,
        lesson_notes=profile.lesson_notes,
        times_sec=times,
        rms_db=rms,
        voiced=voiced,
        pitch=pitch,
        compute_pitch_stats=compute_pitch_stats,
    )
    report = {
        "song": profile.title,
        "song_id": profile.song_id,
        "take": take_label,
        "lyric_timing_source": profile.lyric_timing_source,
        "alignment": {
            "his_vs_mv_sec": alignment.his_vs_mv_sec,
            "note": "正數＝同一句喺你錄音較遲；全首用固定偏移。停唱唔會加第二個偏移。",
            "pause_his_sec": list(alignment.pause_his_sec) if alignment.pause_his_sec else None,
            "pause_note": alignment.pause_note,
        },
        "section_starts_mv": profile.section_scheme.starts_mv,
        "section_note": profile.section_scheme.note,
        "section_scheme_id": "lyric_structure_inferred",
        "does_not_replace_song_json_sections": True,
        "lesson_notes": list(profile.lesson_notes.notes),
        "pitch_policy": profile.pitch_policy,
        "rows": [row.as_dict() for row in rows],
        "caveats": [
            PITCH_VERDICT_OMITTED,
            "尾音急收門檻 fade_sec < 0.12s；以逐句淡出秒數為準。",
            alignment.pause_note or "停唱窗係 skip，唔係第二個 lag。",
        ],
    }
    report["markdown"] = render_markdown(
        title=profile.title,
        take_label=take_label,
        alignment=alignment,
        scheme=profile.section_scheme,
        lesson_notes=profile.lesson_notes,
        rows=rows,
    )
    return report
