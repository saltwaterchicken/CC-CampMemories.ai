"""The end card: a clip or still, usually with an alpha channel, laid over the end of a video.

The video keeps the length asked for: the card ends with it and starts its own length earlier. The final shot is
held under it for as long as its footage allows (`hold_last`), taking the time from the shots just before it, so a
logo doesn't sit over a run of quick cuts. The card is only ever overlaid; the footage itself isn't changed.
"""

from __future__ import annotations

import filecmp
import json
import shutil
import subprocess
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np

from .config import Config

ALPHA_FORMATS = ("yuva", "rgba", "bgra", "argb", "abgr", "gbrap", "ya8", "ya16", "pal8")
SAMPLE_W, SAMPLE_H = 480, 270


def load(path: Path, name: str, cfg: Config) -> dict:
    """What the edit plan (edl["end_card"]) says about a card: its file, size, rate, length, sound and alpha
    ("straight", "premultiplied" or "none")."""
    try:
        data = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            check=True, capture_output=True, text=True).stdout)
        v = next(s for s in data["streams"] if s["codec_type"] == "video")
        still = path.suffix.lower() == ".png"
        rate = Fraction(v.get("avg_frame_rate") or "0/1") if not still else Fraction(25)
        rate = (rate or Fraction(v["r_frame_rate"])).limit_denominator(1001)
        duration = cfg.end_card_still_s if still else float(data["format"]["duration"])
        w, h = int(v["width"]), int(v["height"])
    except (subprocess.CalledProcessError, ValueError, KeyError, StopIteration, ZeroDivisionError) as e:
        raise ValueError(f"the end card couldn't be read: {name}") from e
    has_alpha = str(v.get("pix_fmt") or "").startswith(ALPHA_FORMATS)
    return {"path": str(path), "name": name, "still": still, "duration": round(duration, 4), "width": w, "height": h,
            "fps_num": rate.numerator, "fps_den": rate.denominator,
            "has_audio": any(s["codec_type"] == "audio" for s in data["streams"]),
            "alpha": _alpha_kind(path, still, duration) if has_alpha else "none"}


def _alpha_kind(path: Path, still: bool, duration: float) -> str:
    """Whether the colours were already multiplied by the alpha. In a premultiplied file no colour is brighter
    than its alpha; a straight one (a white logo's soft edge is still pure white) breaks that at once."""
    fps = [] if still else [f"fps={min(24.0, 12 / max(duration, 0.1)):.4f}"]
    vf = ",".join([*fps, f"scale={SAMPLE_W}:{SAMPLE_H}:flags=neighbor", "format=rgba"])
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", vf, "-f", "rawvideo", "-"],
                         capture_output=True).stdout
    px = np.frombuffer(raw[: len(raw) // 4 * 4], np.uint8).reshape(-1, 4).astype(np.int16)
    soft = px[(px[:, 3] > 8) & (px[:, 3] < 240)]
    if len(soft) < 20:            # hard edges only: the two look the same
        return "straight"
    return "premultiplied" if (soft[:, :3].max(1) <= soft[:, 3] + 8).mean() > 0.98 else "straight"


def keep_copy(src: Path, folder: Path, name: str) -> Path:
    """A copy of the card beside the finished videos, under its own name, so the Premiere and Final Cut files can
    find it from any Mac. The same file isn't copied twice; a changed one gets " (2)"."""
    folder.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        p = folder / (f"{name}{src.suffix}" if n == 1 else f"{name} ({n}){src.suffix}")
        if not p.exists():
            tmp = p.with_name(f".{p.name}.part")
            shutil.copyfile(src, tmp)
            tmp.rename(p)
            return p
        if p.stat().st_size == src.stat().st_size and filecmp.cmp(src, p, shallow=False):
            return p
        n += 1


def on_timeline(card: dict, total_frames: int, fps: float) -> tuple[int, int, float]:
    """(first frame, frames, seconds skipped at the card's own start). It always plays to its end: a card longer
    than the video loses its beginning."""
    frames = min(max(1, round(card["duration"] * fps)), total_frames)
    skip = 0.0 if card["still"] else max(0.0, card["duration"] - frames / fps)
    return total_frames - frames, frames, skip if skip > 1 / fps else 0.0


def _room(last: dict, scored: list[dict], blocked: list[tuple[float, float]]) -> tuple[float, float]:
    """How far the last shot's footage runs either side of the pick: the same shot, through moments that passed
    the checks (not dark, blown out, blurry or on the Avoid list), up to footage used elsewhere."""
    a, b = last["src_in"], last["src_out"]
    wins = [m for m in scored if m["fp"] == last["fp"]]
    home = max((m for m in wins if m["start"] < b and m["end"] > a),
               key=lambda m: min(m["end"], b) - max(m["start"], a), default=None)
    if home is None:
        return a, b
    lo, hi = min(a, home["start"]), max(b, home["end"])
    same = [m for m in wins if m["shot"] == home["shot"]]
    grew = True
    while grew:
        grew = False
        for m in same:
            if m["start"] <= hi + 0.05 and m["end"] >= lo - 0.05 and (m["start"] < lo or m["end"] > hi):
                lo, hi, grew = min(lo, m["start"]), max(hi, m["end"]), True
    for x, y in blocked:
        if y <= a + 1e-6:
            lo = max(lo, y)
        elif x >= b - 1e-6:
            hi = min(hi, x)
        else:                     # overlaps the pick itself: leave it as it is
            return a, b
    return min(lo, a), max(hi, b)


def hold_last(picks: list[dict], scored: list[dict], card_s: float, cfg: Config, *,
              slots: list[tuple[float, float]] | None = None, used: list | None = None,
              room_s: float | None = None) -> tuple[list[dict], list[tuple[float, float]] | None]:
    """Hold the final shot under the card without changing the video's length: the shots just before it are
    dropped or trimmed to make the time. The opening shot is never touched, and at most `end_card_hold_share` of
    the video is held. With music (`slots`), whole slots are joined, so every cut left stays on the beat.
    `room_s` caps the final shot's length (the drone limit). Returns (picks, slots)."""
    if len(picks) < 3:
        return picks, slots
    picks = [dict(p) for p in picks]
    last = picks[-1]
    blocked = [(p["src_in"], p["src_out"]) for p in picks[:-1] if p["fp"] == last["fp"]]
    blocked += [(a, b) for fp, a, b in used or [] if fp == last["fp"]]
    lo, hi = _room(last, scored, blocked)
    most = hi - lo if room_s is None else min(hi - lo, room_s)
    size = (lambda i: slots[i][1] - slots[i][0]) if slots else (lambda i: picks[i]["src_out"] - picks[i]["src_in"])
    n = len(picks)
    total, cur = sum(size(i) for i in range(n)), size(n - 1)
    want = min(card_s, total * cfg.end_card_hold_share)
    i = n - 2
    while i >= 1 and cur < want - 1e-6:
        s = size(i)
        if slots:
            if cur + s > most + 1e-6:
                break
        else:
            need = min(want, most) - cur
            if need <= 1e-6:
                break
            if s > need and not (s - need < cfg.clip_min_s and cur + s <= most + 1e-6):
                give = min(need, s - cfg.clip_min_s)    # trimmed, but never to less than a shot should last
                if give > 1e-6:
                    picks[i]["src_out"] -= give
                    cur += give
                break
        cur += s
        i -= 1
    if cur <= size(n - 1) + 1e-6:
        return picks, slots
    b = min(hi, last["src_in"] + cur)
    a = max(lo, b - cur)
    last["src_in"], last["src_out"] = round(a, 6), round(b, 6)
    last["held"] = round(cur, 2)
    if slots:
        slots = [*slots[: i + 1], (slots[i + 1][0], slots[n - 1][1])]
    return [*picks[: i + 1], last], slots


@lru_cache(maxsize=1)
def _labels_alpha() -> bool:
    """ffmpeg 8 and later leaves a picture alone in "unpremultiply" unless it's labelled premultiplied, which files
    don't say; older ones have no label and always do it."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-h", "filter=setparams"], capture_output=True, text=True)
    return "alpha_mode" in r.stdout


def colour_tags(footage: Path) -> dict:
    """The colour tags of the video's first clip, which the finished file carries."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-print_format", "json", "-show_entries",
                        "stream=color_space,color_primaries,color_transfer", str(footage)], capture_output=True, text=True)
    v = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
    return {k: v.get(k) or "unknown" for k in ("color_space", "color_primaries", "color_transfer")}


def filters(card: dict, card_input: int, out: dict, length: float, cfg: Config, tags: dict) -> tuple[list[str], list[str]]:
    """The ffmpeg inputs and filters that lay the card over [vc] and mix its sound into [am], giving [vo] and [ao].
    ffmpeg only overlays two layers with the same colour tags, and otherwise converts the footage, for the whole
    video. So both get the footage's (`tags`), which changes no pixel of it, and the card is converted to match."""
    fps = out["fps_num"] / out["fps_den"]
    first, frames, skip = on_timeline(card, round(length * fps), fps)
    at = first / fps
    w, h = out["width"], out["height"]
    fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    if card["still"]:
        inputs = ["-loop", "1", "-framerate", f"{out['fps_num']}/{out['fps_den']}", "-t", f"{frames / fps:.6f}"]
    else:
        inputs = ["-ss", f"{skip:.6f}"] if skip else []
    inputs += ["-i", card["path"]]
    chain = []
    if card["alpha"] == "none":
        chain += [fit]
    else:
        # Scale with the colours multiplied by the alpha, or the (usually black) colour hidden in the clear parts
        # bleeds into the edges
        chain += ["format=gbrap|gbrap10|gbrap12"] + (
            ["premultiply=inplace=1"] if card["alpha"] == "straight" else
            ["setparams=alpha_mode=premultiplied"] if _labels_alpha() else [])
        chain += [fit, "unpremultiply=inplace=1"]
    space = tags["color_space"]
    matrix = "bt2020" if space.startswith("bt2020") else "bt601" if space in ("smpte170m", "bt470bg") else "bt709"
    same = (f"setparams=range=tv:colorspace={space}:color_primaries={tags['color_primaries']}"
            f":color_trc={tags['color_transfer']}")
    chain += [f"scale=out_color_matrix={matrix}:out_range=tv", "format=yuva420p", same, f"fps={out['fps_num']}/{out['fps_den']}"]
    if card["still"]:
        chain += [f"fade=t=in:d={cfg.end_card_still_fade_s}:alpha=1"]
    # After fps= a tick is one frame, so the start is exact; in seconds it could round to a frame early
    parts = [f"[{card_input}:v:0]{','.join(chain)},setpts=PTS-STARTPTS+{first}[card]",
             f"[vc]{same}[vt]", f"[vt][card]overlay=(W-w)/2:(H-h)/2:format=yuv420,format=yuv420p,{same}[vo]"]
    if card["has_audio"]:
        parts += [f"[{card_input}:a:0]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,"
                  f"adelay={round(at * 1000)}:all=1[ca]",
                  "[am]aresample=48000[am2]",
                  "[am2][ca]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89:level=0[ao]"]
    else:
        parts += ["[am]anull[ao]"]
    return inputs, parts
