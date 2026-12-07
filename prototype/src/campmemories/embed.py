"""Local image embeddings (SigLIP) for recognising the same scene and for text search.
Optional: without the `vision` extra, ingest falls back to the simple visual fingerprint."""

from __future__ import annotations

import importlib.util
from functools import lru_cache
from pathlib import Path

import numpy as np

from .media import ClipCache

EMBED_VERSION = 1
MODEL = "google/siglip-base-patch16-224"
REVISION = "7fd15f0689c79d79e38b1c2e2e2370a7bf2761ed"  # pinned
DIM = 768


def available() -> bool:
    return all(importlib.util.find_spec(m) for m in ("torch", "transformers", "PIL"))


@lru_cache(maxsize=1)
def _model():
    import torch
    from transformers import AutoModel, AutoProcessor

    def load(local: bool):
        kw = {"revision": REVISION, "local_files_only": local}
        return AutoModel.from_pretrained(MODEL, use_safetensors=True, **kw), AutoProcessor.from_pretrained(MODEL, **kw)

    try:  # after the first download, never touch the network
        model, proc = load(True)
    except OSError:
        model, proc = load(False)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    return model.eval().to(device), proc, device


def _unit(x) -> np.ndarray:
    x = getattr(x, "pooler_output", x)
    v = x.float().cpu().numpy()
    return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)


def embed_images(rgb_frames: list[np.ndarray]) -> np.ndarray:
    import torch
    from PIL import Image

    model, proc, device = _model()
    inputs = proc(images=[Image.fromarray(f) for f in rgb_frames], return_tensors="pt").to(device)
    with torch.no_grad():
        return _unit(model.get_image_features(pixel_values=inputs["pixel_values"]))


def embed_text(text: str) -> np.ndarray:
    import torch

    model, proc, device = _model()
    inputs = proc(text=[f"This is a photo of {text}."], padding="max_length", return_tensors="pt").to(device)
    with torch.no_grad():
        return _unit(model.get_text_features(input_ids=inputs["input_ids"]))[0]


def clip_embeddings(proxy: Path, times: list[float], cache: ClipCache, crop_rows=(0, 0), batch: int = 32) -> np.ndarray:
    """One embedding per entry in `times` (the visual stage's once-a-second samples). Cached."""
    out_path = cache.path("embed.npy")
    key = [MODEL, REVISION, list(crop_rows)]
    if cache.load("embed", EMBED_VERSION) == key and out_path.exists():
        return np.load(out_path)
    import cv2

    cap = cv2.VideoCapture(str(proxy))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    wanted = [round(t * fps) for t in times]
    top, bottom = crop_rows
    out, buf, i, k = [], [], 0, 0
    while k < len(wanted) and cap.grab():
        if i == wanted[k]:
            ok, frame = cap.retrieve()
            if not ok:
                break
            buf.append(cv2.cvtColor(frame[top: frame.shape[0] - bottom], cv2.COLOR_BGR2RGB))
            k += 1
            if len(buf) == batch:
                out.append(embed_images(buf))
                buf = []
        i += 1
    cap.release()
    if buf:
        out.append(embed_images(buf))
    emb = np.concatenate(out).astype(np.float16) if out else np.zeros((0, DIM), np.float16)
    if len(emb) != len(times):
        raise RuntimeError(f"embedded {len(emb)} of {len(times)} frames from {proxy}")
    np.save(out_path, emb)
    cache.save("embed", EMBED_VERSION, key)
    return emb
