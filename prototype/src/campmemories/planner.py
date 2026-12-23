"""Edit planners. Every planner returns the same EDL shape, so a local LLM or a cloud model can
replace the heuristic planner later without touching the renderer.

EDL (edl.json), version 2: many sources per edit.
{
  "version": 2, "planner": "pool-heuristic-v1", "target_length": 60, "length": 60.2,
  "output": {"width": 3840, "height": 2160, "fps_num": 30000, "fps_den": 1001},
  "sources": {"<fp>": {"path": ..., "name": ..., "day": ..., "camera": ..., "probe": {...}, "crop": {...}}},
  "clips": [{"fp": "<fp>", "src_in": 12.5, "src_out": 15.5, "score": 0.81, "reason": "..."}]
}
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Callable

import numpy as np

from .config import Config
from .embed import DIM
from .moments import best_subclip

EDL_VERSION = 2


def _clip_length(score: float, cfg: Config) -> float:
    # Stronger moments get more screen time
    return cfg.clip_min_s + (cfg.clip_max_s - cfg.clip_min_s) * min(1.0, max(0.0, score))


def _reason(m: dict) -> str:
    parts = [f"motion {m['motion_r']:.2f}", f"audio {m['audio_r']:.2f}", f"sharp {m['sharp_r']:.2f}"]
    if m.get("cue"):
        parts.append(f'cue "{m["cue"]}": {m["cue_text"]}')
    return ", ".join(parts)


def _overlaps(a: float, b: float, ranges: list[tuple[float, float]], pad: float = 0.0) -> bool:
    return any(a < rb + pad and b > ra - pad for ra, rb in ranges)


def _same_scene(a: dict, b: dict, same_day: bool, strict: bool, cfg: Config) -> bool:
    x, y = a.get("desc"), b.get("desc")
    if x is None or y is None or len(x) != len(y):
        return False
    if len(x) != DIM:
        limit = cfg.dup_sim
    elif not same_day:
        limit = cfg.scene_sim_other_day
    else:
        limit = cfg.scene_sim if strict else cfg.scene_sim_relaxed
    return float(np.dot(x.astype(np.float32), y.astype(np.float32))) >= limit


def plan_pool(
    scored: list[dict],
    clips: dict[str, dict],
    target: float,
    cfg: Config,
    features: Callable[[str], tuple[dict, dict]],
    used: list[tuple[str, float, float]] | None = None,
    slots: list[float] | None = None,
    drone_cap_s: float | None = None,
    arrange: Callable[[list[dict]], list[dict]] | None = None,
    pace: float = 1.0,
) -> tuple[list[dict], dict]:
    """Pick moments from the whole pool. Returns (edl clips in capture order, stats for the report).
    With `slots` (seconds per clip, from the music) it picks one moment per slot; the nth pick in
    capture order fills the nth slot, so every pick must be able to fill the longest one.
    `drone_cap_s` caps the seconds taken from clips flagged as drone footage (clip["drone"]), in every pass.
    Moments marked m["_must"] (the brief's first and last) are tried before anything else, and `arrange`
    reorders the capture-ordered picks (e.g. to open and close on them) before music slots are filled.
    `pace` scales the shots' lengths (the brief's pace: above 1 slower, below 1 faster); music sets its own.
    Moments marked m["_pick"] (Claude's plan, cloud.py) go in first, in that order, under the same rules (drone
    limit, near-duplicates, spacing within a file; not the per-day and per-clip caps, which are Claude's call);
    the usual passes then fill any gap. The each-day and night passes are left to Claude then."""
    slot_max = max(slots) if slots else 0.0
    if slots:
        target = sum(slots)
    pool_s = sum(c["duration"] for c in clips.values()) or 1.0
    target = min(target, pool_s)
    expected = max(1.0, target / ((cfg.clip_min_s + cfg.clip_max_s) / 2 * pace)) if not slots else len(slots)
    shortest = max(1.0, cfg.clip_min_s * min(1.0, pace))

    used_by_fp: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for fp, a, b in used or []:
        used_by_fp[fp].append((a, b))
    fresh = [m for m in scored if not _overlaps(m["start"], m["end"], used_by_fp.get(m["fp"], []))]

    day_s = Counter()
    for c in clips.values():
        day_s[c["day"]] += c["duration"]
    day_cap = {d: math.ceil(expected * s / pool_s * 1.5) + 1 for d, s in day_s.items()}

    picked: list[dict] = []
    per_clip: Counter = Counter()
    per_day: Counter = Counter()
    per_shot: Counter = Counter()
    total = 0.0
    drone_total = 0.0
    skipped = Counter()
    ranked = sorted(fresh, key=lambda m: m["score"], reverse=True)

    # Pass "each day": when the reel has room, every day's best moment goes in first.
    # Pass "strict" enforces every diversity rule; "relaxed" loosens them if the reel isn't full yet.
    # Pass "night": dark footage gets at least its share of the usable moments, so a reel never
    # quietly drops the campfires and candles because daylight scores higher.
    n_target = len(slots) if slots else expected
    dark_share = sum(m.get("dark", False) for m in fresh) / max(1, len(fresh))
    night_quota = math.floor(n_target * dark_share * cfg.night_share)
    chosen = sorted((m for m in fresh if m.get("_pick") is not None), key=lambda m: m["_pick"])
    if chosen:
        passes = ["cloud", "strict", "relaxed"]
    else:
        passes = ((["brief"] if any(m.get("_must") for m in fresh) else [])
                  + (["each day"] if expected >= len(day_s) > 1 else []) + (["night"] if night_quota else [])
                  + ["strict", "relaxed"])
    for pass_name in passes:
        strict = pass_name not in ("relaxed", "cloud")
        for m in (chosen if pass_name == "cloud" else ranked):
            if slots and len(picked) >= len(slots):
                break
            if not slots and (total >= target or target - total < shortest * 0.75):
                break
            if any(p["_m"] is m for p in picked):
                continue
            fp, clip = m["fp"], clips[m["fp"]]
            if pass_name == "brief" and not m.get("_must"):
                continue
            if pass_name == "each day" and per_day[clip["day"]] >= 1:
                continue
            if pass_name == "night" and (not m.get("dark") or sum(p["_m"].get("dark", False) for p in picked) >= night_quota):
                continue
            clip_cap = max(cfg.max_per_clip, math.ceil(expected * clip["duration"] / pool_s * 2))
            # Within one file, keep picks apart in time (matters for long takes and stringouts)
            gap = max(cfg.min_gap_s, cfg.spread * pool_s / expected) if strict else cfg.min_gap_s
            gap = min(gap, clip["duration"] / 2)
            if per_shot[(fp, m["shot"])] >= cfg.max_per_shot:
                continue
            if strict and per_clip[fp] >= clip_cap:
                skipped["clip cap"] += 1
                continue
            if strict and per_day[clip["day"]] >= day_cap[clip["day"]]:
                skipped["day cap"] += 1
                continue
            # Near-duplicate takes stay out even when relaxing: a repeat is worse than a shorter reel
            if any(_same_scene(m, p["_m"], clip["day"] == clips[p["fp"]]["day"], strict, cfg) for p in picked):
                skipped["near-duplicate"] += 1
                continue
            length = min(_clip_length(m["score"], cfg) * pace, target - total + 0.5) if not slots else slot_max
            visual, audio = features(fp)
            a, b = best_subclip(m["start"], m["end"], visual, audio, length)
            if b - a < (slot_max - 1e-3 if slots else shortest):
                continue  # flash cuts from very short shots read as glitches
            if _overlaps(a, b, [(p["src_in"], p["src_out"]) for p in picked if p["fp"] == fp], gap):
                continue
            if drone_cap_s is not None and clip.get("drone") and drone_total + (b - a) > drone_cap_s + 1e-6:
                skipped["drone limit"] += 1
                continue
            picked.append({"fp": fp, "src_in": a, "src_out": b, "_m": m})
            if clip.get("drone"):
                drone_total += b - a
            per_clip[fp] += 1
            per_day[clip["day"]] += 1
            per_shot[(fp, m["shot"])] += 1
            total += b - a

    def order(p):
        c = clips[p["fp"]]
        return (c["day"] or "", c["shot_at"] or "", c["name"], p["src_in"])

    picked.sort(key=order)
    if arrange:
        picked = arrange(picked)
    for p, length in zip(picked, slots or []):
        visual, audio = features(p["fp"])
        p["src_in"], p["src_out"] = best_subclip(p["src_in"], p["src_out"], visual, audio, length)
    out = [{
        "fp": p["fp"], "src_in": p["src_in"], "src_out": p["src_out"],
        "score": round(p["_m"]["score"], 3), "reason": _reason(p["_m"]), "dark": p["_m"].get("dark", False),
        "day": clips[p["fp"]]["day"], "camera": clips[p["fp"]]["camera"], "name": clips[p["fp"]]["name"],
        **({"prompt": p["_m"]["prompt"]} if p["_m"].get("prompt") else {}),
        **({"part": p["part"]} if "part" in p else {}),
        **({"recent": True} if p["_m"].get("recent") else {}),
        **({"avoided": p["_m"]["avoided"]} if p["_m"].get("avoided") else {}),
        **({"claude": p["_m"].get("_why") or "picked"} if p["_m"].get("_pick") is not None else {}),
    } for p in picked]
    stats = {
        "pool_clips": len(clips), "pool_hours": round(pool_s / 3600, 2), "days": len(day_s),
        "candidates": len(scored), "fresh_candidates": len(fresh),
        "excluded_as_recently_used": len(scored) - len(fresh), "skipped": dict(skipped),
        "dark_candidates": sum(m.get("dark", False) for m in fresh), "dark_quota": night_quota,
        "dark_picked": sum(p["_m"].get("dark", False) for p in picked),
        "drone_clips": sum(bool(c.get("drone")) for c in clips.values()), "drone_cap_s": drone_cap_s,
        "drone_s": round(sum(p["src_out"] - p["src_in"] for p in picked if clips[p["fp"]].get("drone")), 1),
        **({"cloud_chosen": len(chosen), "cloud_kept": sum(p["_m"].get("_pick") is not None for p in picked)}
           if chosen else {}),
    }
    return out, stats


def output_format(sources: dict[str, dict], clips: list[dict]) -> dict:
    """Most common frame rate among the picks; the largest picture size, as 16:9 (or the sources' shape)."""
    rates = Counter((sources[c["fp"]]["probe"]["fps_num"], sources[c["fp"]]["probe"]["fps_den"]) for c in clips)
    (num, den), _ = rates.most_common(1)[0]
    shapes = Counter()
    widest = 0
    for c in clips:
        s = sources[c["fp"]]
        w, h = s["probe"]["width"], s["probe"]["height"] - s["crop"]["top"] - s["crop"]["bottom"]
        g = math.gcd(w, h)
        shapes[(w // g, h // g)] += 1
        widest = max(widest, w)
    (aw, ah), _ = shapes.most_common(1)[0]
    w = min(widest, 3840) // 2 * 2
    h = round(w * ah / aw / 2) * 2
    return {"width": w, "height": h, "fps_num": num, "fps_den": den}


def make_edl(sources: dict[str, dict], clips: list[dict], target: float, planner: str) -> dict:
    used = {c["fp"] for c in clips}
    srcs = {fp: s for fp, s in sources.items() if fp in used}
    return {
        "version": EDL_VERSION,
        "planner": planner,
        "target_length": target,
        "length": round(sum(c["src_out"] - c["src_in"] for c in clips), 3),
        "output": output_format(srcs, clips),
        "sources": srcs,
        "clips": clips,
    }
