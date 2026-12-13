import json
import subprocess
import wave

import numpy as np
import pytest

from campmemories.cli import main
from campmemories.config import Config
from campmemories.music import Track, analyze_track, choose_section, cut_slots, frame_lengths


def track(n=200, beat=0.5):
    return Track("x.mp3", n * beat, 120, [i * beat for i in range(n)], [0.2] * 100 + [0.9] * 99, 0)


def test_section_is_whole_bars_in_the_loud_half():
    s, e = choose_section(track(), 30)
    assert (e - s) % 4 == 0 and s >= 96 and abs((e - s) * 0.5 - 30) <= 1


@pytest.mark.parametrize("beat", [0.3, 0.35, 0.5, 0.75, 1.0])
def test_slots_lie_on_beats_within_limits(beat):
    cfg, t = Config(), track(beat=beat)
    slots = cut_slots(t, 0, 160, cfg)
    assert slots[0][0] == 0 and slots[-1][1] == t.beats[160]
    for (a, b), nxt in zip(slots, slots[1:]):
        assert b == nxt[0] and a in t.beats
        assert cfg.music_clip_min_s <= b - a <= cfg.music_clip_max_s
        assert round((b - a) / beat) in (1, 2, 4, 8)


def test_frames_do_not_drift():
    fps = 30000 / 1001
    slots = [(i * 0.357, (i + 1) * 0.357) for i in range(100)]
    n = np.cumsum(frame_lengths(slots, fps))
    assert all(abs(k / fps - s[1]) <= 0.5 / fps + 1e-6 for k, s in zip(n, slots))


@pytest.fixture(scope="module")
def click(tmp_path_factory):
    p = tmp_path_factory.mktemp("m") / "click.wav"
    sr = 44100
    y = np.zeros(sr * 40)
    for k in range(80):  # 120 BPM
        i = int(k * 0.5 * sr)
        y[i:i + 2000] += np.sin(np.arange(2000) * 0.1) * np.exp(-np.arange(2000) / 400) * 0.8
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((y * 32767).astype(np.int16).tobytes())
    return p


def test_tempo_and_beats(click):
    t = analyze_track(str(click))
    assert abs(t.tempo - 120) < 4
    assert abs(np.median(np.diff(t.beats)) - 0.5) < 0.02


def test_m4a_tracks_are_read(click, tmp_path):
    """libsndfile can't open M4A/AAC (the Fire edits failed on one); ffmpeg decodes it."""
    m4a = tmp_path / "click.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(click), "-c:a", "aac", "-b:a", "128k", str(m4a)], check=True)
    t = analyze_track(str(m4a))
    assert t.path == str(m4a) and abs(t.tempo - 120) < 4


def test_unreadable_music_says_so(tmp_path):
    bad = tmp_path / "song.m4a"
    bad.write_bytes(b"not audio")
    with pytest.raises(ValueError, match="music file couldn't be read"):
        analyze_track(str(bad))


def test_music_reel_end_to_end(click, tmp_path):
    src = tmp_path / "2026-07-01-ES_1.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30000/1001:d=60",
                    "-f", "lavfi", "-i", "anoisesrc=d=60:a=0.1", "-c:v", "h264_videotoolbox", "-c:a", "aac",
                    str(src)], check=True)
    for mode in ("duck", "mute"):
        out = tmp_path / mode
        assert main(["reel", str(src), "--length", "4", "--no-transcribe", "--music", str(click), "--camp-sound", mode,
                     "--out", str(out), "--cache", str(tmp_path / "cache")]) == 0
        (run,) = out.iterdir()
        edl = json.loads((run / "edl.json").read_text())
        frames = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries",
                                     "stream=nb_read_frames", "-of", "csv=p=0", str(run / "reel.mp4")],
                                    capture_output=True, text=True, check=True).stdout.strip().strip(","))
        assert frames == sum(c["out_frames"] for c in edl["clips"])
        subprocess.run(["xmllint", "--noout", str(run / "reel.fcpxml")], check=True)
        subprocess.run(["xmllint", "--noout", str(run / "reel - Premiere.xml")], check=True)
