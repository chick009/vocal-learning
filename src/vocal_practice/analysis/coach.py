from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

DRILL_BY_TAG: dict[str, str] = {
    "breath_support": "2 分鐘彈唇（Lip Trill）練長音 sustain，保持腹部微外擴支撐到句尾",
    "breath_short": "提前半拍安靜吸氣，句頭微收音量留氣給最後兩個字",
    "throat_tension": "先做輕聲哼鳴（Hum / NG）搵到面罩共鳴，再以 70% 音量進入高音",
    "passaggio_break": "用滑音（Siren / Woo）輕柔跨過換聲區，唔好用大音量硬推",
    "pitch_flat": "長音尾段保持微笑抬高軟顎，想像音高微微向上托住",
    "pitch_sharp": "放鬆下巴同頸側肌肉，減低推氣壓力，先聽準參考音再出聲",
    "timing_drag": "開節拍器／伴奏拍手跟頭字起音，預備字頭提前 50ms 歸位",
    "timing_rush": "句頭慢半拍入，數清楚反拍再放聲，唔好搶住吞字",
    "dynamics_flat": "刻意做「弱起 → 句中飽滿 → 句尾漸弱」嘅三段線條對比",
    "diction": "每個字尾音慢慢放（>0.20s 淡出），唔好 sharp cut，連音保持母音流暢",
    "airy_closure": "用輕微「Gee / Mum」音階練習聲帶乾淨閉合，減少多餘漏氣",
    "spectral_harshness": "收細高音嘴型開口、保持口腔縱向空間，避免扁嘴扯高喉位",
}


@dataclass(frozen=True)
class CoachInsight:
    kind: str  # "true_progress" | "hidden_blind_spot" | "compensation_warning" | "focus_prescription"
    title_zh: str
    detail_zh: str
    evidence: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def cross_validate_take(
    take: dict[str, Any],
    *,
    previous_takes: list[dict[str, Any]] | None = None,
    sentence_report: dict[str, Any] | None = None,
    voice_quality: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Proposal §4.2 Subjective × Objective Cross-Validation + Smart Practice Prescription."""
    insights: list[CoachInsight] = []
    metrics = take.get("acoustic_metrics") or {}
    rpe = take.get("effort_rpe")
    passed = take.get("passed")
    markers = take.get("markers") or []
    marker_tags = {t for m in markers for t in (m.get("tags") or [])}

    in_tune = metrics.get("pitch_in_tune_pct")
    mean_abs_cents = metrics.get("mean_abs_cents_error")
    drift = metrics.get("sustain_pitch_drift_cents")
    ref_dyn_gap = metrics.get("ref_dynamic_gap_db")
    tension_windows = metrics.get("tension_flag_windows") or []
    has_harshness = any(w.get("reason") in ("spectral_harshness", "pitch_sag_and_spectral_harshness") for w in tension_windows)

    prev_rpes = [t.get("effort_rpe") for t in (previous_takes or []) if t.get("effort_rpe") is not None]
    prev_rpe = prev_rpes[-1] if prev_rpes else None

    # Sentence-level summary metrics if available
    ok_rows = [r for r in (sentence_report or {}).get("rows", []) if r.get("judge") == "ok"]
    sharp_rows = [r for r in ok_rows if (r.get("fade") or {}).get("sharp") is True]
    loud_head_rows = [r for r in ok_rows if ((r.get("onset") or {}).get("head_minus_mid_db") or 0.0) > 2.0]
    break_rows = [r for r in ok_rows if ((r.get("breaks") or {}).get("count") or 0) > 0]
    sharp_ratio = (len(sharp_rows) / len(ok_rows)) if ok_rows else None

    # 1. 真進步確認 (True Progress Confirmation)
    rpe_dropped = rpe is not None and prev_rpe is not None and (prev_rpe - rpe) >= 1
    pitch_solid = (mean_abs_cents is not None and mean_abs_cents <= 18.0) or (in_tune is not None and in_tune >= 80.0)
    if (rpe_dropped and (pitch_solid or passed is True)) or (rpe is not None and rpe <= 5 and pitch_solid and not has_harshness):
        detail_bits = []
        if rpe_dropped:
            detail_bits.append(f"RPE 由 {prev_rpe} 降至 {rpe}")
        elif rpe is not None:
            detail_bits.append(f"RPE 維持省力 ({rpe}/10)")
        if in_tune is not None:
            detail_bits.append(f"音準達標率 {in_tune:.1f}%")
        if mean_abs_cents is not None:
            detail_bits.append(f"平均音分偏差 {mean_abs_cents:.1f}¢")
        insights.append(
            CoachInsight(
                kind="true_progress",
                title_zh="真進步確認",
                detail_zh="主觀省力與客觀聲學一致向好（" + "，".join(detail_bits) + "），技術正在內化。",
                evidence={"rpe": rpe, "prev_rpe": prev_rpe, "pitch_in_tune_pct": in_tune, "mean_abs_cents_error": mean_abs_cents},
            )
        )

    # 2. 發聲代償預警 (Vocal Compensation Warning)
    high_rpe = rpe is not None and rpe >= 7
    if (high_rpe and (pitch_solid or passed is True)) or (has_harshness and (high_rpe or "throat_tension" in marker_tags)):
        reasons = []
        if high_rpe:
            reasons.append(f"RPE 偏高（{rpe}/10）")
        if has_harshness:
            reasons.append(f"偵測到 {len(tension_windows)} 段高頻擠卡／頻譜刺耳區間")
        if "throat_tension" in marker_tags:
            reasons.append("主觀標記有喉緊（throat_tension）")
        insights.append(
            CoachInsight(
                kind="compensation_warning",
                title_zh="發聲代償預警",
                detail_zh="即使音準或過關表現達標，但伴隨" + "、".join(reasons) + "，屬高風險硬頂狀態，建議先降壓鬆喉而非急住標綠。",
                evidence={"rpe": rpe, "tension_windows": len(tension_windows), "tags": sorted(marker_tags)},
            )
        )

    # 3. 隱性盲點揭露 (Hidden Blind Spot)
    blind_spots: list[str] = []
    if drift is not None and drift <= -20.0:
        blind_spots.append(f"長音尾段掉音 {drift:.1f}¢")
    if ref_dyn_gap is not None and ref_dyn_gap <= -3.5:
        blind_spots.append(f"動態跨度比原唱窄 {abs(ref_dyn_gap):.1f} dB")
    if sharp_ratio is not None and sharp_ratio >= 0.25:
        blind_spots.append(f"{len(sharp_rows)}/{len(ok_rows)} 句出現尾音急收（<0.12s）")
    if ok_rows and (len(loud_head_rows) / len(ok_rows)) >= 0.4:
        blind_spots.append(f"{len(loud_head_rows)}/{len(ok_rows)} 句句頭偏重（比句中重 >2 dB）")

    feels_easy = (rpe is not None and rpe <= 5) or (passed is True) or (rpe is None and not marker_tags)
    if blind_spots and feels_easy:
        insights.append(
            CoachInsight(
                kind="hidden_blind_spot",
                title_zh="隱性盲點揭露",
                detail_zh="體感上未算吃力，但客觀分析見到：" + "；".join(blind_spots) + "。建議列入下次練前 Focus。",
                evidence={
                    "sustain_pitch_drift_cents": drift,
                    "ref_dynamic_gap_db": ref_dyn_gap,
                    "sharp_fade_count": len(sharp_rows),
                    "loud_head_count": len(loud_head_rows),
                },
            )
        )
    elif blind_spots:
        insights.append(
            CoachInsight(
                kind="focus_prescription",
                title_zh="客觀重點卡點",
                detail_zh="今次分析最明顯嘅聲學卡點：" + "；".join(blind_spots) + "。",
                evidence={
                    "sustain_pitch_drift_cents": drift,
                    "ref_dynamic_gap_db": ref_dyn_gap,
                    "sharp_fade_count": len(sharp_rows),
                },
            )
        )

    # 4. Top 3 Drill Sentences from sentence report
    drill_sentences = rank_drill_sentences(ok_rows, limit=3)

    # 5. Concrete warm-up / technique drills based on tags + objective issues
    inferred_tags = set(marker_tags)
    if sharp_rows:
        inferred_tags.add("diction")
    if break_rows:
        inferred_tags.add("breath_support")
    if ref_dyn_gap is not None and ref_dyn_gap <= -3.5:
        inferred_tags.add("dynamics_flat")
    if drift is not None and drift <= -20.0:
        inferred_tags.add("pitch_flat")
    if has_harshness:
        inferred_tags.add("spectral_harshness")

    drills = [DRILL_BY_TAG[tag] for tag in sorted(inferred_tags) if tag in DRILL_BY_TAG][:4]
    if voice_quality and voice_quality.get("legato_continuity_score") is not None:
        legato = float(voice_quality["legato_continuity_score"])
        if legato < 65.0:
            insights.append(
                CoachInsight(
                    kind="focus_prescription",
                    title_zh="線條感／連貫度提示",
                    detail_zh=f"句內氣息線條連貫度偏低（{legato:.1f}/100），容易出現字與字斷開，建議用單母音連唱整個樂句再放返歌詞。",
                    evidence={"legato_continuity_score": legato},
                )
            )

    return {
        "insights": [item.as_dict() for item in insights],
        "top_drill_sentences": drill_sentences,
        "recommended_drills": drills,
        "inferred_tags": sorted(inferred_tags),
    }


def rank_drill_sentences(ok_rows: list[dict[str, Any]], *, limit: int = 3) -> list[dict[str, Any]]:
    """Pick the highest-leverage sentences to loop next session based on objective acoustics + lesson pins."""
    scored: list[tuple[float, dict[str, Any], list[str]]] = []
    for row in ok_rows:
        score = 0.0
        reasons: list[str] = []
        fade = row.get("fade") or {}
        onset = row.get("onset") or {}
        breaks = row.get("breaks") or {}
        pins = row.get("lesson_pins") or []
        ref_cmp = row.get("reference_comparison") or {}

        if fade.get("sharp") is True:
            score += 3.0
            reasons.append(f"尾音急收 ({fade.get('fade_sec', 0):.2f}s)")
        elif fade.get("fade_sec") is not None and fade["fade_sec"] < 0.20:
            score += 1.5
            reasons.append(f"尾音偏急 ({fade['fade_sec']:.2f}s)")

        head_delta = onset.get("head_minus_mid_db")
        if head_delta is not None and head_delta > 3.0:
            score += 2.0 + min(2.0, (head_delta - 3.0) * 0.25)
            reasons.append(f"句頭偏重 (+{head_delta:.1f} dB)")

        break_count = breaks.get("count") or 0
        if break_count > 0:
            score += 1.5 * min(break_count, 3)
            reasons.append(f"句中斷氣 {break_count} 處")

        pitch_err = ref_cmp.get("mean_abs_cents")
        if pitch_err is not None and pitch_err > 35.0:
            score += 2.0
            reasons.append(f"對原唱音分偏差 {pitch_err:.0f}¢")

        if pins:
            score += 1.5
            reasons.append("對應課堂心得")

        if score > 0:
            scored.append((score, row, reasons))

    scored.sort(key=lambda item: (-item[0], item[1].get("i", 0)))
    out: list[dict[str, Any]] = []
    for score, row, reasons in scored[:limit]:
        out.append(
            {
                "i": row.get("i"),
                "section": row.get("section"),
                "lyric": row.get("lyric"),
                "his_start": row.get("his_start"),
                "his_end": row.get("his_end"),
                "mv_start": row.get("mv_start"),
                "mv_end": row.get("mv_end"),
                "priority_score": round(score, 2),
                "reasons": reasons,
            }
        )
    return out


def build_pre_practice_brief(
    *,
    existing_focus: list[str],
    take: dict[str, Any],
    coach_result: dict[str, Any],
    sentence_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an honest, actionable pre_practice_brief combining user cues + latest computed evidence."""
    # Preserve user-authored cues (exclude previously auto-generated loop/drill cues so fresh feedback always appears)
    known_drills = set(DRILL_BY_TAG.values())
    user_cues: list[str] = []
    for item in existing_focus:
        if not item or item in user_cues:
            continue
        if item.startswith("重點 A-B Loop：") or item in known_drills:
            continue
        user_cues.append(item)

    fresh_cues: list[str] = []
    top_sents = coach_result.get("top_drill_sentences") or []
    if top_sents:
        sent_desc = "、".join(f"第{s['i']}句「{s['lyric']}」" for s in top_sents[:2])
        fresh_cues.append(f"重點 A-B Loop：{sent_desc}（{' / '.join(top_sents[0]['reasons'][:2])}）")

    for drill in (coach_result.get("recommended_drills") or [])[:2]:
        if drill not in fresh_cues:
            fresh_cues.append(drill)

    # Reserve room for fresh computed cues while keeping core user cues intact
    max_total = 5
    max_user = max(0, max_total - len(fresh_cues))
    focus: list[str] = []
    for item in user_cues[:max_user] + fresh_cues:
        if item not in focus:
            focus.append(item)

    metrics = take.get("acoustic_metrics") or {}
    recap_parts: list[str] = [f"{take.get('date')} ({take.get('id')}) 已入庫"]
    if take.get("effort_rpe") is not None:
        recap_parts.append(f"RPE {take['effort_rpe']}/10")
    if metrics.get("pitch_in_tune_pct") is not None:
        recap_parts.append(f"音準達標 {metrics['pitch_in_tune_pct']:.1f}%")
    if metrics.get("sustain_pitch_drift_cents") is not None:
        recap_parts.append(f"長音漂移 {metrics['sustain_pitch_drift_cents']:+.1f}¢")
    if metrics.get("dynamic_range_db") is not None:
        recap_parts.append(f"動態 {metrics['dynamic_range_db']:.1f} dB")
    if metrics.get("ref_dynamic_gap_db") is not None:
        recap_parts.append(f"對原唱動態差 {metrics['ref_dynamic_gap_db']:+.1f} dB")
    if sentence_report:
        ok_rows = [r for r in sentence_report.get("rows", []) if r.get("judge") == "ok"]
        sharp_n = sum(1 for r in ok_rows if (r.get("fade") or {}).get("sharp") is True)
        if ok_rows:
            recap_parts.append(f"逐句分析 {len(ok_rows)} 句（尾音急收 {sharp_n} 句）")

    insights = coach_result.get("insights") or []
    if insights:
        recap_parts.append(f"教練提示：{insights[0]['title_zh']}")

    return {
        "focus": focus[:max_total],
        "last_recap": "；".join(recap_parts) + "。",
    }
