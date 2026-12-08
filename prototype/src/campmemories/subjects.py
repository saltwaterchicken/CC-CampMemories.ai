"""Where the subjects are in each frame, for vertical crops.

Once a second, Apple's Vision framework (built into macOS, on the Neural Engine, nothing to download) finds
people, faces and the area the eye is drawn to. A vertical edit uses this to place each shot's 9:16 window over
its subject, and to prefer moments whose subject fits in one.

Boxes are fractions of the whole frame: x, y from the top left, w, h, plus confidence and kind.
Clips indexed before this stage existed get it when an edit needs it: from the proxy if this Mac has it,
otherwise from a few frames of the original inside each picked shot."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

from .config import Config
from .media import ClipCache

SUBJECTS_VERSION = 1
KIND_WEIGHT = {"face": 2.0, "person": 1.0, "salient": 0.6}
BINS = 192


def available() -> bool:
    return importlib.util.find_spec("Vision") is not None


def detect(frame_bgr) -> list[list]:
    """People, faces and salient areas in one frame: [[x, y, w, h, confidence, kind], ...]."""
    import cv2
    import Foundation
    import Vision

    ok, jpg = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
    data = Foundation.NSData.dataWithBytes_length_(jpg.tobytes(), len(jpg))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, Foundation.NSDictionary.dictionary())
    people = Vision.VNDetectHumanRectanglesRequest.alloc().init()
    people.setUpperBodyOnly_(False)
    faces = Vision.VNDetectFaceRectanglesRequest.alloc().init()
    salient = Vision.VNGenerateAttentionBasedSaliencyImageRequest.alloc().init()
    ok, _ = handler.performRequests_error_([people, faces, salient], None)
    if not ok:
        return []

    def box(o, kind):
        b = o.boundingBox()  # Vision measures from the bottom left
        x, y = max(0.0, b.origin.x), max(0.0, 1 - b.origin.y - b.size.height)
        w, h = min(1.0 - x, b.size.width), min(1.0 - y, b.size.height)
        return [round(x, 4), round(y, 4), round(w, 4), round(h, 4), round(float(o.confidence()), 3), kind]

    out = [box(o, "person") for o in people.results() or []]
    out += [box(o, "face") for o in faces.results() or []]
    for r in salient.results() or []:
        out += [box(o, "salient") for o in r.salientObjects() or []]
    return [b for b in out if b[2] > 0 and b[3] > 0]


def _sample(video: Path, times: list[float], height: int = 540) -> list[tuple[float, list]]:
    """Detect at each time (seconds), reading frames in order from the video."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    wanted = sorted({round(t * fps): t for t in times}.items())
    out, i, k = [], 0, 0
    while k < len(wanted) and cap.grab():
        if i == wanted[k][0]:
            ok, frame = cap.retrieve()
            if not ok:
                break
            h, w = frame.shape[:2]
            if h > height:
                frame = cv2.resize(frame, (round(w * height / h), height), interpolation=cv2.INTER_AREA)
            out.append((wanted[k][1], detect(frame)))
            k += 1
        i += 1
    cap.release()
    return out


def clip_subjects(proxy: Path, times: list[float], cache: ClipCache) -> dict:
    """Subjects once a second for a whole clip, from its proxy. Cached."""
    cached = cache.load("subjects", SUBJECTS_VERSION)
    if cached is not None:
        return cached
    found = _sample(proxy, times)
    result = {"t": [t for t, _ in found], "boxes": [b for _, b in found]}
    cache.save("subjects", SUBJECTS_VERSION, result)
    return result


def for_clip(cache_root: Path, fp: str) -> dict | None:
    """This clip's subjects if they are known, working them out from the proxy if this Mac has one."""
    from . import analyze as A

    cache = ClipCache(cache_root, fp)
    have = cache.load("subjects", SUBJECTS_VERSION)
    if have is not None or not available():
        return have
    proxy = cache.path("proxy.mp4")
    visual = cache.load("visual", A.VISUAL_VERSION)
    if proxy.exists() and visual:
        return clip_subjects(proxy, visual["desc_t"], cache)
    return None


def in_range(subjects: dict | None, a: float, b: float) -> list[list]:
    if not subjects:
        return []
    return [box for t, boxes in zip(subjects["t"], subjects["boxes"]) if a - 0.5 <= t <= b + 0.5 for box in boxes]


def sample_original(src: Path, a: float, b: float, n: int = 3) -> list[list]:
    """For a clip with no subjects on record: a few frames from the original inside [a, b]."""
    import cv2

    cap = cv2.VideoCapture(str(src))
    out = []
    for t in np.linspace(a, b, n + 2)[1:-1]:
        cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000)
        ok, frame = cap.read()
        if ok:
            h, w = frame.shape[:2]
            frame = cv2.resize(frame, (round(w * 540 / h), 540), interpolation=cv2.INTER_AREA)
            out += detect(frame)
    cap.release()
    return out


def best_window(boxes: list[list], frac: float, cfg: Config) -> tuple[float, float]:
    """The left edge (fraction of the width) of the `frac`-wide window that holds the most subject, and how much
    of the subject it holds (0..1). Each box counts by how much of it the window holds (all of it, or the
    window's full width for a box wider than the window), weighted by kind (faces, then people, then salient
    areas), confidence and size, so a close subject beats a far one. Boxes cut off by the frame's edge (someone
    half out of shot) count half. With nothing found the window is centred and the fit is cfg.vertical_unknown_fit."""
    if frac >= 1.0:
        return 0.0, 1.0
    keep = [b for b in boxes if b[4] >= cfg.subject_min_conf]
    if not keep:
        return (1 - frac) / 2, cfg.vertical_unknown_fit
    b = np.array([[x, w, KIND_WEIGHT.get(k, 0.5) * c * np.sqrt(w * h) * (0.5 if x < 0.01 or x + w > 0.99 else 1.0)]
                  for x, y, w, h, c, k in keep])
    lefts = np.linspace(0.0, 1.0 - frac, BINS + 1)[:, None]          # candidate windows
    overlap = np.clip(np.minimum(lefts + frac, b[:, 0] + b[:, 1]) - np.maximum(lefts, b[:, 0]), 0, None)
    held = overlap / np.minimum(b[:, 1], frac)                         # 0..1 per box and window
    score = held @ b[:, 2]
    best = float(score.max())
    ties = np.flatnonzero(score >= best - 1e-9)
    i = int(ties[np.argmin(np.abs(ties - BINS / 2))])                  # among equals, nearest the centre
    return float(lefts[i, 0]), best / float(b[:, 2].sum())


def crop_frac(info_w: int, content_h: int, aspect: float = 9 / 16) -> float:
    """How much of the frame's width a crop of `aspect` (width/height) and full height takes."""
    return min(1.0, content_h * aspect / info_w)
