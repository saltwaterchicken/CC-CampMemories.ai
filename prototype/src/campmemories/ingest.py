"""Ingest: analyze each new clip once and add it to the season catalog.

Order of work for a batch (a day's card dump):
  1. probe + fingerprint every file; skip anything already in the catalog (moved/renamed files
     just get their path updated)
  2. make proxies in parallel (VideoToolbox decode scales with parallel jobs on 4K HEVC)
  3. analyze each clip: burn-in bars, shots, visual, audio, speech, candidate windows
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import numpy as np

from . import analyze as A
from . import subjects as S
from . import describe as D
from . import embed as E
from .catalog import Catalog
from .config import Config
from .media import ClipCache, Probe, fingerprint, probe
from .moments import window_rows
from .naming import resolve

VIDEO_EXT = {".mp4", ".mov", ".mxf", ".m4v", ".mts", ".avi", ".mkv"}
MOMENTS_VERSION = 4


def analysis_version() -> str:
    return (f"s{A.SHOTS_VERSION}.v{A.VISUAL_VERSION}.a{A.AUDIO_VERSION}.sp{A.SPEECH_VERSION}.m{MOMENTS_VERSION}"
            f".e{E.EMBED_VERSION if E.available() else 0}.d{D.DESCRIBE_VERSION if D.available() else 0}")


def find_videos(paths: list[Path]) -> list[Path]:
    out = []
    for p in paths:
        p = p.expanduser()
        if p.is_dir():
            out += sorted(q for q in p.rglob("*") if q.suffix.lower() in VIDEO_EXT and not q.name.startswith("._"))
        elif p.is_file():
            out.append(p)
    return out


def ingest(paths: list[Path], catalog: Catalog, cache_root: Path, cfg: Config, transcribe: bool) -> list[str]:
    files = find_videos(paths)
    if not files:
        print("No video files found.")
        return []
    print(f"Ingesting {len(files)} file(s)", flush=True)
    version = analysis_version()
    todo: list[tuple[Path, Probe, str]] = []
    fps_out = []
    for f in files:
        try:
            info = probe(f)
        except Exception as e:  # noqa: BLE001 - a bad file shouldn't stop the batch
            print(f"  ! skipped {f.name}: {e}")
            continue
        fp = fingerprint(f)
        fps_out.append(fp)
        known = catalog.clip(fp)
        if known and known["analysis_version"] == version:
            if known["path"] != str(f):
                catalog.update_path(fp, str(f))
                print(f"  · {f.name}: already indexed (moved/renamed, path updated)")
            continue
        todo.append((f, info, fp))
    skipped = len(fps_out) - len(todo)
    if skipped:
        print(f"  · {skipped} already indexed, {len(todo)} new")
    if not todo:
        return fps_out

    print(f"  · making {len(todo)} proxies, {cfg.proxy_workers} at a time", flush=True)
    with ThreadPoolExecutor(cfg.proxy_workers) as ex:
        list(ex.map(lambda t: A.make_proxy(t[0], t[1], ClipCache(cache_root, t[2]), cfg, quiet=True), todo))

    use_speech = transcribe and A.speech_available()
    if transcribe and not use_speech:
        print("  · speech skipped (install with `uv sync --extra speech`)")
    for n, (f, info, fp) in enumerate(todo, 1):
        print(f"[{n}/{len(todo)}] {f.name}", flush=True)
        clip, rows = analyze_clip(f, info, fp, cache_root, cfg, use_speech)
        catalog.put_clip(clip, rows)
    return fps_out


def analyze_clip(f: Path, info: Probe, fp: str, cache_root: Path, cfg: Config, use_speech: bool):
    cache = ClipCache(cache_root, fp)
    A.step("proxy")
    proxy, wav = A.make_proxy(f, info, cache, cfg)
    crop = A.detect_burnin(proxy, info, cache, cfg)
    scale = cfg.proxy_height / info.height
    crop_rows = (round(crop["top"] * scale), round(crop["bottom"] * scale)) if cfg.crop_burnins else (0, 0)
    A.step("picture")
    shots = A.detect_shots(proxy, info, cache, cfg)
    visual = A.visual_features(proxy, cache, cfg, crop_rows)
    A.step("speech")
    audio = A.audio_features(wav, info.duration, cache, cfg)
    speech = A.transcribe(wav, cache, cfg) if use_speech else []
    cues = A.find_cues(speech, cfg)
    A.step("picture")
    if S.available():
        A.log("subjects: people, faces, points of interest, one per second")
        S.clip_subjects(proxy, visual["desc_t"], cache)
    if E.available():
        A.log("embeddings: SigLIP, one per second")
        desc = E.clip_embeddings(proxy, visual["desc_t"], cache, crop_rows)
    else:
        desc = np.load(cache.path("desc.npy")) if cache.path("desc.npy").exists() else np.zeros((0, 1))
    if D.available():
        A.step("describe")
        D.clip_descriptions(proxy, shots, info.duration, cache, cfg, crop_rows)
    rows = window_rows(shots, visual, audio, cues, desc, cfg)
    luma = np.asarray(visual["luma"])
    hi = np.asarray(visual.get("luma_hi", visual["luma"]))
    unusable = float(((hi < cfg.dark_luma) | (luma > cfg.blown_luma)).mean() * info.duration) if len(luma) else 0.0
    name = resolve(f, info.creation_time, info.model)
    culled = sum(r["cull"] is not None for r in rows)
    A.log(f"{name.day} · {name.camera} · {len(rows)} windows ({culled} culled dark/blown)"
          + (f" · {len(cues)} cues" if cues else ""))
    clip = {
        "fp": fp, "path": str(f), "name": f.name, "day": name.day, "shot_at": name.shot_at,
        "camera": name.camera, "duration": info.duration, "probe": asdict(info), "crop": crop,
        "analysis_version": analysis_version(), "unusable_s": unusable,
    }
    return clip, rows
