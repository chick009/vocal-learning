from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from vocal_practice.analysis.alignment import (
    detect_long_pauses,
    estimate_offset_sec,
    estimate_section_offsets_sec,
)
from vocal_practice.analysis.captions import CaptionCue, parse_webvtt
from vocal_practice.analysis.coach import rank_drill_sentences
from vocal_practice.analysis.loudness import frame_rms_db
from vocal_practice.analysis.pitch import PitchTrack, yin_f0_hz
from vocal_practice.analysis.reference import ReferenceComparison, compare_against_reference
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
from vocal_practice.analysis.separation import separate_vocals
from vocal_practice.analysis.voice_quality import compute_legato_detail
from vocal_practice.audio_io import load_audio
from vocal_practice.paths import DATA_DIR, LOCAL_CACHE_DIR, REPO_ROOT, STEMS_DIR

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
            dance_pin_substring=str(raw["dance_pin_substring"]) if "dance_pin_substring" in raw else "",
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
    legato_score: float | None = None
    legato_detail: dict[str, Any] | None = None
    reference_comparison: dict[str, Any] | None = None
    live_comparison: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TrackEnvelope:
    label: str
    path: str
    stem_method: str
    times_sec: np.ndarray
    rms_db: np.ndarray
    voiced: np.ndarray
    section_offsets_vs_mv: dict[str, float]
    global_offset_vs_mv: float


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
    if notes.dance_pin_substring and notes.dance_pin_substring in lyric:
        pins.append(notes.endings)
    return pins


def _track_sentence_metrics(
    env: TrackEnvelope,
    section: str,
    mv_start: float,
    mv_end: float,
    his_legato: float | None,
) -> dict[str, Any]:
    off = float(env.section_offsets_vs_mv.get(section, env.global_offset_vs_mv))
    t0 = mv_start + off
    t1 = mv_end + off
    onset = onset_softness(env.times_sec, env.rms_db, t0, t1)
    fade = phrase_end_fade(env.times_sec, env.rms_db, t0, t1)
    mask = (env.times_sec >= t0) & (env.times_sec < t1)
    leg = compute_legato_detail(env.times_sec[mask], env.rms_db[mask], env.voiced[mask]) if int(np.sum(mask)) >= 12 else None
    leg_score = leg.score if leg else None
    delta = round(float(his_legato - leg_score), 1) if (his_legato is not None and leg_score is not None) else None
    return {
        "track_start": round(t0, 2),
        "track_end": round(t1, 2),
        "offset_vs_mv_sec": round(off, 3),
        "head_minus_mid_db": round(onset.head_minus_mid_db, 2) if onset else None,
        "fade_sec": round(fade.fade_sec, 3) if (fade and fade.fade_sec is not None) else None,
        "fade_sharp": fade.sharp if fade else None,
        "legato_score": leg_score,
        "dip_depth_db": leg.dip_depth_db if leg else None,
        "you_minus_track_legato": delta,
    }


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
    ref_comparison: ReferenceComparison | None = None,
    mv_envelope: TrackEnvelope | None = None,
    live_envelope: TrackEnvelope | None = None,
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
        legato_val: float | None = None
        legato_det_dict: dict[str, Any] | None = None
        ref_cmp_dict: dict[str, Any] | None = None
        live_cmp_dict: dict[str, Any] | None = None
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
            win_mask = (times_sec >= his0) & (times_sec < his1)
            if int(np.sum(win_mask)) >= 12:
                leg_det = compute_legato_detail(
                    times_sec[win_mask],
                    rms_db[win_mask],
                    voiced_mask[win_mask],
                )
                if leg_det is not None:
                    legato_val = leg_det.score
                    legato_det_dict = leg_det.as_dict()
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
            if ref_comparison is not None or mv_envelope is not None:
                mv_stats = (
                    _track_sentence_metrics(mv_envelope, window["section"], cue.mv_start, cue.mv_end, legato_val)
                    if mv_envelope is not None
                    else {}
                )
                ref_cents_stats = None
                if ref_comparison is not None:
                    ref_cents_stats = window_cents_stats(
                        times_sec[: len(ref_comparison.cents_vs_ref)],
                        ref_comparison.cents_vs_ref,
                        his0,
                        his1,
                    )
                    if not mv_stats:
                        ref_rms = ref_comparison.aligned_ref_rms_db
                        ref_onset = onset_softness(times_sec[: len(ref_rms)], ref_rms, his0, his1)
                        ref_fade = phrase_end_fade(times_sec[: len(ref_rms)], ref_rms, his0, his1)
                        mv_stats = {
                            "head_minus_mid_db": round(ref_onset.head_minus_mid_db, 2) if ref_onset else None,
                            "fade_sec": round(ref_fade.fade_sec, 3) if (ref_fade and ref_fade.fade_sec is not None) else None,
                            "legato_score": None,
                            "dip_depth_db": None,
                            "you_minus_track_legato": None,
                        }
                ref_cmp_dict = {
                    "transposition_semitones": ref_comparison.transposition.semitones_int if ref_comparison else None,
                    "transposition_confidence": ref_comparison.transposition.confidence if ref_comparison else None,
                    "ref_head_minus_mid_db": mv_stats.get("head_minus_mid_db"),
                    "ref_fade_sec": mv_stats.get("fade_sec"),
                    "ref_legato_score": mv_stats.get("legato_score"),
                    "ref_dip_depth_db": mv_stats.get("dip_depth_db"),
                    "you_minus_mv_legato": mv_stats.get("you_minus_track_legato"),
                    "median_cents_vs_ref": round(ref_cents_stats["median"], 1) if ref_cents_stats else None,
                    "mean_abs_cents": round(ref_cents_stats["mean_abs"], 1) if ref_cents_stats else None,
                    "pct_le_50": round(ref_cents_stats["pct_le_50"], 1) if ref_cents_stats else None,
                    "matched_frames": ref_cents_stats["n"] if ref_cents_stats else 0,
                }
            if live_envelope is not None:
                live_cmp_dict = _track_sentence_metrics(
                    live_envelope,
                    window["section"],
                    cue.mv_start,
                    cue.mv_end,
                    legato_val,
                )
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
                    fade_str = fade.summary_zh()
                    ref_fades = []
                    if ref_cmp_dict and ref_cmp_dict.get("ref_fade_sec") is not None:
                        ref_fades.append(f"MV {ref_cmp_dict['ref_fade_sec']:.2f}s")
                    if live_cmp_dict and live_cmp_dict.get("fade_sec") is not None:
                        ref_fades.append(f"Live {live_cmp_dict['fade_sec']:.2f}s")
                    if ref_fades:
                        fade_str += f"（對照：{' / '.join(ref_fades)}）"
                    parts.append(fade_str)
                else:
                    parts.append("尾音：未能判斷")
                if breaks is not None:
                    parts.append(breaks.summary_zh())
                else:
                    parts.append("句中：未能判斷")
                if legato_val is not None:
                    dip_txt = f"，低谷 {legato_det_dict['dip_depth_db']:.1f} dB" if legato_det_dict else ""
                    leg_str = f"線條連貫：{legato_val:.0f}/100（V2{dip_txt}）"
                    cmp_bits = []
                    if ref_cmp_dict and ref_cmp_dict.get("ref_legato_score") is not None:
                        d_mv = ref_cmp_dict["you_minus_mv_legato"]
                        cmp_bits.append(f"MV {ref_cmp_dict['ref_legato_score']:.0f} ({d_mv:+.0f})")
                    if live_cmp_dict and live_cmp_dict.get("legato_score") is not None:
                        d_lv = live_cmp_dict["you_minus_track_legato"]
                        cmp_bits.append(f"Live {live_cmp_dict['legato_score']:.0f} ({d_lv:+.0f})")
                    if cmp_bits:
                        leg_str += "｜對照 " + " / ".join(cmp_bits)
                    parts.append(leg_str)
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
                legato_score=legato_val,
                legato_detail=legato_det_dict,
                reference_comparison=ref_cmp_dict,
                live_comparison=live_cmp_dict,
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
    pitch_policy_reason: str | None = None,
) -> str:
    lines: list[str] = []
    heading = f"# {title}逐句報告"
    if take_label:
        heading += f"（{take_label}）"
    lines.append(heading + "\n")
    lag = alignment.his_vs_mv_sec
    lag_desc = (
        f"你嘅時間軸比 MV 遲 {lag:.2f} 秒。"
        if lag > 0
        else f"你嘅時間軸比 MV 早 {abs(lag):.2f} 秒。"
        if lag < 0
        else "你嘅時間軸同 MV 同步（0.00 秒）。"
    )
    lines.append(
        "歌詞時間來自官方動態歌詞 MV 嘅字幕。段落係按歌詞結構推斷。"
        f"{lag_desc}"
        "段內秒由該段開頭 0.0 秒計。\n"
    )
    if pitch_policy_reason and not any(tok in pitch_policy_reason for tok in PITCH_VERDICT_FORBIDDEN):
        pitch_note = f"呢份只寫每句嘅時間、句頭輕重、尾音同句中斷。{pitch_policy_reason}（唔列入逐句結論）。\n"
    else:
        pitch_note = "呢份只寫每句嘅時間、句頭輕重、尾音同句中斷。未確認原唱移調前，音高統計唔列入逐句結論。\n"
    lines.append(pitch_note)
    if alignment.pause_note:
        lines.append(f"{alignment.pause_note}\n")
    lines.append(f"{scheme.note}\n")
    for caveat in extra_caveats or []:
        lines.append(f"- {caveat}\n")

    lines.append("\n## 課堂心得\n")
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


def _envelope_from_audio(path: Path, *, sample_rate: int = 22050) -> tuple[np.ndarray, int, np.ndarray, np.ndarray, PitchTrack]:
    wav = load_audio(path, sample_rate=sample_rate, cache_dir=LOCAL_CACHE_DIR)
    hop = 256
    frame_len = 1024 if wav.sample_rate <= 24000 else 2048
    track = yin_f0_hz(wav.samples, wav.sample_rate, frame_length=frame_len, hop_length=hop)
    times, rms = frame_rms_db(wav.samples, wav.sample_rate, hop_length=hop, frame_length=frame_len)
    return wav.samples, wav.sample_rate, times, rms, track


def _build_track_envelope(
    audio_path: Path,
    *,
    label: str,
    enable_demucs: bool = False,
    section_offsets_vs_mv: dict[str, float] | None = None,
    global_offset_vs_mv: float = 0.0,
) -> tuple[TrackEnvelope, np.ndarray, int]:
    sep = separate_vocals(
        audio_path,
        enable_demucs=enable_demucs,
        allow_fallback=True,
        sample_rate=22050,
        stems_dir=STEMS_DIR,
        cache_dir=LOCAL_CACHE_DIR,
    )
    wav = sep.audio
    hop = 256
    frame_len = 1024 if wav.sample_rate <= 24000 else 2048
    track = yin_f0_hz(wav.samples, wav.sample_rate, frame_length=frame_len, hop_length=hop)
    times, rms = frame_rms_db(wav.samples, wav.sample_rate, hop_length=hop, frame_length=frame_len)
    n = min(len(times), len(track.voiced))
    env = TrackEnvelope(
        label=label,
        path=str(audio_path),
        stem_method=sep.method,
        times_sec=times[:n],
        rms_db=rms[:n],
        voiced=np.asarray(track.voiced[:n], dtype=bool),
        section_offsets_vs_mv=dict(section_offsets_vs_mv or {}),
        global_offset_vs_mv=float(global_offset_vs_mv),
    )
    return env, wav.samples, wav.sample_rate


def _mv_envelope_from_comparison(ref_comparison: ReferenceComparison) -> TrackEnvelope | None:
    if (
        ref_comparison.ref_times_sec is None
        or ref_comparison.ref_rms_db is None
        or ref_comparison.ref_voiced is None
    ):
        return None
    return TrackEnvelope(
        label="mv",
        path=ref_comparison.reference_path,
        stem_method=ref_comparison.stem_method,
        times_sec=ref_comparison.ref_times_sec,
        rms_db=ref_comparison.ref_rms_db,
        voiced=ref_comparison.ref_voiced,
        section_offsets_vs_mv={},
        global_offset_vs_mv=0.0,
    )


def run_sentence_analysis(
    *,
    vtt_path: Path,
    alignment: Alignment | None,
    profile: SentenceProfile,
    audio_path: Path | None = None,
    compute_pitch_stats: bool = False,
    take_label: str | None = None,
    ref_audio_path: Path | None = None,
    live_audio_path: Path | None = None,
    auto_align: bool = False,
    auto_pause: bool = False,
    enable_demucs: bool = False,
    transpose_semitones: float | None = None,
    precomputed_runtime: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cues = parse_webvtt(vtt_path, skip_lyric_prefixes=profile.skip_lyric_prefixes)
    times = rms = voiced = None
    pitch = None
    his_samples = None
    his_sr = None
    auto_align_info = None
    detected_pauses: list[tuple[float, float]] = []
    ref_comparison: ReferenceComparison | None = None
    mv_envelope: TrackEnvelope | None = None
    live_envelope: TrackEnvelope | None = None
    live_alignment_info: dict[str, Any] | None = None

    if audio_path is not None:
        if precomputed_runtime and precomputed_runtime.get("pitch_track") is not None:
            his_samples = precomputed_runtime["samples"]
            his_sr = int(precomputed_runtime["sample_rate"])
            times = precomputed_runtime["times_sec"]
            rms = precomputed_runtime["rms_db"]
            voiced = np.asarray(precomputed_runtime["voiced"], dtype=bool)
            pitch = precomputed_runtime["pitch_track"]
            ref_comparison = precomputed_runtime.get("ref_comparison")
        else:
            his_samples, his_sr, times, rms, pitch = _envelope_from_audio(audio_path)
            n = min(len(times), len(pitch.voiced))
            times = times[:n]
            rms = rms[:n]
            voiced = np.asarray(pitch.voiced[:n], dtype=bool)

        mv_samples_raw = None
        mv_sr_raw = None
        need_mv_raw = ref_audio_path is not None and (auto_align or live_audio_path is not None)
        if need_mv_raw and ref_audio_path is not None:
            ref_raw = load_audio(ref_audio_path, sample_rate=his_sr, cache_dir=LOCAL_CACHE_DIR)
            mv_samples_raw = ref_raw.samples
            mv_sr_raw = ref_raw.sample_rate

        if auto_align and mv_samples_raw is not None and mv_sr_raw is not None:
            est = estimate_offset_sec(his_samples, his_sr, mv_samples_raw, mv_sr_raw)
            auto_align_info = est.as_dict()
            existing_pause = alignment.pause_his_sec if alignment else None
            existing_note = alignment.pause_note if alignment else None
            alignment = Alignment(
                his_vs_mv_sec=est.his_vs_ref_sec,
                pause_his_sec=existing_pause,
                pause_note=existing_note,
            )

        if auto_pause:
            detected_pauses = detect_long_pauses(times, voiced)
            if detected_pauses and alignment is not None and alignment.pause_his_sec is None:
                p0, p1 = detected_pauses[0]
                alignment = Alignment(
                    his_vs_mv_sec=alignment.his_vs_mv_sec,
                    pause_his_sec=(p0, p1),
                    pause_note=f"自動偵測停唱窗：{p0:.1f}–{p1:.1f}s（skip，不加第二個偏移）",
                )

        if alignment is None:
            raise ValueError("Alignment offset is required unless --auto-align and --ref-audio are provided.")

        if ref_audio_path is not None:
            if ref_comparison is None:
                ref_comparison = compare_against_reference(
                    his_samples=his_samples,
                    his_sr=his_sr,
                    his_track=pitch,
                    his_rms_db=rms,
                    ref_audio_path=ref_audio_path,
                    offset_sec=alignment.his_vs_mv_sec,
                    enable_demucs=enable_demucs,
                    prefer_crepe=False,
                    transpose_semitones=transpose_semitones,
                    cache_dir=LOCAL_CACHE_DIR,
                    stems_dir=STEMS_DIR,
                )
            mv_envelope = _mv_envelope_from_comparison(ref_comparison)
            if mv_envelope is None:
                mv_envelope, _, _ = _build_track_envelope(
                    ref_audio_path,
                    label="mv",
                    enable_demucs=enable_demucs,
                    section_offsets_vs_mv={},
                    global_offset_vs_mv=0.0,
                )

        if live_audio_path is not None:
            live_raw = load_audio(live_audio_path, sample_rate=his_sr, cache_dir=LOCAL_CACHE_DIR)
            if mv_samples_raw is not None and mv_sr_raw is not None:
                live_global, live_sec_offsets = estimate_section_offsets_sec(
                    live_raw.samples,
                    live_raw.sample_rate,
                    mv_samples_raw,
                    mv_sr_raw,
                    profile.section_scheme.starts_mv,
                )
                global_live_off = live_global.his_vs_ref_sec
            else:
                # Align Live against singer timeline, then add singer's MV offset
                live_vs_his = estimate_offset_sec(live_raw.samples, live_raw.sample_rate, his_samples, his_sr)
                live_vs_mv_val = round(live_vs_his.his_vs_ref_sec + alignment.his_vs_mv_sec, 3)
                live_global = live_vs_his
                live_sec_offsets = {k: live_vs_mv_val for k in profile.section_scheme.starts_mv}
                global_live_off = live_vs_mv_val
            live_envelope, _, _ = _build_track_envelope(
                live_audio_path,
                label="live",
                enable_demucs=enable_demucs,
                section_offsets_vs_mv=live_sec_offsets,
                global_offset_vs_mv=global_live_off,
            )
            live_alignment_info = {
                "live_path": str(live_audio_path),
                "stem_method": live_envelope.stem_method,
                "global_offset_vs_mv_sec": live_envelope.global_offset_vs_mv,
                "section_offsets_vs_mv_sec": live_sec_offsets,
                "alignment_confidence": live_global.confidence,
                "peak_zscore": live_global.peak_zscore,
            }

    if alignment is None:
        raise ValueError("Alignment offset is required.")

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
        ref_comparison=ref_comparison,
        mv_envelope=mv_envelope,
        live_envelope=live_envelope,
    )
    row_dicts = [row.as_dict() for row in rows]
    ok_rows = [r for r in row_dicts if r["judge"] == "ok"]
    top_drills = rank_drill_sentences(ok_rows, limit=3)

    # Compute aggregate legato summary across ok rows (You vs MV vs Live)
    you_legs = [r["legato_score"] for r in ok_rows if r.get("legato_score") is not None]
    mv_legs = [
        r["reference_comparison"]["ref_legato_score"]
        for r in ok_rows
        if (r.get("reference_comparison") or {}).get("ref_legato_score") is not None
    ]
    live_legs = [
        r["live_comparison"]["legato_score"]
        for r in ok_rows
        if (r.get("live_comparison") or {}).get("legato_score") is not None
    ]
    legato_summary = {
        "version": "v2_calibrated",
        "you_median": round(float(np.median(you_legs)), 1) if you_legs else None,
        "mv_median": round(float(np.median(mv_legs)), 1) if mv_legs else None,
        "live_median": round(float(np.median(live_legs)), 1) if live_legs else None,
        "you_minus_mv_median": round(float(np.median(you_legs) - np.median(mv_legs)), 1)
        if (you_legs and mv_legs)
        else None,
        "you_minus_live_median": round(float(np.median(you_legs) - np.median(live_legs)), 1)
        if (you_legs and live_legs)
        else None,
    }

    pitch_policy_reason = str((profile.pitch_policy or {}).get("reason") or "") or None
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
            "auto_align": auto_align_info,
            "detected_pauses": [list(p) for p in detected_pauses] if detected_pauses else None,
        },
        "reference_summary": ref_comparison.summary_dict() if ref_comparison else None,
        "live_summary": live_alignment_info,
        "legato_summary": legato_summary,
        "top_drill_sentences": top_drills,
        "section_starts_mv": profile.section_scheme.starts_mv,
        "section_note": profile.section_scheme.note,
        "section_scheme_id": "lyric_structure_inferred",
        "does_not_replace_song_json_sections": True,
        "lesson_notes": list(profile.lesson_notes.notes),
        "pitch_policy": profile.pitch_policy,
        "rows": row_dicts,
        "caveats": [
            pitch_policy_reason or PITCH_VERDICT_OMITTED,
            "尾音急收門檻 fade_sec < 0.12s；以逐句淡出秒數為準。",
            alignment.pause_note or "停唱窗係 skip，唔係第二個 lag。",
        ],
    }
    extra_caveats: list[str] = []
    if legato_summary["you_median"] is not None:
        bits = [f"你中位 {legato_summary['you_median']:.1f}/100"]
        if legato_summary["mv_median"] is not None:
            bits.append(f"MV {legato_summary['mv_median']:.1f} ({legato_summary['you_minus_mv_median']:+.1f})")
        if legato_summary["live_median"] is not None:
            bits.append(f"Live {legato_summary['live_median']:.1f} ({legato_summary['you_minus_live_median']:+.1f})")
        extra_caveats.append("V2 線條連貫度總覽（100ms 平滑包絡＋字間低谷深度＋≥0.18s 真斷氣）：" + "｜".join(bits))
    if live_alignment_info:
        sec_txt = "、".join(f"{k} {v:+.2f}s" for k, v in live_alignment_info["section_offsets_vs_mv_sec"].items())
        extra_caveats.append(f"Live 分段對齊（相對 MV）：{sec_txt}")

    report["markdown"] = render_markdown(
        title=profile.title,
        take_label=take_label,
        alignment=alignment,
        scheme=profile.section_scheme,
        lesson_notes=profile.lesson_notes,
        rows=rows,
        extra_caveats=extra_caveats,
        pitch_policy_reason=pitch_policy_reason,
    )
    return report
