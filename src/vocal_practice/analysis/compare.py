from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def compare_sentence_reports(report_a: dict[str, Any], report_b: dict[str, Any]) -> dict[str, Any]:
    """Compare two sentence-level analysis JSON reports (A = earlier/baseline, B = newer take)."""
    rows_a = {r["i"]: r for r in report_a.get("rows", [])}
    rows_b = {r["i"]: r for r in report_b.get("rows", [])}
    common_ids = sorted(set(rows_a) & set(rows_b))

    improved_fade: list[dict[str, Any]] = []
    regressed_fade: list[dict[str, Any]] = []
    improved_onset: list[dict[str, Any]] = []
    still_needs_work: list[dict[str, Any]] = []

    sharp_a = sharp_b = 0
    breaks_a = breaks_b = 0
    loud_head_a = loud_head_b = 0
    ok_both = 0

    per_sentence: list[dict[str, Any]] = []
    for idx in common_ids:
        ra = rows_a[idx]
        rb = rows_b[idx]
        if ra.get("judge") != "ok" or rb.get("judge") != "ok":
            continue
        ok_both += 1

        fa = ra.get("fade") or {}
        fb = rb.get("fade") or {}
        oa = ra.get("onset") or {}
        ob = rb.get("onset") or {}
        ba = (ra.get("breaks") or {}).get("count") or 0
        bb = (rb.get("breaks") or {}).get("count") or 0

        is_sharp_a = fa.get("sharp") is True
        is_sharp_b = fb.get("sharp") is True
        sharp_a += int(is_sharp_a)
        sharp_b += int(is_sharp_b)
        breaks_a += int(ba)
        breaks_b += int(bb)

        head_a = oa.get("head_minus_mid_db")
        head_b = ob.get("head_minus_mid_db")
        if head_a is not None and head_a > 2.0:
            loud_head_a += 1
        if head_b is not None and head_b > 2.0:
            loud_head_b += 1

        fade_delta = None
        if fa.get("fade_sec") is not None and fb.get("fade_sec") is not None:
            fade_delta = round(float(fb["fade_sec"] - fa["fade_sec"]), 3)
        head_delta = None
        if head_a is not None and head_b is not None:
            head_delta = round(float(head_b - head_a), 2)

        entry = {
            "i": idx,
            "section": rb.get("section"),
            "lyric": rb.get("lyric"),
            "fade_a_sec": fa.get("fade_sec"),
            "fade_b_sec": fb.get("fade_sec"),
            "fade_delta_sec": fade_delta,
            "sharp_a": is_sharp_a,
            "sharp_b": is_sharp_b,
            "head_a_db": head_a,
            "head_b_db": head_b,
            "head_delta_db": head_delta,
            "breaks_a": ba,
            "breaks_b": bb,
        }
        per_sentence.append(entry)

        if is_sharp_a and not is_sharp_b:
            improved_fade.append(entry)
        elif (not is_sharp_a) and is_sharp_b:
            regressed_fade.append(entry)
        if head_delta is not None and head_delta <= -2.0 and (head_a or 0) > 2.0:
            improved_onset.append(entry)
        if is_sharp_b or bb > 0 or (head_b is not None and head_b > 4.0):
            still_needs_work.append(entry)

    summary = {
        "take_a": report_a.get("take") or "Take A",
        "take_b": report_b.get("take") or "Take B",
        "comparable_sentences": ok_both,
        "sharp_fade_a": sharp_a,
        "sharp_fade_b": sharp_b,
        "sharp_fade_delta": sharp_b - sharp_a,
        "loud_head_a": loud_head_a,
        "loud_head_b": loud_head_b,
        "loud_head_delta": loud_head_b - loud_head_a,
        "total_breaks_a": breaks_a,
        "total_breaks_b": breaks_b,
        "total_breaks_delta": breaks_b - breaks_a,
    }
    return {
        "summary": summary,
        "improved_fade": improved_fade,
        "regressed_fade": regressed_fade,
        "improved_onset": improved_onset,
        "still_needs_work": still_needs_work[:8],
        "rows": per_sentence,
        "markdown": render_comparison_markdown(summary, improved_fade, regressed_fade, improved_onset, still_needs_work),
    }


def render_comparison_markdown(
    summary: dict[str, Any],
    improved_fade: list[dict[str, Any]],
    regressed_fade: list[dict[str, Any]],
    improved_onset: list[dict[str, Any]],
    still_needs_work: list[dict[str, Any]],
) -> str:
    lines = [
        f"# 跨 Take 進步對比：{summary['take_a']} → {summary['take_b']}\n",
        f"- 可對比句子：{summary['comparable_sentences']} 句\n",
        f"- 尾音急收（<0.12s）：{summary['sharp_fade_a']} 句 → {summary['sharp_fade_b']} 句（{summary['sharp_fade_delta']:+d}）\n",
        f"- 句頭偏重（>+2 dB）：{summary['loud_head_a']} 句 → {summary['loud_head_b']} 句（{summary['loud_head_delta']:+d}）\n",
        f"- 句中斷氣總次數：{summary['total_breaks_a']} → {summary['total_breaks_b']}（{summary['total_breaks_delta']:+d}）\n",
    ]
    if improved_fade:
        lines.append("\n## 尾音明顯改善（急收 → 慢慢放）\n")
        for item in improved_fade[:6]:
            lines.append(
                f"- 第 {item['i']} 句「{item['lyric']}」：{item['fade_a_sec']}s → {item['fade_b_sec']}s\n"
            )
    if improved_onset:
        lines.append("\n## 句頭輕唱改善\n")
        for item in improved_onset[:6]:
            lines.append(
                f"- 第 {item['i']} 句「{item['lyric']}」：{item['head_a_db']:+.1f} dB → {item['head_b_db']:+.1f} dB\n"
            )
    if regressed_fade:
        lines.append("\n## 需留意回退（變回急收）\n")
        for item in regressed_fade[:6]:
            lines.append(
                f"- 第 {item['i']} 句「{item['lyric']}」：{item['fade_a_sec']}s → {item['fade_b_sec']}s\n"
            )
    if still_needs_work:
        lines.append("\n## 下次重點再練\n")
        for item in still_needs_work[:5]:
            reasons = []
            if item["sharp_b"]:
                reasons.append("尾音急收")
            if item["breaks_b"]:
                reasons.append(f"句中斷 {item['breaks_b']} 處")
            if item["head_b_db"] is not None and item["head_b_db"] > 4.0:
                reasons.append(f"句頭偏重 ({item['head_b_db']:+.1f} dB)")
            lines.append(f"- 第 {item['i']} 句「{item['lyric']}」：{'、'.join(reasons)}\n")
    return "".join(lines)


def compare_song_takes(song_doc: dict[str, Any], take_a_id: str, take_b_id: str, section_id: str | None = None) -> dict[str, Any]:
    """Compare two takes inside a UI-Ready song JSON document."""
    found_a = found_b = None
    sec_name = None
    for sec in song_doc.get("sections", []):
        if section_id and sec.get("id") != section_id and sec.get("name") != section_id:
            continue
        for take in sec.get("takes", []):
            if take.get("id") == take_a_id and found_a is None:
                found_a = take
                sec_name = sec.get("name")
            if take.get("id") == take_b_id and found_b is None:
                found_b = take
    if not found_a or not found_b:
        raise ValueError(f"Could not find both takes {take_a_id!r} and {take_b_id!r} in song JSON")

    ma = found_a.get("acoustic_metrics") or {}
    mb = found_b.get("acoustic_metrics") or {}

    def _delta(key: str) -> float | None:
        va, vb = ma.get(key), mb.get(key)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            return round(float(vb - va), 2)
        return None

    rpe_a, rpe_b = found_a.get("effort_rpe"), found_b.get("effort_rpe")
    rpe_delta = (rpe_b - rpe_a) if isinstance(rpe_a, int) and isinstance(rpe_b, int) else None

    deltas = {
        "effort_rpe_delta": rpe_delta,
        "pitch_in_tune_pct_delta": _delta("pitch_in_tune_pct"),
        "mean_abs_cents_error_delta": _delta("mean_abs_cents_error"),
        "sustain_pitch_drift_cents_delta": _delta("sustain_pitch_drift_cents"),
        "dynamic_range_db_delta": _delta("dynamic_range_db"),
        "ref_dynamic_gap_db_delta": _delta("ref_dynamic_gap_db"),
    }
    return {
        "song": (song_doc.get("song") or {}).get("title"),
        "section": sec_name,
        "take_a": {"id": take_a_id, "date": found_a.get("date"), "effort_rpe": rpe_a, "passed": found_a.get("passed")},
        "take_b": {"id": take_b_id, "date": found_b.get("date"), "effort_rpe": rpe_b, "passed": found_b.get("passed")},
        "deltas": deltas,
    }


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
