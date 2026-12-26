import json
from dataclasses import asdict

import pytest

import numpy as np

from campmemories.catalog import Catalog
from campmemories.config import Config
from campmemories.media import Probe
from campmemories.moments import pool_scores, rank, window_rows, windows
from campmemories.planner import plan_pool
from campmemories.render import placement, snap, to_fcpxml, to_xmeml


def probe(fps_num=30000, fps_den=1001, tc=None, path="/Volumes/Footage/My Clip.mov"):
    return Probe(path, 100.0, 3840, 2160, fps_num, fps_den, True, 48000, None, tc)


def test_rank_spreads_zero_to_one():
    assert list(rank(np.array([5.0, 1.0, 3.0]))) == [1.0, 0.0, 0.5]


def test_long_shots_are_windowed():
    cfg = Config()
    w = windows([(0.0, 3.0), (3.0, 20.0)], cfg)
    assert w[0] == (0.0, 3.0, 0)
    assert all(b - a == cfg.window_s for a, b, i in w[1:])
    assert w[-1][1] == 20.0


def test_drop_frame_timecode():
    # 06:58:19;13 at 29.97 DF: 418 minutes, 2 frames dropped in each minute not divisible by 10
    p = probe(tc="06:58:19;13")
    nominal = ((6 * 60 + 58) * 60 + 19) * 30 + 13
    assert p.timecode_frames() == nominal - 2 * (418 - 41)
    assert probe(tc="01:00:00:00").timecode_frames() == 108000


def _features(n=400):
    t = [i / 4 for i in range(n)]
    return ({"t": t, "motion": [1.0] * n, "sharp": [1.0] * n, "luma": [100.0] * n, "desc_t": []},
            {"t": t, "rms_db": [-20.0] * n, "onset": [0.0] * n})


def _clip(fp, day, dur=100.0, camera="A"):
    return {"fp": fp, "day": day, "shot_at": None, "name": f"{fp}.mov", "duration": dur, "camera": camera}


def _row(fp, start, **kw):
    r = {"fp": fp, "start": float(start), "end": float(start) + 4, "shot": int(start), "motion": 1.0, "sharp": 1.0,
         "loud": -20.0, "onset": 0.0, "luma": 100.0, "camera": "A", "day": "2026-07-01", "cull": None,
         "cue": None, "cue_text": None, "desc": None}
    r.update(kw)
    return r


def test_pool_scores_rank_within_camera():
    cfg = Config()
    rows = [_row("x", i * 5, motion=m, sharp=s, camera=cam)
            for i, (m, s, cam) in enumerate([(1, 100, "gopro"), (2, 200, "gopro"), (10, 1000, "canon"), (20, 2000, "canon")])]
    tops = {r["camera"]: r for r in pool_scores(rows, cfg) if r["sharp_r"] == 1.0}
    # The sharpest clip of each camera ranks top within that camera, whatever its absolute value
    assert tops["gopro"]["sharp"] == 200 and tops["canon"]["sharp"] == 2000


def test_cues_do_not_stack_and_excitement_is_a_nudge():
    cfg = Config()
    vis, aud = _features(80)
    vis["motion"] = [float(i % 7) for i in range(80)]
    aud["rms_db"] = [-20.0 - i % 5 for i in range(80)]
    cues = [{"start": 6.0 + k, "end": 6.5 + k, "text": "Let's go!", "cue": "excitement"} for k in range(5)]
    rows = window_rows([(0.0, 20.0)], vis, aud, cues, np.zeros((0, 1)), cfg)
    for r in rows:
        r.update(fp="x", camera="A")
    scored = pool_scores(rows, cfg)
    assert max(m["score"] for m in scored) <= 1.0 + cfg.cue_boost["excitement"] + 1e-9
    assert sum(m["cue"] is not None for m in scored) >= 1


def test_pool_planner_balances_days_and_skips_used():
    cfg = Config()
    clips = {f"c{i}": _clip(f"c{i}", f"2026-07-0{1 + i % 3}") for i in range(6)}
    rng = np.random.default_rng(0)
    rows = [_row(fp, k * 5, motion=rng.random(), sharp=rng.random() + 1, loud=-20 + rng.random(), day=clips[fp]["day"])
            for fp in clips for k in range(20)]
    scored = pool_scores(rows, cfg)
    f = _features()
    picks, stats = plan_pool(scored, clips, 30, cfg, lambda fp: f)
    total = sum(c["src_out"] - c["src_in"] for c in picks)
    assert 28 <= total <= 31
    assert len({c["day"] for c in picks}) == 3
    assert [c["day"] for c in picks] == sorted(c["day"] for c in picks)
    used = [(c["fp"], c["src_in"], c["src_out"]) for c in picks]
    again, stats2 = plan_pool(scored, clips, 30, cfg, lambda fp: f, used)
    assert stats2["excluded_as_recently_used"] > 0
    assert not any(c["fp"] == u[0] and c["src_in"] < u[2] and c["src_out"] > u[1] for c in again for u in used)


def test_drone_footage_is_capped():
    cfg = Config()
    clips = {f"c{i}": _clip(f"c{i}", f"2026-07-0{1 + i % 3}") for i in range(6)}
    for fp in ("c0", "c1", "c2"):
        clips[fp]["drone"] = True
    rng = np.random.default_rng(1)
    # Drone clips score highest, so without a cap they would fill most of the reel
    rows = [_row(fp, k * 5, motion=rng.random() + (2 if clips[fp].get("drone") else 0), sharp=rng.random() + 1,
                 loud=-20 + rng.random(), day=clips[fp]["day"]) for fp in clips for k in range(20)]
    scored = pool_scores(rows, cfg)
    f = _features()

    def drone_s(picks):
        return sum(c["src_out"] - c["src_in"] for c in picks if clips[c["fp"]].get("drone"))

    free, st = plan_pool(scored, clips, 30, cfg, lambda fp: f)
    assert drone_s(free) > 9 and st["drone_cap_s"] is None
    capped, st = plan_pool(scored, clips, 30, cfg, lambda fp: f, drone_cap_s=6)
    assert drone_s(capped) <= 6 + 1e-6 and st["drone_s"] <= 6 and st["skipped"].get("drone limit")
    assert sum(c["src_out"] - c["src_in"] for c in capped) >= 28      # the rest comes from other cameras
    none, _ = plan_pool(scored, clips, 30, cfg, lambda fp: f, drone_cap_s=0)
    assert drone_s(none) == 0


def test_near_duplicates_are_skipped():
    cfg = Config()
    clips = {"a": _clip("a", "2026-07-01"), "b": _clip("b", "2026-07-01")}
    same = np.ones(16, dtype=np.float16) / 4
    other = np.zeros(16, dtype=np.float16)
    other[0] = 1
    rows = [_row("a", 0, motion=9, sharp=9, loud=-10, desc=same),
            _row("b", 0, motion=8, sharp=8, loud=-11, desc=same),
            _row("b", 50, motion=1, sharp=7, loud=-30, desc=other)]
    f = _features()
    picks, stats = plan_pool(pool_scores(rows, cfg), clips, 6, cfg, lambda fp: f)
    assert ("b", 0.0) not in [(c["fp"], c["src_in"]) for c in picks]
    assert stats["skipped"].get("near-duplicate", 0) >= 1


def test_window_rows_cull_dark():
    cfg = Config()
    vis, aud = _features(80)
    vis["luma"] = [5.0] * 40 + [120.0] * 40
    rows = window_rows([(0.0, 10.0), (10.0, 20.0)], vis, aud, [], np.zeros((0, 1)), cfg)
    assert {r["cull"] for r in rows if r["end"] <= 10} == {"dark"}
    assert all(r["cull"] is None for r in rows if r["start"] >= 10)


def test_catalog_roundtrip_and_reuse():
    cat = Catalog(":memory:")
    p = probe()
    clip = {"fp": "f1", "path": p.path, "name": "My Clip.mov", "day": "2026-07-01", "shot_at": None,
            "camera": "A", "duration": 100.0, "probe": asdict(p), "crop": {"top": 0, "bottom": 0},
            "analysis_version": "x"}
    cat.put_clip(clip, [_row("f1", 0, desc=np.arange(4, dtype=np.float16))])
    m = cat.moments(["f1"])[0]
    assert m["camera"] == "A" and list(m["desc"]) == [0, 1, 2, 3]
    cat.record_edit("e", 10, "/tmp", {}, [{"fp": "f1", "src_in": 1.0, "src_out": 3.0}])
    assert cat.recent_uses(3) == [("f1", 1.0, 3.0)]


def test_fcpxml_rational_times_and_timecode():
    info = probe(tc="01:00:00:00")
    edl = {"output": {"width": 3840, "height": 2160, "fps_num": 30000, "fps_den": 1001},
           "sources": {"f1": {"probe": asdict(info), "crop": {"top": 0, "bottom": 0}}},
           "clips": [{"fp": "f1", "src_in": 1.0, "src_out": 3.0}]}
    xml = to_fcpxml(edl, "Test")
    assert 'frameDuration="1001/30000s"' in xml
    assert f'start="{(108000 + snap(1.0, info)) * 1001}/30000s"' in xml
    assert "file:///Volumes/Footage/My%20Clip.mov" in xml


def test_premiere_xml_cuts_crops_and_music():
    import xml.etree.ElementTree as ET
    a, b = probe(tc="01:00:00:00"), probe(fps_num=25, fps_den=1, path="/Volumes/Footage/B.mp4")
    edl = {"output": {"width": 1920, "height": 1080, "fps_num": 30000, "fps_den": 1001},
           "sources": {"fa": {"probe": asdict(a), "crop": {"top": 0, "bottom": 0}},
                       "fb": {"probe": asdict(b), "crop": {"top": 216, "bottom": 0}}},
           "clips": [{"fp": "fa", "src_in": 1.0, "src_out": 3.0, "out_frames": 60, "camp_gain": 0.2},
                     {"fp": "fb", "src_in": 10.0, "src_out": 12.0, "out_frames": 30, "camp_gain": 0.9,
                      "popup": True},
                     {"fp": "fa", "src_in": 50.0, "src_out": 52.0, "out_frames": 45, "camp_gain": 0.2}],
           "music": {"path": "/Music/song.m4a", "start": 2.0, "length": 4.5, "track_duration": 180.0,
                     "dip": 0.35, "fade_s": 1.0}}
    root = ET.fromstring(to_xmeml(edl, "Week 2 & more"))
    seq = root.find("sequence")
    assert seq.findtext("name") == "Week 2 and more" and seq.findtext("duration") == "135"
    assert seq.findtext("rate/timebase") == "30" and seq.findtext("rate/ntsc") == "TRUE"
    v = seq.findall("media/video/track/clipitem")
    assert [(c.findtext("start"), c.findtext("end")) for c in v] == [("0", "60"), ("60", "90"), ("90", "135")]
    assert v[0].findtext("in") == str(snap(1.0, a)) and v[1].findtext("rate/timebase") == "25"
    assert v[1].findtext("in") == "250" and v[1].findtext("out") == "275"   # 30 frames at 29.97 = 25 at 25 fps
    files = [c.find("file") for c in v]
    assert files[0].findtext("pathurl") == "file://localhost/Volumes/Footage/My%20Clip.mov"
    assert files[0].findtext("timecode/frame") == "108000" and files[2].find("pathurl") is None  # defined once
    # the 4K source is scaled to 1080p; the one with a burn-in bar is cropped and moved up to stay centred
    motion = lambda c: {p.findtext("parameterid"): p.find("value") for p in c.iter("parameter")}
    assert float(motion(v[0])["scale"].text) == 50.0
    m1 = motion(v[1])
    assert abs(float(m1["top"].text) - 10.0) < 1e-6 and abs(float(m1["center"].findtext("vert")) + 0.025) < 1e-6
    tracks = seq.findall("media/audio/track")
    assert [c.find("filter/effect/parameter/value").text for c in tracks[0]] == ["0.20000", "0.90000", "0.20000"]
    music = tracks[1].find("clipitem")
    assert music.findtext("in") == str(round(2.0 * 30000 / 1001)) and music.findtext("end") == "135"
    keys = [(int(k.findtext("when")), float(k.findtext("value"))) for k in music.iter("keyframe")]
    assert (int(music.findtext("in")) + 135, 0.0) == keys[-1] and any(v == 0.35 for _, v in keys)


def test_vertical_window_is_centred_in_the_frame():
    p = placement(probe(), {"top": 0, "bottom": 0}, 1080, 1920, {"x": 0, "y": 0, "w": 1215, "h": 2160})
    assert abs(p["scale"] - 1080 / 1215) < 1e-9 and abs(p["crop_pct"]["right"] - 100 * (3840 - 1215) / 3840) < 1e-9
    assert abs(p["center"][0] - (3840 / 2 - 1215 / 2) * p["scale"] / 3840) < 1e-9 and p["center"][1] == 0


def test_night_shots_with_lights_are_kept():
    cfg = Config()
    vis, aud = _features(80)
    vis["luma"] = [6.0] * 80                      # very dark overall...
    vis["luma_hi"] = [3.0] * 40 + [210.0] * 40    # ...first half nothing lit (pocket), second half a campfire
    rows = window_rows([(0.0, 10.0), (10.0, 20.0)], vis, aud, [], np.zeros((0, 1)), cfg)
    assert {r["cull"] for r in rows if r["end"] <= 10} == {"dark"}
    assert all(r["cull"] is None for r in rows if r["start"] >= 10)


def test_same_scene_depends_on_day_and_pass():
    from campmemories.embed import DIM
    from campmemories.planner import _same_scene
    cfg = Config()

    def pair(sim):
        x, y = np.zeros(DIM, dtype=np.float16), np.zeros(DIM, dtype=np.float16)
        x[0], y[0], y[1] = 1, sim, (1 - sim * sim) ** 0.5
        return {"desc": x}, {"desc": y}

    assert _same_scene(*pair(0.87), True, True, cfg)          # same day, strict: one scene
    assert not _same_scene(*pair(0.87), True, False, cfg)     # relaxed lets it through
    assert _same_scene(*pair(0.92), True, False, cfg)         # but never a near-copy
    assert not _same_scene(*pair(0.92), False, True, cfg)     # same activity, other day is variety
    assert not _same_scene({"desc": np.ones(4)}, pair(0.9)[1], True, True, cfg)  # mixed kinds never compared


def test_soft_dark_moments_are_kept_and_ranked_among_dark():
    cfg = Config()
    day = [_row("x", i * 5, sharp=100 + i, luma=120.0) for i in range(20)]
    night = [_row("x", 200 + i * 5, sharp=1 + i * 0.1, luma=8.0) for i in range(5)]   # far softer than any day shot
    scored = pool_scores(day + night, cfg)
    dark = [m for m in scored if m["dark"]]
    assert len(dark) == 5                                   # none dropped by the focus floor
    assert max(m["sharp_r"] for m in dark) == 1.0           # the sharpest night shot tops the night group
    assert len([m for m in scored if not m["dark"]]) < 20   # daylight still loses its blurriest


def test_dim_people_are_not_culled_but_black_is():
    cfg = Config()
    vis, aud = _features(80)
    vis["luma"] = [3.0] * 80
    vis["luma_hi"] = [2.0] * 40 + [20.0] * 40    # lens cap, then a dim group by firelight
    rows = window_rows([(0.0, 10.0), (10.0, 20.0)], vis, aud, [], np.zeros((0, 1)), cfg)
    assert {r["cull"] for r in rows if r["end"] <= 10} == {"dark"}
    assert all(r["cull"] is None for r in rows if r["start"] >= 10)


def test_night_footage_gets_its_share():
    cfg = Config()
    clips = {f"c{i}": _clip(f"c{i}", "2026-07-01") for i in range(8)}
    rows = []
    for i, fp in enumerate(clips):
        night = i >= 6                                       # 2 of 8 clips are night, and score low
        rows += [_row(fp, k * 10, motion=0.1 if night else 5 + k, loud=-40 if night else -10, sharp=1,
                      luma=8.0 if night else 120.0) for k in range(8)]
    f = _features()
    picks, stats = plan_pool(pool_scores(rows, cfg), clips, 30, cfg, lambda fp: f)
    assert stats["dark_quota"] >= 2
    assert sum(c["dark"] for c in picks) == stats["dark_picked"] >= stats["dark_quota"]


def test_old_folders_move_to_the_new_name(tmp_path):
    """Before the rename the Mac folders were called CCVideoSherpa: they move once, keeping the cache and token,
    unless the old background worker is still installed (service install removes it first)."""
    from campmemories.media import move_old_folders
    lib = tmp_path / "Library"
    (lib / "Caches" / "CCVideoSherpa" / "abc").mkdir(parents=True)
    (lib / "Caches" / "CCVideoSherpa" / "abc" / "probe.json").write_text("{}")
    (lib / "Application Support" / "CCVideoSherpa" / "worker" / "venv" / "bin").mkdir(parents=True)
    (lib / "Application Support" / "CCVideoSherpa" / "worker" / "token").write_text("t")
    (lib / "LaunchAgents").mkdir()
    (lib / "LaunchAgents" / "com.ccvideosherpa.worker.plist").write_text("")
    assert move_old_folders(tmp_path) == []                             # the old worker is still installed
    (lib / "LaunchAgents" / "com.ccvideosherpa.worker.plist").unlink()
    assert len(move_old_folders(tmp_path)) == 2
    assert (lib / "Caches" / "CampMemories" / "abc" / "probe.json").read_text() == "{}"
    assert (lib / "Application Support" / "CampMemories" / "worker" / "token").read_text() == "t"
    assert not (lib / "Application Support" / "CampMemories" / "worker" / "venv").exists()   # rebuilt on install
    assert not (lib / "Caches" / "CCVideoSherpa").exists() and move_old_folders(tmp_path) == []


def test_vertical_crop_goes_to_the_subject_not_the_edge():
    from campmemories.subjects import best_window
    cfg = Config()
    # someone half out of shot at the left edge, the main subject right of centre
    boxes = [[0.0, 0.0, 0.12, 1.0, 0.6, "person"], [0.55, 0.05, 0.25, 0.9, 0.6, "person"],
             [0.62, 0.1, 0.08, 0.15, 0.9, "face"]]
    x, fit = best_window(boxes, 0.316, cfg)
    assert x <= 0.55 and x + 0.316 >= 0.80 and fit > 0.6
    x, fit = best_window([], 0.316, cfg)
    assert abs(x - (1 - 0.316) / 2) < 1e-9 and fit == cfg.vertical_unknown_fit
    assert best_window(boxes, 1.0, cfg) == (0.0, 1.0)


def test_vertical_scores_favour_moments_that_crop_well(tmp_path):
    from campmemories.cli import vertical_scores
    from campmemories.media import ClipCache
    from campmemories.subjects import SUBJECTS_VERSION
    cfg = Config()
    ClipCache(tmp_path, "f1").save("subjects", SUBJECTS_VERSION, {
        "t": [0.0, 1.0, 10.0, 11.0],
        "boxes": [[[0.4, 0.1, 0.2, 0.9, 0.9, "person"]]] * 2               # one person: fits a 9:16 crop
                 + [[[0.05, 0.1, 0.2, 0.9, 0.9, "person"], [0.75, 0.1, 0.2, 0.9, 0.9, "person"]]] * 2})  # far apart
    clips = {"f1": {"probe": asdict(probe()), "crop": {"top": 0, "bottom": 0}}}
    scored = [{"fp": "f1", "start": 0.0, "end": 1.5, "score": 1.0}, {"fp": "f1", "start": 10.0, "end": 11.5, "score": 1.0}]
    vertical_scores(scored, clips, False, tmp_path, cfg, log=lambda m: None)
    assert scored[0]["vfit"] > 0.95 and scored[1]["vfit"] < 0.6 and scored[0]["score"] > scored[1]["score"]


def test_stars_nudge_moment_scores():
    from campmemories.cli import apply_stars
    cfg = Config()
    scored = [{"fp": f, "score": 1.0} for f in ("five", "one", "none", "three")]
    apply_stars(scored, {"five": {"stars": 5}, "one": {"stars": 1}, "none": {"stars": None}, "three": {"stars": 3}}, cfg)
    s = {m["fp"]: m["score"] for m in scored}
    assert s["five"] == 1 + 2 * cfg.star_weight and s["one"] == 1 - 2 * cfg.star_weight and s["none"] == s["three"] == 1.0


def test_simple_interpreter_reads_phrases_and_start_end():
    from campmemories.brief import interpret
    b = interpret("Start on the lake at sunrise, lots of color war; a little archery. Then end at the campfire!")
    assert [(w["text"], w["weight"]) for w in b["wants"]] == [
        ("the lake at sunrise", 1.0), ("color war", 1.5), ("archery", 0.6), ("the campfire", 1.0)]
    assert b["first"] == "the lake at sunrise" and b["last"] == "the campfire" and b["interpreter"] == "simple"
    assert interpret("")["wants"] == [] and interpret("  ")["first"] is None
    assert interpret("and, the, then")["wants"] == []
    import pytest
    with pytest.raises(ValueError):
        interpret("lake", "a-language-model-this-mac-lacks")


def test_prompt_matches_speech_and_sets_first_and_last(tmp_path):
    from campmemories.brief import arrange, interpret, match
    from campmemories.media import ClipCache
    from campmemories.analyze import SPEECH_VERSION
    cfg = Config()
    ClipCache(tmp_path, "f1").save("speech", SPEECH_VERSION, [
        {"start": 10.0, "end": 12.0, "text": "Welcome to Color War!"},
        {"start": 40.0, "end": 42.0, "text": "Everyone to the campfire."}])
    scored = [{"fp": "f1", "start": a, "end": a + 4, "score": 1.0, "desc": None} for a in (0.0, 10.0, 20.0, 40.0)]
    brief = interpret("lots of color war, end at the campfire")
    match(brief, scored, tmp_path, cfg, log=lambda m: None)
    by = {m["start"]: m for m in scored}
    assert by[10.0]["prompt"]["phrase"] == "color war" and "speech" in by[10.0]["prompt"]["how"]
    assert by[10.0]["score"] == 1 + cfg.prompt_weight * 1.5 and by[0.0]["score"] == 1.0
    assert by[40.0]["_must"] == "last" and "_must" not in by[10.0]
    picked = [{"_m": by[a]} for a in (0.0, 10.0, 40.0, 20.0)]
    assert [p["_m"]["start"] for p in arrange(picked)] == [0.0, 10.0, 20.0, 40.0]


def test_tags_in_the_prompt_steer_and_only_filters(tmp_path):
    from campmemories.brief import interpret, match, tag_key
    from campmemories.media import ClipCache
    from campmemories.analyze import SPEECH_VERSION
    cfg = Config()
    b = interpret("Start on #Sunset, only #color-war #Lake, lots of kids jumping at #waterfront; only dancing")
    assert b["only"] == ["color-war", "lake"] and b["first"] == "#sunset" and b["version"] == 3
    assert [(w["text"], w["weight"]) for w in b["wants"]] == [("#sunset", 1.0), ("kids jumping at #waterfront", 1.5)]
    assert b["ignored"] == ["only dancing"]                     # "only" needs a #tag
    assert tag_key("Color War") == tag_key("#color_war") == "color-war"

    ClipCache(tmp_path, "w").save("speech", SPEECH_VERSION, [{"start": 0.0, "end": 2.0, "text": "kids jumping in!"}])
    ClipCache(tmp_path, "x").save("speech", SPEECH_VERSION, [{"start": 0.0, "end": 2.0, "text": "kids jumping in!"}])
    clips = {"s": {"keywords": ["Sunset"]}, "w": {"keywords": ["Waterfront"]}, "x": {"keywords": []}}
    scored = [{"fp": fp, "start": a, "end": a + 4, "score": sc, "desc": None}
              for fp, a, sc in (("s", 0.0, 1.0), ("s", 10.0, 2.0), ("w", 0.0, 1.0), ("w", 20.0, 1.0), ("x", 0.0, 1.0))]
    summary = match(b, scored, tmp_path, cfg, log=lambda m: None, clips=clips)
    by = {(m["fp"], m["start"]): m for m in scored}
    assert by[("s", 0.0)]["prompt"] == {"phrase": "#sunset", "how": "tag", "strength": 1.0}
    assert by[("s", 10.0)]["_must"] == "first" and "_must" not in by[("s", 0.0)]     # equal matches: the better score
    assert by[("w", 0.0)]["prompt"]["how"] == "tag and speech"                      # words heard, in a tagged clip
    assert "prompt" not in by[("w", 20.0)] and "prompt" not in by[("x", 0.0)]       # not heard / not tagged
    assert summary["tags"] == {"#sunset": 1, "kids jumping at #waterfront": 1}


def test_indexing_steps_reach_the_hook_and_never_break_indexing():
    from campmemories import analyze as A
    seen = []
    A.on_step(seen.append)
    try:
        A.step("speech")
        A.on_step(lambda s: 1 / 0)      # a failing status report is ignored
        A.step("describe")
    finally:
        A.on_step(None)
    A.step("picture")                   # nobody listening: nothing happens
    assert seen == ["speech"] and set(A.STEPS) == {"proxy", "picture", "speech", "describe"}


def test_moments_recent_videos_used_are_less_likely():
    from campmemories.cli import cool_down
    cfg = Config()
    scored = [{"fp": "go", "start": a, "end": a + 4, "score": 2.0} for a in (134.0, 140.0, 300.0)] + \
             [{"fp": "cl", "start": 0.0, "end": 4.0, "score": 1.0}]
    assert cool_down(scored, [["go", 137.2, 141.2], ["other", 0, 5]], cfg) == 2   # 134-138 and 140-144 overlap it
    s = {(m["fp"], m["start"]): m["score"] for m in scored}
    assert s[("go", 134.0)] == s[("go", 140.0)] == 2.0 * cfg.recent_weight
    assert s[("go", 300.0)] == 2.0 and s[("cl", 0.0)] == 1.0 and cool_down(scored, [], cfg) == 0


def test_a_copy_with_the_same_title_never_lands_in_the_first_videos_folder(tmp_path):
    from campmemories.worker import video_folder
    assert video_folder(tmp_path, "2026-12-20 Lake", "g1") == "2026-12-20 Lake"
    (tmp_path / "2026-12-20 Lake" / "Lake A").mkdir()
    assert video_folder(tmp_path, "2026-12-20 Lake", "g1") == "2026-12-20 Lake"          # its own later variants
    assert video_folder(tmp_path, "2026-12-20 Lake", "g2") == "2026-12-20 Lake (2)"      # a copy, same day and title
    assert video_folder(tmp_path, "2026-12-20 Lake", "g2") == "2026-12-20 Lake (2)"
    (tmp_path / "2026-12-20 Old").mkdir()
    (tmp_path / "2026-12-20 Old" / "Old A").mkdir()                                      # made before folders were marked
    assert video_folder(tmp_path, "2026-12-20 Old", "g3") == "2026-12-20 Old (2)"


class _FakeClaude:
    """Stands in for anthropic.Anthropic(): answers in order, records what was sent. No network, no cost."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []
        self.beta = self.messages = self

    def create(self, **kw):
        from types import SimpleNamespace as NS
        self.sent.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        stop = "refusal" if a == "refusal" else "end_turn"
        return NS(model="claude-opus-5-5", stop_reason=stop,
                  content=[NS(type="text", text="" if stop == "refusal" else json.dumps(a))],
                  usage=NS(input_tokens=10_000, output_tokens=2_000, cache_read_input_tokens=0,
                           cache_creation_input_tokens=0))


def test_claude_plans_the_cut_from_text_and_the_planner_keeps_its_rules(tmp_path):
    from campmemories import cloud as C
    from campmemories.analyze import SPEECH_VERSION
    from campmemories.describe import DESCRIBE_VERSION
    from campmemories.media import ClipCache
    cfg = Config()
    clips = {f"c{i}": _clip(f"c{i}", f"2026-07-0{1 + i % 3}") for i in range(6)}
    clips["c1"]["drone"] = True
    rng = np.random.default_rng(0)
    rows = [_row(fp, k * 5, motion=rng.random(), sharp=rng.random() + 1, loud=-20 + rng.random(), day=clips[fp]["day"])
            for fp in clips for k in range(20)]
    scored = pool_scores(rows, cfg)
    ClipCache(tmp_path, "c0").save("describe", DESCRIBE_VERSION, {"key": [], "shots": [
        {"start": 0.0, "end": 100.0, "description": "kids paddle canoes on the lake", "activity": "canoeing"}]})
    ClipCache(tmp_path, "c0").save("speech", SPEECH_VERSION, [{"start": 0.0, "end": 100.0, "text": "Paddle harder!"}])
    cands = C.candidates(scored, clips, tmp_path)
    assert len(cands) <= C.CANDIDATES and max(sum(m["fp"] == fp for m in cands) for fp in clips) <= C.PER_CLIP
    drone = next(i for i, m in enumerate(cands) if m["fp"] == "c1")
    canoe = next(i for i, m in enumerate(cands) if m["fp"] == "c0")
    other = next(i for i, m in enumerate(cands) if m["fp"] == "c2")
    fake = _FakeClaude({"picks": [{"id": other, "part": 0, "why": "sets the scene"},
                                  {"id": 9999, "part": 0, "why": "made up"},          # not in the list: ignored
                                  {"id": canoe, "part": 0, "why": "the canoe race"},
                                  {"id": canoe, "part": 0, "why": "twice"},           # repeated: ignored
                                  {"id": drone, "part": 0, "why": "from above"}], "notes": "Built around the lake."})
    told = []
    session = C.Session("sk-ant-test", 25.0, told.append, client=fake)
    got = C.plan(session, {"prompt": "the lake", "wants": []}, cands, clips, tmp_path, "Lake", "", 30, "horizontal",
                 8, False)
    assert got["picks"] == 3 and got["notes"] == "Built around the lake."
    sent = fake.sent[0]
    text = sent["messages"][0]["content"]
    assert "kids paddle canoes" in text and "Paddle harder!" in text and "drone" in text
    assert ".mov" not in text and "/" not in text.split("Candidate moments")[1]   # no file names or paths
    assert sent["model"] == "claude-opus-5-5" and sent["fallbacks"] == "default"
    assert sent["output_config"]["format"]["type"] == "json_schema" and sent["output_config"]["effort"] == "high"
    assert told[0]["usd"] == session.spent == (10_000 * 4 + 2_000 * 20) / 1e6       # reported to the NAS at once
    f = _features()
    picks, stats = plan_pool(scored, clips, 30, cfg, lambda fp: f, drone_cap_s=0,
                             arrange=C.arrange_for({}, cfg))
    names = [c["fp"] for c in picks]
    assert names[0] == "c2" and picks[0]["claude"] == "sets the scene"           # Claude's opener, Claude's why
    assert names[-1] == "c0" and picks[-1]["claude"] == "the canoe race"          # ... and closer; fillers between
    assert "c1" not in names                              # the drone limit still holds against Claude's pick
    assert stats["cloud_chosen"] == 3 and stats["cloud_kept"] == 2
    assert 28 <= sum(c["src_out"] - c["src_in"] for c in picks) <= 31               # the planner filled the rest

    with pytest.raises(C.CloudError, match="declined"):
        C.Session("k", 25.0, client=_FakeClaude("refusal")).ask("x", "s", "u", {}, "low")
    broke = _FakeClaude()
    with pytest.raises(C.CloudError, match="cap"):
        C.Session("k", 0.5, client=broke).ask("x", "s", "u", {}, "low")
    assert broke.sent == []                               # nothing is sent with the month's money gone


def test_claude_reads_the_prompt_once_per_video(tmp_path):
    from campmemories import brief as B
    from campmemories import cloud as C
    answer = {"shape": [{"part": "the race", "share": 1.0, "pace": "fast"}],
              "look_for": [{"text": "canoe race", "weight": 2, "keyword": None}], "first": None, "last": None,
              "avoid": [], "mood": "energetic", "pace": "fast", "only": [], "footage_hints": [], "assumed": [],
              "couldnt_promise": [], "couldnt_use": []}
    fake = _FakeClaude(answer)
    session = C.Session("sk-ant-test", 25.0, client=fake)
    kw = dict(title="Race", length=60, cache_dir=tmp_path / "briefs", log=lambda m: None)
    b = B.claude("the canoe race", session, **kw)
    assert b["interpreter"] == "claude" and b["read"]["by"] == "Claude (cloud)" and b["shape"][0]["part"] == "the race"
    assert fake.sent[0]["output_config"]["effort"] == "medium" and len(fake.sent) == 1
    again = B.claude("the canoe race", C.Session("k", 25.0, client=_FakeClaude()), **kw)   # variant B: cached
    assert again["read"]["cached"] and again["wants"] == b["wants"]
    assert B.claude("other words", C.Session("k", 25.0, client=_FakeClaude("refusal")), **kw) is None
