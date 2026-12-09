from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

# Named thresholds (algorithm knobs, not take-specific lags).
SHARP_FADE_SEC = 0.12
RUSHED_FADE_SEC = 0.20
FADE_DROP_DB = 10.0
HEAD_WINDOW_SEC = 0.30
HEAD_WINDOW_FRAC = 0.20
MID_START_FRAC = 0.40
MID_END_FRAC = 0.70
ONSET_NEAR_DB = 2.0
BREAK_MIN_SEC = 0.25
BREAK_SPAN = (0.20, 0.85)
PAUSE_SKIP_FRAC = 0.50
LOW_VOICED_RATIO = 0.08
WEAK_VOICED_RATIO = 0.15
LONG_CUE_SEC = 15.0
FADE_LOOKBACK_SEC = 0.80
FADE_PAD_SEC = 0.15


@dataclass(frozen=True)
class OnsetSoftness:
    head_minus_mid_db: float
    head_db: float
    mid_db: float

    def summary_zh(self) -> str:
        delta = self.head_minus_mid_db
        if delta < -ONSET_NEAR_DB:
            return f"句頭：比句中輕 {abs(delta):.1f} dB"
        if delta > ONSET_NEAR_DB:
            return f"句頭：比句中重 {delta:.1f} dB"
        return f"句頭：同句中接近（{delta:+.1f} dB）"


@dataclass(frozen=True)
class PhraseEndFade:
    fade_sec: float | None
    sharp: bool | None
    peak_db: float
    drop_db: float
    note: str | None

    def summary_zh(self) -> str:
        if self.fade_sec is None:
            return self.note or "尾音：未能判斷"
        tag = fade_label(self.fade_sec)
        return f"尾音：淡出約 {self.fade_sec:.2f} 秒（{tag}）"


@dataclass(frozen=True)
class MidPhraseBreaks:
    gaps: tuple[tuple[float, float], ...]

    @property
    def count(self) -> int:
        return len(self.gaps)

    def summary_zh(self) -> str:
        if self.count:
            return f"句中明顯斷約 {self.count} 處"
        return "句中未見明顯長斷"


def fade_label(fade_sec: float) -> str:
    if fade_sec < SHARP_FADE_SEC:
        return "急收"
    if fade_sec < RUSHED_FADE_SEC:
        return "偏急"
    return "慢慢放"


def overlap_frac(start: float, end: float, window: tuple[float, float] | None) -> float:
    if window is None or end <= start:
        return 0.0
    overlap = max(0.0, min(end, window[1]) - max(start, window[0]))
    return float(overlap / (end - start))


def voiced_ratio(times: np.ndarray, voiced: np.ndarray, t0: float, t1: float) -> float:
    mask = (times >= t0) & (times < t1)
    if not np.any(mask):
        return 0.0
    return float(np.mean(voiced[mask]))


def onset_softness(times: np.ndarray, db: np.ndarray, t0: float, t1: float) -> OnsetSoftness | None:
    mask = (times >= t0) & (times < t1) & np.isfinite(db)
    if int(np.sum(mask)) < 10:
        return None
    duration = t1 - t0
    if duration < 0.5:
        return None
    tt = times[mask]
    yy = db[mask]
    head_end = t0 + min(HEAD_WINDOW_SEC, duration * HEAD_WINDOW_FRAC)
    head = (tt >= t0) & (tt < head_end)
    mid = (tt >= t0 + duration * MID_START_FRAC) & (tt < t0 + duration * MID_END_FRAC)
    if int(np.sum(head)) < 3 or int(np.sum(mid)) < 3:
        return None
    head_db = float(np.nanmedian(yy[head]))
    mid_db = float(np.nanmedian(yy[mid]))
    return OnsetSoftness(head_minus_mid_db=head_db - mid_db, head_db=head_db, mid_db=mid_db)


def phrase_end_fade(times: np.ndarray, db: np.ndarray, t0: float, t1: float) -> PhraseEndFade | None:
    t_lo = max(t0, t1 - FADE_LOOKBACK_SEC)
    t_hi = min(t1 + FADE_PAD_SEC, float(times[-1]) if len(times) else t1)
    mask = (times >= t_lo) & (times <= t_hi) & np.isfinite(db)
    if int(np.sum(mask)) < 8:
        return None
    tt = times[mask]
    yy = db[mask]
    peak_i = int(np.nanargmax(yy))
    peak = float(yy[peak_i])
    drop = float(peak - np.nanmin(yy[peak_i:]))
    thr = peak - FADE_DROP_DB
    after = yy[peak_i:]
    ta = tt[peak_i:]
    below = np.where(after <= thr)[0]
    if len(below) == 0:
        return PhraseEndFade(
            fade_sec=None,
            sharp=None,
            peak_db=peak,
            drop_db=drop,
            note=f"尾段只跌約{drop:.1f}dB，未夠{FADE_DROP_DB:.0f}dB",
        )
    fade = float(ta[below[0]] - ta[0])
    return PhraseEndFade(
        fade_sec=fade,
        sharp=fade < SHARP_FADE_SEC,
        peak_db=peak,
        drop_db=drop,
        note=None,
    )


def mid_phrase_breaks(
    times: np.ndarray,
    voiced: np.ndarray,
    t0: float,
    t1: float,
) -> MidPhraseBreaks | None:
    mask = (times >= t0) & (times < t1)
    if int(np.sum(mask)) < 10:
        return None
    tt = times[mask]
    vv = voiced[mask]
    mid = (tt >= t0 + BREAK_SPAN[0] * (t1 - t0)) & (tt <= t0 + BREAK_SPAN[1] * (t1 - t0))
    if not np.any(mid):
        return MidPhraseBreaks(gaps=())
    tt_m = tt[mid]
    vv_m = vv[mid]
    gaps: list[tuple[float, float]] = []
    start: float | None = None
    for t_i, is_voiced in zip(tt_m, vv_m, strict=True):
        if (not is_voiced) and start is None:
            start = float(t_i)
        elif is_voiced and start is not None:
            if float(t_i) - start >= BREAK_MIN_SEC:
                gaps.append((start, float(t_i)))
            start = None
    if start is not None and float(tt_m[-1]) - start >= BREAK_MIN_SEC:
        gaps.append((start, float(tt_m[-1])))
    return MidPhraseBreaks(gaps=tuple(gaps))


def window_cents_stats(times: np.ndarray, cents: np.ndarray, t0: float, t1: float) -> dict[str, Any] | None:
    mask = (times >= t0) & (times < t1) & np.isfinite(cents)
    if int(np.sum(mask)) < 5:
        return None
    values = cents[mask]
    return {
        "n": int(np.sum(mask)),
        "median": float(np.nanmedian(values)),
        "mean_abs": float(np.nanmean(np.abs(values))),
        "pct_le_50": float(100.0 * np.mean(np.abs(values) <= 50)),
        "pct_le_100": float(100.0 * np.mean(np.abs(values) <= 100)),
    }
