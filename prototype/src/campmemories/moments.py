"""Candidate moments: raw features per window (stored once in the catalog), then scoring
across the whole pool.

Scores are percentile ranks computed over the pool being cut, *within each camera*, so a dull
file's best moment no longer scores 1.0, and a GoPro isn't judged on a mirrorless camera's
sharpness or loudness.
"""

from __future__ import annotations

import numpy as np

from .config import Config


def rank(values: np.ndarray) -> np.ndarray:
    """Percentile rank 0..1 (ties averaged)."""
    n = len(values)
    if n == 0:
        return values.astype(float)
    if n == 1:
        return np.array([0.5])
    order = values.argsort(kind="stable")
    r = np.empty(n)
    r[order] = np.arange(n)
    _, inv, counts = np.unique(values, return_inverse=True, return_counts=True)
    r = (np.bincount(inv, weights=r) / counts)[inv]
    return r / (n - 1)


def windows(shots: list[tuple[float, float]], cfg: Config) -> list[tuple[float, float, int]]:
    """Candidate windows: whole short shots, and overlapping windows inside long takes."""
    out = []
    for idx, (s, e) in enumerate(shots):
        if e - s <= cfg.window_s + cfg.window_hop_s:
            out.append((s, e, idx))
            continue
        t = s
        while t + cfg.window_s <= e:
            out.append((t, t + cfg.window_s, idx))
            t += cfg.window_hop_s
        if out[-1][1] < e - 0.5:
            out.append((e - cfg.window_s, e, idx))
    return out


def _stat(t: np.ndarray, v: np.ndarray, a: float, b: float, how: str) -> float:
    m = (t >= a) & (t < b)
    if not m.any():
        # very short window between samples: use the nearest sample
        if len(t) == 0:
            return 0.0
        return float(v[np.abs(t - (a + b) / 2).argmin()])
    seg = v[m]
    if how == "p75":  # a short burst of action should count
        return float(np.percentile(seg, 75))
    if how == "median":
        return float(np.median(seg))
    return float(seg.mean())


def window_rows(
    shots: list[tuple[float, float]], visual: dict, audio: dict, cues: list[dict],
    desc: np.ndarray, cfg: Config,
) -> list[dict]:
    """Raw, comparable-across-clips features for every candidate window in one clip."""
    vt, at = np.asarray(visual["t"]), np.asarray(audio["t"])
    mo, sh, lu = (np.asarray(visual[k]) for k in ("motion", "sharp", "luma"))
    hi = np.asarray(visual.get("luma_hi", visual["luma"]))
    lo, on = np.asarray(audio["rms_db"]), np.asarray(audio["onset"])
    dt = np.asarray(visual.get("desc_t", []))
    rows = []
    for a, b, idx in windows(shots, cfg):
        luma = _stat(vt, lu, a, b, "median")
        # "Dark" means nothing in frame is lit (lens cap, pocket). A dark frame with a fire, candles
        # or string lights in it has bright highlights and is kept: those are some of camp's best shots.
        highlights = _stat(vt, hi, a, b, "median")
        cull = "dark" if highlights < cfg.dark_luma else "blown out" if luma > cfg.blown_luma else None
        d = None
        if len(dt):
            d = desc[int(np.abs(dt - (a + b) / 2).argmin())]
        rows.append({
            "start": round(a, 3), "end": round(b, 3), "shot": idx,
            "motion": _stat(vt, mo, a, b, "p75"), "sharp": _stat(vt, sh, a, b, "mean"),
            "loud": _stat(at, lo, a, b, "p75"), "onset": _stat(at, on, a, b, "p75"),
            "luma": luma, "cull": cull, "cue": None, "cue_text": None, "desc": d,
        })

    # Spoken cues usually come just after the action they describe. Within this clip, the
    # strongest-looking window in the look-back gets the cue; each window keeps its strongest cue.
    if rows and cues:
        quick = (0.4 * rank(np.array([r["motion"] for r in rows]))
                 + 0.35 * rank(np.array([r["loud"] for r in rows]))
                 + 0.25 * rank(np.array([r["sharp"] for r in rows])))
        best: dict[int, tuple[float, dict]] = {}
        for c in cues:
            idxs = [i for i, r in enumerate(rows)
                    if r["cull"] is None and c["start"] - cfg.cue_lookback_s <= r["end"] <= c["end"] + 1.0]
            if not idxs:
                continue
            i = max(idxs, key=lambda i: (quick[i], rows[i]["end"]))
            boost = cfg.cue_boost.get(c["cue"], 0.0)
            if boost > best.get(i, (0.0, None))[0]:
                best[i] = (boost, c)
        for i, (_, c) in best.items():
            rows[i]["cue"], rows[i]["cue_text"] = c["cue"], c["text"]
    return rows


def pool_scores(rows: list[dict], cfg: Config) -> list[dict]:
    """Score every row against the whole pool, ranking within each camera.
    Adds dark, motion_r, audio_r, sharp_r and score; drops culled rows and blurry daylight rows."""
    live = [r for r in rows if r.get("cull") is None]
    if not live:
        return []
    cams = np.array([r["camera"] for r in live])
    mo = np.array([r["motion"] for r in live], dtype=float)
    sh = np.array([r["sharp"] for r in live], dtype=float)
    lo = np.array([r["loud"] for r in live], dtype=float)
    on = np.array([r["onset"] for r in live], dtype=float)
    # Dark footage is ranked against dark footage from the same camera: firelight and candles read as
    # soft and still next to daylight, which would bury the night's best shots.
    dark = np.array([r["luma"] < cfg.night_luma for r in live])
    groups = np.array([f"{c}|{d}" for c, d in zip(cams, dark)])
    mo_r, sh_r, au_r = np.zeros(len(live)), np.zeros(len(live)), np.zeros(len(live))
    for g in np.unique(groups):
        m = groups == g
        mo_r[m] = rank(mo[m])
        sh_r[m] = rank(sh[m])
        au_r[m] = rank(0.6 * rank(lo[m]) + 0.4 * rank(on[m]))
    out = []
    for r, m_, a_, s_, d in zip(live, mo_r, au_r, sh_r, dark):
        if s_ < cfg.blur_floor and not d and r.get("cue") != "bookmark":
            continue
        score = cfg.w_motion * m_ + cfg.w_audio * a_ + cfg.w_sharp * s_ + cfg.cue_boost.get(r.get("cue") or "", 0.0)
        out.append({**r, "dark": bool(d), "motion_r": float(m_), "audio_r": float(a_), "sharp_r": float(s_), "score": float(score)})
    return out


def best_subclip(start: float, end: float, visual: dict, audio: dict, length: float) -> tuple[float, float]:
    """Inside a candidate window, choose the `length`-second stretch with the most action."""
    if end - start <= length:
        return start, end
    vt = np.asarray(visual["t"])
    mo = np.asarray(visual["motion"])
    at = np.asarray(audio["t"])
    lo = np.asarray(audio["rms_db"])
    best, best_t = -np.inf, start
    t = start
    while t + length <= end + 1e-6:
        vm = (vt >= t) & (vt < t + length)
        am = (at >= t) & (at < t + length)
        v = mo[vm].mean() / (mo.mean() + 1e-6) if vm.any() else 0
        a = (lo[am].mean() - lo.mean()) / (lo.std() + 1e-6) if am.any() else 0
        s = v + 0.5 * a
        if s > best:
            best, best_t = s, t
        t += 0.25
    return round(best_t, 3), round(best_t + length, 3)
