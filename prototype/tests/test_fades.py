"""Fades from and to black: the picture, the sound, the end card on top, and the Premiere and Final Cut files."""

import json
import math
import xml.etree.ElementTree as ET
from fractions import Fraction
from urllib.parse import unquote

import numpy as np
import pytest
from test_endcard import CFG, H, W, ff, make_card

from campmemories import endcard as EC
from campmemories import fades as F
from campmemories.media import probe
from campmemories.render import render, to_fcpxml, to_xmeml

FPS = 30000 / 1001


def make_clip(path, full_range=False, seconds=4, rate="30000/1001"):
    r = "pc" if full_range else "tv"
    ff("-f", "lavfi", "-i", f"color=white:s={W}x{H}:r={rate}:d={seconds}", "-f", "lavfi", "-i", f"sine=440:d={seconds}",
       "-vf", f"scale=out_range={r}:out_color_matrix=bt709,format={'yuvj420p' if full_range else 'yuv420p'}",
       "-c:v", "hevc_videotoolbox", "-b:v", "4M", "-color_range", r, "-colorspace", "bt709", "-c:a", "aac", path)
    return path


def make_plan(clip, shots, fades=None, card=None, music=None):
    """`shots` in seconds, or in frames when cut to music."""
    clips, at = [], 0.2
    for s in shots:
        d = s / FPS if music else s
        clips.append({"fp": "f" * 16, "src_in": at, "src_out": at + d, **({"out_frames": s, "camp_gain": 0.5} if music else {})})
    length = sum(shots) / FPS if music else sum(shots)
    e = {"clips": clips, "length": length, "output": {"width": W, "height": H, "fps_num": 30000, "fps_den": 1001},
         "sources": {"f" * 16: {"path": str(clip), "name": clip.name, "probe": probe(clip).__dict__,
                                "crop": {"top": 0, "bottom": 0}}}}
    if music:
        e["music"] = {"path": str(music), "start": 1.0, "length": length, "track_duration": 20.0, "tempo": 120, "fade_s": 1.5}
    if card:
        e["end_card"] = card
    if fades:
        e["fades"] = F.plan(*fades, length, CFG, music=bool(music), card=bool(card))
        if music and fades[1]:
            e["music"]["fade_s"] = e["fades"]["sound_out_s"]
    return e


def look(video):
    """The brightness of every frame's top left corner, and the sound's level in tenths of a second."""
    raw = ff("-i", video, "-vf", "crop=64:64:0:0,scale=8:8:in_range=auto:out_range=pc,format=gray", "-f", "rawvideo", "-")
    pcm = np.frombuffer(ff("-i", video, "-vn", "-ac", 1, "-ar", 8000, "-f", "s16le", "-"), np.int16).astype(float)
    n = len(pcm) // 800
    return np.frombuffer(raw, np.uint8).reshape(-1, 64).mean(1), np.sqrt((pcm[: n * 800].reshape(n, 800) ** 2).mean(1))


def test_the_plan():
    p = lambda a, b, n=60, **k: F.plan(a, b, n, CFG, **{"music": False, "card": False, **k})
    assert p(0, 0) is None and p(1, 0) == {"in_s": 1, "out_s": 0, "sound_out_s": 0}
    assert p(0, 2)["sound_out_s"] == 2 and p(0, 0.5, music=True)["sound_out_s"] == CFG.music_fade_s
    assert p(0, 1, music=True, card=True)["sound_out_s"] == CFG.end_card_fade_s
    assert p(2, 2, 3) == {"in_s": 1.5, "out_s": 1.5, "sound_out_s": 1.5}      # never more than half the video each


def test_a_fade_carries_on_across_a_cut():
    assert F.keys(40, 60, 100, 30, 30) == []                                   # a shot no fade touches
    assert F.keys(0, 20, 100, 30, 0) == [(0, 0.0), (20, 0.66667)]
    assert F.keys(20, 50, 100, 30, 0) == [(20, 0.66667), (30, 1.0), (50, 1.0)]  # goes on where the last shot stopped
    assert F.keys(60, 100, 100, 0, 20, last_black=True) == [(60, 1.0), (79, 1.0), (99, 0.0), (100, 0.0)]


@pytest.mark.parametrize("full_range", [False, True])
def test_black_is_black_and_the_length_stays(tmp_path, full_range):
    clip = make_clip(tmp_path / "a.mov", full_range)
    e = make_plan(clip, [0.7, 1.5, 0.7], (1, 1))      # both fades are longer than the shot they start or end in
    render(e, tmp_path / "f.mp4", CFG)
    render({k: v for k, v in e.items() if k != "fades"}, tmp_path / "p.mp4", CFG)
    (pic, snd), (plain, plain_snd) = look(tmp_path / "f.mp4"), look(tmp_path / "p.mp4")
    assert len(pic) == len(plain) and len(snd) == len(plain_snd)
    assert pic[0] < 3 and pic[-1] < 3 and plain[0] > 250                        # really black, first and last
    assert abs(pic[15] - 128) < 12 and abs(pic[-16] - 128) < 14 and pic[33:-33].min() > 250
    assert (np.diff(pic[:30]) > 0).all() and (np.diff(pic[-30:]) < 0).all()     # no jump at the cuts
    mid = plain_snd[10:18].mean()
    assert snd[0] < mid * 0.12 and snd[-1] < mid * 0.12 and abs(snd[12:16].mean() / mid - 1) < 0.1


def test_the_end_card_stays_bright_over_the_black(tmp_path):
    for full_range in (False, True):
        clip = make_clip(tmp_path / f"a{full_range}.mov", full_range)
        card = EC.load(make_card(tmp_path / "Logo.mov", 1.5), "Logo", CFG)
        e = make_plan(clip, [2, 2], (0.5, 1), card)
        assert e["fades"]["sound_out_s"] == 3
        render(e, tmp_path / "f.mp4", CFG)
        pic, _ = look(tmp_path / "f.mp4")
        assert pic[0] < 3 and pic[-1] < 3 and pic[20:80].min() > 250
        raw = ff("-sseof", "-0.2", "-i", tmp_path / "f.mp4", "-vf", "scale=in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "-")
        last = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)[-1]
        solid = last[H // 2 - 40:H // 2 + 40, W // 2 - 45:W // 2 - 10].mean((0, 1))
        assert np.abs(solid - (230, 40, 30)).max() < 14
        # and without a fade, a card leaves this footage's levels as they are
        render({k: v for k, v in e.items() if k != "fades"}, tmp_path / "c.mp4", CFG)
        assert look(tmp_path / "c.mp4")[0].min() > 250


def test_music_fades_too(tmp_path):
    clip, song = make_clip(tmp_path / "a.mov"), tmp_path / "song.wav"
    ff("-f", "lavfi", "-i", "sine=880:d=20", song)
    render(make_plan(clip, [40, 40, 40], (1, 2), music=song), tmp_path / "f.mp4", CFG)
    pic, snd = look(tmp_path / "f.mp4")
    assert len(pic) == 120 and pic[0] < 3 and pic[-1] < 3
    top = snd.max()
    assert snd[0] < top * 0.12 and snd[-1] < top * 0.12 and snd[14:19].min() > top * 0.8 and snd[29] < top * 0.75


@pytest.mark.parametrize("with_music", [False, True])
@pytest.mark.parametrize("rate", ["30000/1001", "60"])
def test_the_editing_files_carry_the_same_fades(tmp_path, with_music, rate):
    clip = make_clip(tmp_path / "a.mov", rate=rate)
    song = tmp_path / "song.wav"
    shots = [20, 45, 25] if with_music else [0.7, 1.5, 0.8]
    e = make_plan(clip, shots, (1, 1), EC.load(make_card(tmp_path / "Logo.mov", 1), "Logo", CFG), song if with_music else None)
    info = probe(clip)
    src_fps = info.fps_num / info.fps_den

    seq = ET.fromstring(to_xmeml(e, "x").split("<!DOCTYPE xmeml>")[1]).find("sequence")
    total = int(seq.findtext("duration"))
    base, over = seq.findall("media/video/track")
    levels = {}
    for item in base.findall("clipitem"):
        start, begin, end = (int(item.findtext(k)) for k in ("start", "in", "out"))
        (effect,) = [f for f in item.findall("filter/effect") if f.findtext("effectid") == "opacity"]
        for k in effect.iter("keyframe"):
            assert begin <= int(k.findtext("when")) <= end
            levels[start + (int(k.findtext("when")) - begin) / src_fps * FPS] = float(k.findtext("value"))
    want = lambda f: 100 * min(1, f / 30, max(0, (total - 1 - f) / 30))
    assert min(levels) == 0 and all(abs(v - want(f)) < 4 for f, v in levels.items())
    assert not [f for f in over.iter("effect") if f.findtext("effectid") == "opacity"]           # the card stays
    if with_music:
        (track,) = [c for c in seq.iter("clipitem") if c.get("id") == "clipitem-music"]
        ks = [(int(k.findtext("when")), float(k.findtext("value"))) for k in track.iter("keyframe")]
        assert ks[0] == (30, 0) and ks[-1] == (30 + total, 0)

    text = to_fcpxml(e, "x")
    (tmp_path / "x.fcpxml").write_text(text)
    spine = ET.fromstring(text.split("<!DOCTYPE fcpxml>")[1]).find(".//spine")
    sec = lambda s: Fraction(s.rstrip("s"))
    seen = {}
    for c in spine:
        blend = c.find("adjust-blend")
        assert [x.tag for x in c][:2] == ["adjust-blend", "adjust-volume"]                       # Apple's order
        for k in blend.iter("keyframe"):
            t = sec(k.get("time")) - sec(c.get("start"))
            assert 0 <= t <= sec(c.get("duration"))
            seen[float((sec(c.get("offset")) + t) * 30000 / 1001)] = 100 * float(k.get("value"))
        assert all(math.isfinite(float(k.get("value")[:-2])) for k in c.find("adjust-volume").iter("keyframe"))
    assert all(abs(v - want(f)) < 4 for f, v in seen.items()) and min(seen.values()) == 0
    assert all(c.find("adjust-blend") is None for c in spine.iter() if c.get("lane"))
    assert json.dumps(e["fades"])


def test_no_fades_leaves_the_files_as_they_were(tmp_path):
    e = make_plan(make_clip(tmp_path / "a.mov"), [1, 1])
    assert "opacity" not in to_xmeml(e, "x") and "adjust-" not in to_fcpxml(e, "x")


def test_an_ampersand_is_written_the_way_premiere_reads(tmp_path):
    """Premiere opens an empty project for a file with a path that has %26 in it."""
    (tmp_path / "Tom & Jerry").mkdir()
    clip = make_clip(tmp_path / "Tom & Jerry" / "a & b.mov")
    card = EC.load(make_card(tmp_path / "Logo & Co.mov", 1), "A&B Logo", CFG)
    text = to_xmeml(make_plan(clip, [1, 1], card=card), "Fun & Games")
    r = ET.fromstring(text.split("<!DOCTYPE xmeml>")[1])
    urls = [u.text.removeprefix("file://localhost") for u in r.iter("pathurl")]
    assert "%26" not in text and [unquote(u) for u in urls] == [str(clip.resolve()), str((tmp_path / "Logo & Co.mov").resolve())]
    assert {"Fun and Games", "a and b.mov", "A and B Logo"} <= {n.text for n in r.iter("name")}
