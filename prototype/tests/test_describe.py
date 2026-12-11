"""Describing (describe.py), without the model: which pieces get described, which frames, reading the answer,
and that the descriptions reach the server as their own layer."""
import json
import subprocess

from campmemories import describe as D
from campmemories.config import Config
from campmemories.media import ClipCache
from campmemories.worker import results_for


def test_segments_split_long_shots_and_skip_flashes():
    cfg = Config()
    segs = D.segments([(0, 0.4), (0.4, 10), (10, 41)], 41, cfg)
    assert segs[0] == (0.4, 10)                                     # a 0.4 s flash frame isn't described
    assert segs[1:] == [(10, 20.333), (20.333, 30.667), (30.667, 41)]  # 31 s in three equal pieces, each <= 15 s
    assert D.segments([], 7, cfg) == [(0, 7)]                       # no shots found: the clip is one shot


def test_frames_are_spread_inside_the_shot():
    ts = D.frame_times(10, 20, 3)
    assert ts[0] > 10 and ts[-1] < 20 and abs(ts[1] - 15) < 1e-9
    assert D.frame_times(0, 2, 1) == [0.2]


def test_reading_the_answer():
    raw = 'Sure:\n```json\n{"description": "Kids paddle canoes.", "activity": "canoeing", "people": 6, ' \
          '"setting": "lake", "time_of_day": "day", "text": null, "score": 5}\n```'
    d = D.parse(raw)
    assert d == {"description": "Kids paddle canoes.", "activity": "canoeing", "setting": "lake", "people": "6",
                 "time_of_day": "day", "text": ""}                  # only known fields, as strings; no score
    assert D.parse("I can't tell") is None and D.parse('{"activity": "x"}') is None and D.parse("{oops}") is None


def test_descriptions_go_to_the_server_as_their_own_layer(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=960x540:d=4:r=30",
                    "-c:v", "h264_videotoolbox", str(clip)], check=True)
    cache = ClipCache(tmp_path / "cache", "fp1")
    seen = []

    def fake(images, cfg):
        seen.append([im.size for im in images])
        return {k: f"{k}!" for k in D.FIELDS}, "{}"

    monkeypatch.setattr(D, "describe_one", fake)
    out = D.clip_descriptions(clip, [(0, 2), (2, 4)], 4, cache, Config())
    assert [(r["start"], r["end"]) for r in out] == [(0, 2), (2, 4)] and out[0]["activity"] == "activity!"
    assert seen == [[(768, 432)] * 3] * 2                           # three frames each, scaled to 768 wide
    # Cached: asking again doesn't run the model
    seen.clear()
    assert D.clip_descriptions(clip, [(0, 2), (2, 4)], 4, cache, Config()) == out and seen == []
    r = results_for({"analysis_version": "v", "fp": "fp1", "path": "/x"}, [], cache)
    assert r["describe"]["data"] == out and r["describe"]["version"].endswith("@1")
    assert json.dumps(r)                                            # all plain JSON
