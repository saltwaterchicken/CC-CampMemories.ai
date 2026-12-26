"""End cards: reading a card's alpha, holding the last shot, and the card in the video and the XML files."""

import json
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from campmemories import endcard as EC
from campmemories.cli import main
from campmemories.config import Config

CFG = Config()
W, H = 640, 360


def ff(*args, **kw):
    return subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True, **kw).stdout


def make_card(path, seconds=2.0, premultiplied=False, w=W, h=H, sound=False, rgb=(230, 40, 30)):
    """A card with a solid square in the middle, half clear on its right side, everything else clear (and black)."""
    img = np.zeros((h, w, 4), np.uint8)
    y0, y1, x0, x1 = h // 2 - 60, h // 2 + 60, w // 2 - 60, w // 2 + 60
    img[y0:y1, x0:x1] = (*rgb, 255)
    img[y0:y1, w // 2:x1, 3] = 128
    if premultiplied:
        img[..., :3] = (img[..., :3].astype(int) * img[..., 3:] // 255).astype(np.uint8)
    one = ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}"]
    if path.suffix == ".png":
        ff(*one, "-i", "-", "-frames:v", 1, path, input=img.tobytes())
        return path
    n = round(seconds * 24)
    ff(*one, "-r", 24, "-i", "-", *(["-f", "lavfi", "-t", seconds, "-i", "sine=1000"] if sound else []),
       "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "prores_ks", "-profile:v", "4444",
       "-pix_fmt", "yuva444p10le", "-colorspace", "bt709", *(["-c:a", "pcm_s16le"] if sound else []), path,
       input=img.tobytes() * n)
    return path


def frame(video, t, w, h):
    raw = ff("-ss", f"{t:.3f}", "-i", video, "-frames:v", 1, "-vf", "scale=in_color_matrix=bt709,format=rgb24",
             "-f", "rawvideo", "-")
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).astype(int)


def differs(a, b):
    """The biggest difference between 20x20 block averages, so encoder noise doesn't count but a card would."""
    blocks = lambda f: f[: len(f) // 20 * 20].reshape(len(f) // 20, 20, -1, 20, 3).mean((1, 3))
    return np.abs(blocks(a) - blocks(b)).max()


def unencoded(edl, monkeypatch):
    """The frames render() would hand to the encoder, one checksum each: exact, with no encoder noise."""
    from campmemories import render as R
    seen, run = [], subprocess.run
    with monkeypatch.context() as m:
        m.setattr(R.subprocess, "run", lambda cmd, **kw: seen.append(cmd) if cmd[0] == "ffmpeg" else run(cmd, **kw))
        R.render(edl, "unused.mp4", CFG)
    cmd = seen[0][: seen[0].index("-map")]
    out = "[vo]" if edl.get("end_card") else "[vc]"
    r = subprocess.run([*cmd, "-map", out, "-f", "framemd5", "-", "-map", "[ao]", "-f", "null", "-"],
                       check=True, capture_output=True, text=True, timeout=60)
    return [line.split(",")[-1].strip() for line in r.stdout.splitlines() if not line.startswith("#")]


@pytest.fixture(scope="module")
def footage(tmp_path_factory):
    d = tmp_path_factory.mktemp("footage")
    clip = d / "2026-07-01-ES_1.mp4"
    looks = ["testsrc2", "mandelbrot", "testsrc", "smptebars", "life=mold=10:life_color=white", "gradients=speed=0.1",
             "rgbtestsrc", "cellauto"]
    parts = []
    for i, look in enumerate(looks):   # eight different-looking 9 s shots
        look += (":" if "=" in look else "=") + f"s={W}x{H}:r=30000/1001"
        parts += ["-f", "lavfi", "-t", 9, "-i", look]
    joined = "".join(f"[{i}:v]hue=h={i * 40},noise=alls=6:allf=t,format=yuv420p,setsar=1[v{i}];" for i in range(8))
    ff(*parts, "-f", "lavfi", "-i", "anoisesrc=d=72:a=0.1", "-filter_complex",
       joined + "".join(f"[v{i}]" for i in range(8)) + "concat=n=8:v=1:a=0[v]", "-map", "[v]", "-map", "8:a",
       "-c:v", "h264_videotoolbox", "-b:v", "6M", "-c:a", "aac", clip)
    return clip


def test_reads_a_cards_alpha(tmp_path):
    a = EC.load(make_card(tmp_path / "a.mov", sound=True), "A", CFG)
    assert (a["alpha"], a["width"], a["fps_num"], a["has_audio"], a["still"]) == ("straight", W, 24, True, False)
    assert abs(a["duration"] - 2) < 0.05
    assert EC.load(make_card(tmp_path / "p.mov", premultiplied=True), "P", CFG)["alpha"] == "premultiplied"
    s = EC.load(make_card(tmp_path / "s.png"), "S", CFG)
    assert s["still"] and s["alpha"] == "straight" and s["duration"] == CFG.end_card_still_s
    ff("-f", "lavfi", "-i", "color=red:s=320x180:d=1", "-c:v", "prores_ks", "-pix_fmt", "yuv422p10le", tmp_path / "o.mov")
    assert EC.load(tmp_path / "o.mov", "O", CFG)["alpha"] == "none"
    (tmp_path / "bad.mov").write_bytes(b"no")
    with pytest.raises(ValueError, match="couldn't be read"):
        EC.load(tmp_path / "bad.mov", "bad", CFG)


def test_the_last_shot_is_held_and_the_length_stays():
    rows = [{"fp": "z", "shot": 0, "start": s, "end": s + 4.0} for s in (10.0, 12.0, 14.0, 16.0)]
    rows += [{"fp": "z", "shot": 1, "start": 20.0, "end": 24.0}]        # the next shot in the same file
    picks = [{"fp": f, "src_in": 0.0, "src_out": 3.0} for f in "abcdef"] + [{"fp": "z", "src_in": 13.0, "src_out": 16.0}]
    length = lambda ps: sum(p["src_out"] - p["src_in"] for p in ps)

    got, _ = EC.hold_last(picks, rows, 7.0, CFG)
    assert abs(length(got) - 21) < 1e-6 and got[-1]["held"] == 7.0
    assert (got[-1]["src_in"], got[-1]["src_out"]) == (13.0, 20.0)       # up to the end of that shot, not past it
    assert picks[-1]["src_out"] == 16.0 and [p["fp"] for p in got[:-1]] == ["a", "b", "c", "d", "e"]
    # footage used elsewhere, a drone limit and half the video each cap it; the opening shot stays
    assert EC.hold_last(picks, rows, 7.0, CFG, used=[("z", 17.0, 19.0)])[0][-1]["src_out"] == 17.0
    assert EC.hold_last(picks, rows, 7.0, CFG, room_s=3.0)[0] == picks
    short, _ = EC.hold_last([picks[0], picks[1], picks[-1]], rows, 9.0, CFG)
    assert short[0] == picks[0] and abs(length(short) - 9) < 1e-6 and short[-1]["held"] <= 4.5
    # a shot that would be left too short to use is trimmed only as far as it can be, or dropped if there's room
    some, _ = EC.hold_last(picks, rows, 5.0, CFG, room_s=5.0)
    left = some[-2]["src_out"] - some[-2]["src_in"]
    assert abs(length(some) - 21) < 1e-6 and left >= CFG.clip_min_s - 1e-6 and 3.0 < some[-1]["held"] <= 5.0
    # with music, only whole slots are joined, so the cuts that stay are still on the beat
    slots = [(i * 3.0, i * 3.0 + 3.0) for i in range(7)]
    got, joined = EC.hold_last(picks, rows, 7.0, CFG, slots=slots)
    assert joined == [*slots[:4], (12.0, 21.0)] and len(got) == 5 and got[-1]["held"] == 9.0


def test_a_card_longer_than_the_video_plays_its_end():
    card = {"duration": 10.0, "still": False}
    assert EC.on_timeline(card, 125, 25.0) == (0, 125, 5.0) and EC.on_timeline(card, 500, 25.0) == (250, 250, 0.0)


@pytest.mark.parametrize("kind", ["straight", "premultiplied", "still"])
def test_card_over_the_end_of_a_video(footage, tmp_path, monkeypatch, kind):
    card = make_card(tmp_path / ("Logo.png" if kind == "still" else "Logo.mov"), seconds=4, sound=kind == "straight",
                     premultiplied=kind == "premultiplied")
    base = ["reel", str(footage), "--length", "14", "--no-transcribe", "--cache", str(tmp_path / "cache")]
    assert main([*base, "--out", str(tmp_path / "out"), "--end-card", str(card), "--export-both"]) == 0
    (run,) = (tmp_path / "out").iterdir()
    edl = json.loads((run / "edl.json").read_text())
    n = edl["length"]
    assert abs(n - 14) < 1.5 and edl["end_card"]["name"] == "Logo"
    # the same cut without the card, for comparison
    plain = tmp_path / "plain.mp4"
    from campmemories.render import render
    render({k: v for k, v in edl.items() if k != "end_card"}, plain, CFG)
    mp4 = run / "reel.mp4"
    during, bare = (frame(f, n - 1, W, H) for f in (mp4, plain))
    cy, cx = H // 2, W // 2
    a, b = unencoded(edl, monkeypatch), unencoded({k: v for k, v in edl.items() if k != "end_card"}, monkeypatch)
    first = EC.on_timeline(edl["end_card"], round(n * 30000 / 1001), 30000 / 1001)[0]
    # the last frame may be held once more, to fill the fraction of a frame the cuts' lengths add up to
    assert len(a) - len(b) in (0, 1) and a[:first] == b[:first]             # not a pixel changes before it starts
    assert len(a) > first + 90 and all(x != y for x, y in zip(a[first + 1:], b[first + 1:]))  # and it's there after
    solid = during[cy - 40:cy + 40, cx - 45:cx - 10].mean((0, 1))
    assert np.abs(solid - (230, 40, 30)).max() < 14                         # its own colour (bt709 all the way)
    half, under = during[cy - 40:cy + 40, cx + 10:cx + 45].mean((0, 1)), bare[cy - 40:cy + 40, cx + 10:cx + 45].mean((0, 1))
    assert np.abs(half - (np.array((230, 40, 30)) + under) / 2).max() < 14  # half card, half footage
    assert differs(during[:80], bare[:80]) < 12                               # the footage shows everywhere else
    end = frame(mp4, n - 0.05, W, H)[cy - 40:cy + 40, cx - 45:cx - 10].mean((0, 1))
    assert differs(during, bare) > 40                                       # and the check can tell
    assert np.abs(end - (230, 40, 30)).max() < 14                           # on screen to the last frame

    tall = frame(run / "reel - Vertical.mp4", n - 1, 1080, 1920)            # scaled to fit, centred, not stretched
    red = np.abs(tall - (230, 40, 30)).max(2) < 25
    ys, xs = np.where(red)
    side = 120 * 1080 / W
    assert abs(np.percentile(ys, 99) - np.percentile(ys, 1) - side) < 12 and abs(np.median(ys) - 960) < 8

    seq = ET.parse(run / "reel - Premiere.xml").getroot().find("sequence")
    tracks = seq.findall("media/video/track")
    c = tracks[1].find("clipitem")
    assert len(tracks) == 2 and c.findtext("end") == seq.findtext("duration") and c.findtext("name") == "Logo"
    assert c.findtext("alphatype") == ("black" if kind == "premultiplied" else "straight")
    assert len(seq.findall("media/audio/track")) == (2 if kind == "straight" else 1)
    fcp = ET.parse(run / "reel.fcpxml").getroot()
    over = [e for e in fcp.iter() if e.get("lane") == "1"]
    assert len(over) == 1 and over[0].tag == ("video" if kind == "still" else "asset-clip")
    assert "End card: Logo (transparent" in (run / "report.md").read_text()


@pytest.mark.parametrize("tags", ["bt709 bt709 bt709 tv", "bt709 bt709 bt709 pc", "smpte170m smpte170m smpte170m tv",
                                  "bt2020nc bt2020 arib-std-b67 tv", "unknown unknown unknown tv"])
def test_the_footages_colour_never_changes(tmp_path, tags):
    """Whatever the footage's colour tags: the frames before the card are identical and the file keeps its tags."""
    space, prim, trc, rng = tags.split()
    src = tmp_path / "f.mkv"
    ff("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r=24:d=1,format=yuv420p,setparams=range={rng}:colorspace={space}:"
       f"color_primaries={prim}:color_trc={trc}", "-c:v", "ffv1", src)
    card = EC.load(make_card(tmp_path / "c.mov", 0.5), "C", CFG)
    out = {"width": W, "height": H, "fps_num": 24, "fps_den": 1}
    _, parts = EC.filters(card, 1, out, 1.0, CFG, EC.colour_tags(src))
    base = "[0:v]fps=24,scale=640:360,setsar=1,format=yuv420p[vc]"
    a, b = tmp_path / "a.mkv", tmp_path / "b.mkv"
    ff("-i", src, "-filter_complex", base, "-map", "[vc]", "-c:v", "ffv1", a)
    ff("-i", src, "-i", card["path"], "-filter_complex", ";".join([base, *parts[:3]]), "-map", "[vo]", "-c:v", "ffv1", b)
    md5 = lambda f: [x.split(b",")[-1] for x in ff("-i", f, "-f", "framemd5", "-").splitlines() if x[:1] != b"#"]
    assert md5(a)[:12] == md5(b)[:12] and md5(a)[13] != md5(b)[13]
    assert EC.colour_tags(a) == EC.colour_tags(b)


@pytest.mark.parametrize("num,den", [(24, 1), (25, 1), (30000, 1001), (60000, 1001)])
def test_the_card_starts_on_its_exact_frame(tmp_path, num, den):
    card = EC.load(make_card(tmp_path / "c.mov", 0.5), "C", CFG)
    out, fps = {"width": W, "height": H, "fps_num": num, "fps_den": den}, num / den
    for frames in (31, 37, 41, 47, 53):
        length = frames / fps
        _, parts = EC.filters(card, 1, out, length, CFG, {k: "unknown" for k in ("color_space", "color_primaries", "color_transfer")})
        raw = ff("-f", "lavfi", "-i", f"color=black:s={W}x{H}:r={num}/{den}:d={length + 1}", "-i", card["path"],
                 "-filter_complex", ";".join(["[0:v]null[vc]", *parts[:3]]), "-map", "[vo]", "-frames:v", frames,
                 "-pix_fmt", "gray", "-f", "rawvideo", "-")
        lit = np.frombuffer(raw, np.uint8).reshape(-1, H, W).max((1, 2)) > 60
        assert int(lit.argmax()) == EC.on_timeline(card, frames, fps)[0], frames


def test_kept_copies(tmp_path):
    a, b = tmp_path / "a.mov", tmp_path / "b.mov"
    a.write_bytes(b"one")
    b.write_bytes(b"two")
    d = tmp_path / "End Cards"
    assert EC.keep_copy(a, d, "Logo") == EC.keep_copy(a, d, "Logo") == d / "Logo.mov"
    assert EC.keep_copy(b, d, "Logo") == d / "Logo (2).mov" and len(list(d.iterdir())) == 2
