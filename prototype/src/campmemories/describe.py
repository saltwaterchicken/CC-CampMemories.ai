"""Describing: a local vision-language model (Qwen3-VL 8B, through mlx-vlm) writes a short description of every
shot, from three frames of the proxy (start, middle, end), so it sees what happens and not just one still.

It describes only. It gives no score: in tests its judgments of "good" or "usable" were useless, so judging
stays with the technical scores and, later, the editor brain, which reads these descriptions.

Shots longer than `describe_max_s` are split into equal pieces. Shots shorter than `describe_min_s` (flash
frames, cut-ins) aren't described. Optional: without the `describe` extra, nothing is described and the Mac
doesn't index (see the server's `matching.py`).
"""

from __future__ import annotations

import importlib.util
import json
import platform
import re
import sys
import time
from functools import lru_cache
from pathlib import Path

from . import analyze as A
from .config import Config
from .media import ClipCache

DESCRIBE_VERSION = 1
MODEL = "mlx-community/Qwen3-VL-8B-Instruct-4bit"
REVISION = "defcdea7cc7a4b0858fea563cbbce171d328e457"  # pinned
FIELDS = ("description", "activity", "setting", "people", "time_of_day", "text")

PROMPT = """These are {n} frames from one shot of summer camp video, in order (start, middle, end).
Describe the shot as a whole. Answer with JSON only, exactly these keys:
{{"description": "one or two plain sentences: who is there, what they do, what happens across the frames",
"activity": "the camp activity in a few words, e.g. 'archery', 'campfire songs', 'canoeing'",
"setting": "where, in a few words, e.g. 'lake dock', 'dining hall', 'woods trail'",
"people": "how many people are clearly visible: 0, 1, 2, 3-5, 6-10 or 10+",
"time_of_day": "day, golden hour, dusk or night",
"text": "any readable words or numbers in the frames, or an empty string"}}
Only say what you can see. Don't guess names."""


def available() -> bool:
    """mlx-vlm installed, on Apple silicon (MLX runs only there)."""
    return (sys.platform == "darwin" and platform.machine() == "arm64"
            and importlib.util.find_spec("mlx_vlm") is not None)


@lru_cache(maxsize=1)
def _model():
    from mlx_vlm import load
    from mlx_vlm.utils import load_config

    try:  # after the first download, never touch the network
        from huggingface_hub import snapshot_download
        path = snapshot_download(MODEL, revision=REVISION, local_files_only=True)
    except Exception:
        from huggingface_hub import snapshot_download
        path = snapshot_download(MODEL, revision=REVISION)
    model, processor = load(path)
    return model, processor, load_config(path)


def segments(shots: list[tuple[float, float]], duration: float, cfg: Config) -> list[tuple[float, float]]:
    """The pieces to describe: each shot of at least `describe_min_s`, long ones split into equal pieces no
    longer than `describe_max_s`. A clip with no shots found counts as one shot."""
    shots = shots or [(0.0, duration)]
    out = []
    for s, e in shots:
        e = min(e, duration)
        if e - s < cfg.describe_min_s:
            continue
        n = max(1, -int(-(e - s) // cfg.describe_max_s))  # ceil
        step = (e - s) / n
        out += [(round(s + i * step, 3), round(s + (i + 1) * step, 3)) for i in range(n)]
    return out


def frame_times(s: float, e: float, n: int) -> list[float]:
    """n times spread through [s, e], kept a little inside each end so no frame lands on a cut."""
    pad = min(0.2, (e - s) / 10)
    a, b = s + pad, e - pad
    return [a] if n == 1 else [a + (b - a) * i / (n - 1) for i in range(n)]


def parse(text: str) -> dict | None:
    """The model's JSON answer, with only the known fields, as strings. None when there's no JSON in it."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(d, dict) or not str(d.get("description", "")).strip():
        return None
    return {k: str(d.get(k, "") if d.get(k) is not None else "").strip()[:400] for k in FIELDS}


def _frames_by_segment(proxy: Path, times: list[list[float]], max_side: int, crop_rows=(0, 0)):
    """For each segment's times (segments in order), the PIL images at those times. Reads straight through the
    proxy once and keeps only one segment's frames in memory, so a five-hour file is fine."""
    import cv2
    from PIL import Image

    cap = cv2.VideoCapture(str(proxy))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    top, bottom = crop_rows
    i, last = 0, None
    try:
        for ts in times:
            imgs = []
            for idx in sorted({max(0, round(t * fps)) for t in ts}):
                if last is not None and idx <= last[0]:  # segments can share a frame number at a cut
                    if idx == last[0]:
                        imgs.append(last[1])
                    continue
                while i <= idx and cap.grab():
                    i += 1
                if i <= idx:
                    break  # past the end of the proxy
                ok, frame = cap.retrieve()
                if not ok:
                    continue
                frame = frame[top: frame.shape[0] - bottom]
                h, w = frame.shape[:2]
                scale = min(1.0, max_side / max(h, w))
                if scale < 1:
                    frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
                img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                last = (idx, img)
                imgs.append(img)
            yield imgs
    finally:
        cap.release()


def describe_one(images: list, cfg: Config) -> tuple[dict | None, str]:
    from mlx_vlm import generate
    from mlx_vlm.prompt_utils import apply_chat_template

    model, processor, config = _model()
    prompt = apply_chat_template(processor, config, PROMPT.format(n=len(images)), num_images=len(images))
    out = generate(model, processor, prompt, image=images, max_tokens=cfg.describe_max_tokens,
                   temperature=0.0, verbose=False)
    text = getattr(out, "text", out)
    return parse(text), text


def clip_descriptions(proxy: Path, shots: list[tuple[float, float]], duration: float, cache: ClipCache,
                      cfg: Config, crop_rows=(0, 0)) -> list[dict]:
    """One description per segment: {start, end, description, activity, setting, people, time_of_day, text}.
    A segment the model couldn't answer for gets `"error"` and the raw reply instead. Cached."""
    key = [MODEL, REVISION, cfg.describe_frames, cfg.describe_max_s, cfg.describe_min_s, cfg.describe_max_side,
           list(crop_rows)]
    cached = cache.load("describe", DESCRIBE_VERSION)
    if isinstance(cached, dict) and cached.get("key") == key:
        A.log(f"describing: cached ({len(cached['shots'])})")
        return cached["shots"]
    segs = segments(shots, duration, cfg)
    A.log(f"describing: {len(segs)} shot(s), {cfg.describe_frames} frames each, {MODEL.split('/')[-1]}")
    times = [frame_times(s, e, cfg.describe_frames) for s, e in segs]
    out, t0 = [], time.perf_counter()
    frames = _frames_by_segment(proxy, times, cfg.describe_max_side, crop_rows)
    for n, ((s, e), imgs) in enumerate(zip(segs, frames), 1):
        row = {"start": s, "end": e}
        if not imgs:
            row.update(error="no frames")
        else:
            d, raw = describe_one(imgs, cfg)
            row.update(d) if d else row.update(error="no JSON in the answer", raw=str(raw)[:500])
        out.append(row)
        A.tick()
        if n % 20 == 0 or n == len(segs):
            A.log(f"describing: {n}/{len(segs)} ({(time.perf_counter() - t0) / n:.1f} s each)")
    cache.save("describe", DESCRIBE_VERSION, {"key": key, "shots": out})
    return out
