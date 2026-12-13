"""Music analysis and beat-aligned cut slots. The track is supplied by the user; nothing is generated."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

import numpy as np

from .config import Config


@dataclass
class Track:
    path: str
    duration: float
    tempo: float
    beats: list[float]      # seconds
    energy: list[float]     # 0..1 rank per beat interval
    downbeat: int           # index (0-3) of the first likely bar start, assuming 4/4


def load_audio(path: str, sr: int = 22050) -> np.ndarray:
    """The track as mono float samples at `sr`, decoded by ffmpeg. libsndfile (librosa's reader) can't open
    M4A/AAC, and librosa 1.0 no longer falls back to another reader, so ffmpeg reads every format."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "1",
                          "-ar", str(sr), "-f", "f32le", "-"], capture_output=True)
    y = np.frombuffer(out.stdout, dtype="<f4")
    if out.returncode or not len(y):
        why = out.stderr.decode(errors="replace").strip().splitlines()
        raise ValueError(f"The music file couldn't be read: {path}" + (f" ({why[-1]})" if why else ""))
    return y.astype(np.float32)


def analyze_track(path: str) -> Track:
    import librosa

    from .moments import rank

    sr = 22050
    y = load_audio(path, sr)
    onset = librosa.onset.onset_strength(y=y, sr=sr)
    _, frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr)
    beats = librosa.frames_to_time(frames, sr=sr)
    if len(beats) < 8:
        raise ValueError("no steady beat found in this track")
    rms = librosa.feature.rms(y=y)[0]
    t = librosa.frames_to_time(np.arange(len(rms)), sr=sr)
    e = np.array([rms[(t >= a) & (t < b)].mean() for a, b in zip(beats[:-1], beats[1:])])
    # Bar starts tend to carry the strongest onsets; pick the best of the four phases
    strength = onset[np.minimum(frames, len(onset) - 1)]
    downbeat = int(np.argmax([strength[k::4].mean() for k in range(4)]))
    return Track(str(path), len(y) / sr, 60 / float(np.median(np.diff(beats))), beats.tolist(), rank(e).tolist(), downbeat)


def choose_section(track: Track, target: float) -> tuple[int, int]:
    """Beat indices (start, end) of the most energetic whole-bar section close to `target` seconds."""
    beat = float(np.median(np.diff(track.beats)))
    n = max(4, round(target / beat / 4) * 4)
    last = len(track.beats) - 1
    starts = [s for s in range(track.downbeat, last, 4) if s + n <= last]
    if not starts:  # track shorter than the target: use every whole bar
        s = track.downbeat
        return s, s + (last - s) // 4 * 4
    e = np.array(track.energy)
    s = max(starts, key=lambda s: e[s:s + n].mean())
    return s, s + n


def cut_slots(track: Track, start: int, end: int, cfg: Config) -> list[tuple[float, float]]:
    """(start, end) track times for each clip. Lengths are 1, 2, 4 or 8 beats so cuts stay aligned
    with the bars; bars louder than the section's middle get the shortest length that fits."""
    beat = float(np.median(np.diff(track.beats)))
    sizes = [k for k in (1, 2, 4, 8) if cfg.music_clip_min_s <= k * beat <= cfg.music_clip_max_s] or [4]
    bar = {i: float(np.mean(track.energy[i:i + 4])) for i in range(start, end, 4)}
    middle = float(np.median(list(bar.values())))
    slots, i = [], start
    while i < end:
        loud = bar[start + (i - start) // 4 * 4] > middle
        k = min(sizes[0] if loud else sizes[min(1, len(sizes) - 1)], end - i)
        slots.append((track.beats[i], track.beats[i + k]))
        i += k
    return slots


def frame_lengths(slots: list[tuple[float, float]], fps: float) -> list[int]:
    """Frames per slot from rounded absolute boundaries, so rounding never accumulates off the beat."""
    t0 = slots[0][0]
    edges = [round((s - t0) * fps) for s, _ in slots] + [round((slots[-1][1] - t0) * fps)]
    return [b - a for a, b in zip(edges, edges[1:])]
