"""Analysis stages. Each one caches its result in the clip's cache folder.

Stages: proxy -> shots -> visual features -> audio features -> speech (optional).
"""

from __future__ import annotations

import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from .config import Config
from .media import ClipCache, Probe

PROXY_VERSION = 1
SHOTS_VERSION = 1
VISUAL_VERSION = 3
AUDIO_VERSION = 1
SPEECH_VERSION = 1


_ticks = [0]


def tick() -> None:
    """Something moved on (a step logged, a stretch of video encoded, a clip restored). The worker sends the
    count with its heartbeat, so the server can tell a slow job from a stuck one."""
    _ticks[0] += 1


def ticks() -> int:
    return _ticks[0]


# Which part of indexing is running: "proxy", "picture", "speech" or "describe". The worker sets a hook so the
# live page (and its mesh view) can show what the PI is doing; on the command line nothing listens.
_step_hook = [None]
STEPS = {"proxy": "making the proxy", "picture": "reading pictures", "speech": "speech to text",
         "describe": "describing shots"}


def on_step(hook) -> None:
    _step_hook[0] = hook


def step(name: str) -> None:
    if _step_hook[0] is not None:
        try:
            _step_hook[0](name)
        except Exception:  # noqa: BLE001  a status report must never break indexing
            pass


def log(msg: str) -> None:
    tick()
    print(f"  · {msg}", flush=True)


def run_ticking(cmd: list[str]) -> None:
    """subprocess.run(cmd, check=True) for an ffmpeg command, ticking as it reports progress, so a long encode
    (an hour of 4K) counts as moving. The encode is stopped if this thread is interrupted."""
    cmd = [cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as p:
        try:
            for line in p.stdout:
                if line.startswith("out_time_us="):
                    tick()
        except BaseException:
            p.kill()
            raise
    if p.returncode:
        raise subprocess.CalledProcessError(p.returncode, cmd)


# --- proxy -------------------------------------------------------------------

def proxy_decoder(info: Probe, cfg: Config) -> str:
    """Measured on the M4 Max (Dec 2026, ffmpeg 9):
    - 1080p H.264: CPU decode 46x vs VideoToolbox 10x  -> software
    - 4K HEVC 4:2:2 10-bit (Canon): CPU 4.3x single, flat when parallel; VideoToolbox 2.4x single but
      8.4x with 4 files in parallel -> hardware, and ingest runs several proxies at once."""
    if cfg.proxy_decode != "auto":
        return cfg.proxy_decode
    return "software" if info.codec == "h264" and max(info.width, info.height) <= 2048 else "hardware"


def make_proxy(src: Path, info: Probe, cache: ClipCache, cfg: Config, quiet: bool = False) -> tuple[Path, Path | None]:
    """540p H.264 proxy plus 16 kHz mono WAV, made once. Encoding is always on the media engine."""
    proxy = cache.path("proxy.mp4")
    wav = cache.path("audio.wav") if info.has_audio else None
    if cache.load("proxy", PROXY_VERSION) and proxy.exists() and (wav is None or wav.exists()):
        if not quiet:
            log("proxy: cached")
        return proxy, wav
    decoder = proxy_decoder(info, cfg)
    if not quiet:
        log(f"proxy: 540p ({decoder} decode, VideoToolbox encode)")
    hw = ["-hwaccel", "videotoolbox"] if decoder == "hardware" else []
    cmd = [
        "ffmpeg", "-y", "-v", "error", *hw, "-i", str(src),
        "-map", "0:v:0", "-vf", f"scale=-2:{cfg.proxy_height}:flags=fast_bilinear", "-c:v", "h264_videotoolbox",
        "-b:v", cfg.proxy_bitrate, "-an", str(proxy),
    ]
    if wav is not None:
        cmd += ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)]
    run_ticking(cmd)
    cache.save("proxy", PROXY_VERSION, {"proxy": proxy.name, "wav": wav.name if wav else None})
    return proxy, wav


# --- burned-in bars (timecode / filename overlays, letterbox) -------------------

BURNIN_VERSION = 1
STANDARD_ASPECTS = (16 / 9, 4 / 3, 1.85, 2.39, 9 / 16, 3 / 4, 1.0)


def detect_burnin(proxy: Path, info: Probe, cache: ClipCache, cfg: Config) -> dict:
    """Find dark bands at the top/bottom that stay put through the whole file (the timecode and
    filename strip on stringouts and dailies). Returns the crop in SOURCE pixels: {"top": px, "bottom": px}."""
    cached = cache.load("burnin", BURNIN_VERSION)
    if cached is not None:
        return cached
    import cv2

    cap = cv2.VideoCapture(str(proxy))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    frames = []
    for k in range(cfg.burnin_samples):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * (k + 0.5) / cfg.burnin_samples))
        ok, frame = cap.read()
        if ok:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            frames.append(cv2.resize(gray, (240, gray.shape[0]), interpolation=cv2.INTER_AREA))
    cap.release()
    result = {"top": 0, "bottom": 0}
    if len(frames) >= 5:
        f = np.array(frames, dtype=np.float32)           # samples x rows x 240
        dark = (f < 40).mean(axis=2)                     # near-black fraction per sample and row
        static = (f.std(axis=0) < 10).mean(axis=1)       # fraction of pixels that never change, per row
        # A bar row is either mostly black in nearly every sample (thin text allowed),
        # or unchanging across the file and at least 30% black (thick text / logos). Static alone is not
        # enough: locked-off shots and test patterns have static picture rows too.
        bar = ((dark > 0.6).mean(axis=0) >= 0.7) | ((static > 0.6) & (dark.mean(axis=0) > 0.3))
        h = len(bar)

        def band(indices) -> int:
            size, misses = 0, 0
            for i, r in enumerate(indices):
                if bar[r]:
                    size, misses = i + 1, 0
                else:
                    misses += 1
                    if misses > 3:
                        break
            return size

        bottom = band(range(h - 1, -1, -1))
        top = band(range(h))
        scale = info.height / h
        limit = cfg.burnin_max_frac * h
        top_px = round(top * scale) if cfg.burnin_min_frac * h <= top <= limit else 0
        bot_px = round(bottom * scale) if cfg.burnin_min_frac * h <= bottom <= limit else 0
        if top_px or bot_px:
            # Snap the remaining picture to a standard shape (e.g. 1920x1200 minus a strip -> 1920x1080)
            content = info.height - top_px - bot_px
            for r in STANDARD_ASPECTS:
                target = round(info.width / r / 2) * 2
                if target <= info.height and abs(target - content) <= 0.02 * info.height:
                    extra = content - target
                    if bot_px and top_px:
                        top_px += extra // 2
                        bot_px += extra - extra // 2
                    elif bot_px:
                        bot_px += extra
                    else:
                        top_px += extra
                    break
            result = {"top": max(0, top_px), "bottom": max(0, bot_px)}
    cache.save("burnin", BURNIN_VERSION, result)
    return result


# --- shots -------------------------------------------------------------------

def detect_shots(proxy: Path, info: Probe, cache: ClipCache, cfg: Config) -> list[tuple[float, float]]:
    cached = cache.load("shots", SHOTS_VERSION)
    if cached is not None:
        log(f"shots: cached ({len(cached)})")
        return [tuple(s) for s in cached]
    from scenedetect import ContentDetector, detect

    log("shots: detecting cuts")
    scenes = detect(str(proxy), ContentDetector(threshold=cfg.shot_threshold, min_scene_len=int(cfg.min_shot_s * info.fps)))
    shots = [(s.seconds, e.seconds) for s, e in scenes]
    if not shots:
        shots = [(0.0, info.duration)]
    cache.save("shots", SHOTS_VERSION, shots)
    log(f"shots: {len(shots)}")
    return shots


# --- visual features -----------------------------------------------------------

DESC_THUMB = (24, 14)


def frame_descriptor(frame_bgr) -> np.ndarray:
    """Cheap visual fingerprint for spotting near-identical takes: a tiny grayscale layout plus a
    colour histogram, each L2-normalised so cosine similarity is 0.5*layout + 0.5*colour.
    (Stand-in until SigLIP/CLIP embeddings, which also enable text search.)"""
    import cv2

    small = cv2.resize(frame_bgr, (64, 36), interpolation=cv2.INTER_AREA)
    gray = cv2.resize(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), DESC_THUMB, interpolation=cv2.INTER_AREA)
    g = gray.astype(np.float32).ravel()
    g -= g.mean()
    g /= np.linalg.norm(g) + 1e-6
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [4, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
    hist = np.sqrt(hist / (hist.sum() + 1e-6))
    hist /= np.linalg.norm(hist) + 1e-6
    return (np.concatenate([g, hist]) / np.sqrt(2)).astype(np.float16)


def visual_features(proxy: Path, cache: ClipCache, cfg: Config, crop_rows: tuple[int, int] = (0, 0)) -> dict:
    """Per-sample motion (frame difference), sharpness (Laplacian variance) and brightness at
    analysis_hz, plus one visual descriptor per second (saved to desc.npy).
    crop_rows excludes burned-in bars (proxy rows at top, bottom) so changing timecode digits
    don't count as motion."""
    cached = cache.load("visual", VISUAL_VERSION)
    if cached is not None and cache.path("desc.npy").exists() and tuple(cached.get("crop_rows", (0, 0))) == tuple(crop_rows):
        log("visual: cached")
        return cached
    import cv2

    log("visual: motion, sharpness, brightness, descriptors")
    cap = cv2.VideoCapture(str(proxy))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, round(fps / cfg.analysis_hz))
    times, motion, sharp, luma, luma_hi = [], [], [], [], []
    descs, desc_t = [], []
    prev = None
    next_desc = 0.0
    i = 0
    top, bottom = crop_rows
    while True:
        if not cap.grab():
            break
        t = i / fps
        if i % step == 0:
            ok, frame = cap.retrieve()
            if not ok:
                break
            if top or bottom:
                frame = frame[top: frame.shape[0] - bottom]
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            h, w = gray.shape
            centre = gray[h // 6: 5 * h // 6, w // 6: 5 * w // 6]
            # Focus relative to contrast: raw Laplacian variance falls with exposure, which would
            # mark every well-focused night shot (campfire, string lights) as blurry.
            sharp.append(float(cv2.Laplacian(centre, cv2.CV_64F).var() / (centre.astype(np.float32).var() + 25.0)))
            small = cv2.resize(gray, (192, int(192 * h / w)), interpolation=cv2.INTER_AREA).astype(np.float32)
            # Motion relative to contrast, for the same reason
            motion.append(float(np.mean(np.abs(small - prev)) / (small.std() + 5.0)) if prev is not None else 0.0)
            luma.append(float(np.median(small)))
            luma_hi.append(float(np.percentile(small, 98)))
            prev = small
            times.append(t)
            if t >= next_desc:
                descs.append(frame_descriptor(frame))
                desc_t.append(t)
                next_desc += 1.0
        i += 1
    cap.release()
    if len(motion) > 1:
        motion[0] = motion[1]
    np.save(cache.path("desc.npy"), np.array(descs, dtype=np.float16).reshape(len(descs), -1))
    result = {"t": times, "motion": motion, "sharp": sharp, "luma": luma, "luma_hi": luma_hi, "desc_t": desc_t,
              "crop_rows": list(crop_rows)}
    cache.save("visual", VISUAL_VERSION, result)
    return result


# --- audio features --------------------------------------------------------------

def audio_features(wav: Path | None, duration: float, cache: ClipCache, cfg: Config) -> dict:
    """Loudness (dBFS) and onset strength per analysis sample. Silent if the clip has no audio."""
    n = int(duration * cfg.analysis_hz) + 1
    if wav is None:
        return {"t": [i / cfg.analysis_hz for i in range(n)], "rms_db": [-90.0] * n, "onset": [0.0] * n}
    cached = cache.load("audio", AUDIO_VERSION)
    if cached is not None:
        log("audio: cached")
        return cached
    log("audio: loudness and onsets")
    with wave.open(str(wav), "rb") as w:
        rate = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    hop = int(rate / cfg.analysis_hz)
    frames = len(x) // hop
    x = x[: frames * hop].reshape(frames, hop)
    rms = np.sqrt(np.mean(x**2, axis=1) + 1e-12)
    rms_db = 20 * np.log10(rms)
    # Onset: rise in loudness compared with the previous half second (cheers, impacts, splashes)
    k = max(1, int(cfg.analysis_hz / 2))
    base = np.convolve(rms_db, np.ones(k) / k, mode="full")[: len(rms_db)]
    onset = np.clip(rms_db - np.roll(base, 1), 0, None)
    result = {
        "t": [i / cfg.analysis_hz for i in range(frames)],
        "rms_db": rms_db.round(2).tolist(),
        "onset": onset.round(2).tolist(),
    }
    cache.save("audio", AUDIO_VERSION, result)
    return result


# --- speech --------------------------------------------------------------------

def speech_available() -> bool:
    try:
        import mlx_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def transcribe(wav: Path | None, cache: ClipCache, cfg: Config) -> list[dict]:
    """Whisper on the clip's audio. Returns segments with start, end, text and any cue labels."""
    if wav is None:
        return []
    cached = cache.load("speech", SPEECH_VERSION)
    if cached is not None:
        log(f"speech: cached ({len(cached)} segments)")
        return cached
    import mlx_whisper

    log(f"speech: transcribing with {cfg.whisper_model.split('/')[-1]}")
    out = mlx_whisper.transcribe(
        str(wav), path_or_hf_repo=cfg.whisper_model, condition_on_previous_text=False, verbose=None,
    )
    segs = []
    for s in out.get("segments", []):
        if s.get("no_speech_prob", 0) > cfg.no_speech_max:
            continue
        text = s["text"].strip()
        if text:
            segs.append({"start": float(s["start"]), "end": float(s["end"]), "text": text})
    cache.save("speech", SPEECH_VERSION, segs)
    log(f"speech: {len(segs)} segments")
    return segs


def find_cues(segments: list[dict], cfg: Config) -> list[dict]:
    """Label transcript segments that contain moment cues (praise, firsts, excitement, bookmarks)."""
    cues = []
    for s in segments:
        low = s["text"].lower()
        for label, pat in cfg.cue_patterns.items():
            if re.search(pat, low):
                cues.append({**s, "cue": label})
                break
    return cues
