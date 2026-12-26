"""Fade in from black and fade out to black, over the first and last moments of a video.

The video keeps its length, and the clips themselves aren't changed. The sound fades with the picture: never faster
than the music's usual ending, and over the end card's longer fade when there is one. An end card lies over the
black, so a logo stays on screen to the last frame.

In the edit plan: edl["fades"] = {"in_s", "out_s", "sound_out_s"} (seconds; 0 = none), only when there is one.
"""

from __future__ import annotations

from .config import Config

EXACT = "scale=out_range=tv"   # "fade" takes 16 for black, which is dark grey in full-range footage (many cameras')
STEPS = (0.0, 0.1, 0.25, 0.5, 1.0)  # where a sound fade gets a point in Final Cut, whose levels run in decibels


def plan(fade_in: float, fade_out: float, length: float, cfg: Config, *, music: bool, card: bool) -> dict | None:
    """What the edit plan says about a video's fades, or None without any. Neither takes more than half the video."""
    a, b = (round(min(max(0.0, float(v or 0)), length / 2), 3) for v in (fade_in, fade_out))
    if not a and not b:
        return None
    sound = 0.0 if not b else cfg.end_card_fade_s if card else max(b, cfg.music_fade_s) if music else b
    return {"in_s": a, "out_s": b, "sound_out_s": min(sound, round(length - a, 3))}


def picture_filter(fades: dict, length: float, fps: float) -> str:
    """The ffmpeg filters. The last frame is fully black, not one step before it."""
    out = [EXACT]
    if fades["in_s"]:
        out.append(f"fade=t=in:st=0:d={fades['in_s']}")
    if fades["out_s"]:
        out.append(f"fade=t=out:st={max(0.0, length - fades['out_s'] - 1 / fps):.6f}:d={fades['out_s']}")
    return ",".join(out)


def keys(a: int, b: int, total: int, fade_in: int, fade_out: int, *, last_black: bool = False,
         steps: tuple = (0.0, 1.0)) -> list[tuple[int, float]]:
    """The level (0 to 1) at each point of one clip that covers frames a to b of a `total`-frame video, for the
    Premiere and Final Cut files; empty when the clip isn't touched by a fade. A fade longer than one shot carries on
    across the cut. `last_black`: the last frame is black (picture), rather than the moment after it (sound)."""
    end = total - 1 if last_black else total

    def level(t: float) -> float:
        up = min(1.0, t / fade_in) if fade_in else 1.0
        down = min(1.0, max(0.0, (end - t) / fade_out)) if fade_out else 1.0
        return up * down

    at = {a, b}
    if fade_in:
        at |= {round(s * fade_in) for s in steps}
    if fade_out:
        at |= {end - round(s * fade_out) for s in steps}
    out = [(t, round(level(t), 5)) for t in sorted(at) if a <= t <= b]
    return out if any(v < 1 for _, v in out) else []
