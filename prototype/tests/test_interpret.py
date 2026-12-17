"""Brief v3 parsing and checking (no model is loaded)."""

import json

from campmemories import interpret

KW = {"fire pit": 130, "waterfront": 256}


def good():
    return {"shape": [{"part": "dusk", "share": 0.3, "pace": "slow"}, {"part": "fun", "share": 0.7, "pace": "fast"}],
            "look_for": [{"text": "campfire", "weight": 2, "keyword": "Fire Pit"}], "first": "dusk", "last": None,
            "avoid": [{"text": "rain", "strict": False}], "mood": "calm", "pace": "medium", "only": ["waterfront"],
            "footage_hints": [{"kind": "week", "text": "week 2"}], "assumed": [], "couldnt_promise": [],
            "couldnt_use": []}


def test_parse_strips_thinking_and_fences():
    text = "<think>hmm {not this}</think>```json\n" + json.dumps(good()) + "\n```"
    assert interpret.parse(text) == good()
    assert interpret.parse("no json here") is None


def test_good_brief_has_no_problems():
    assert interpret.problems(good(), KW) == []
    assert interpret.keywords_used(good()) == {"fire-pit", "waterfront"}


def test_problems_found():
    b = good()
    b["mood"] = "cozy"
    b["only"] = ["color war"]
    b["shape"][0]["share"] = 0.6
    b["look_for"].append({"text": "x", "weight": 1, "keyword": "made up"})
    p = interpret.problems(b, KW)
    assert any("cozy" in x for x in p) and any("color war" in x for x in p)
    assert any("1.30" in x for x in p) and any("made up" in x for x in p)
    assert interpret.problems(None, KW) == ["not valid JSON"]


# --- the editor's reading: guards, retry, cache, and what the editor does with it ---------------------------

def test_guard_fixes_what_the_8b_gets_wrong():
    """From the round-3 review: a camp name put in "only", keywords linked though the person never named them,
    a boys/girls filter not flagged, form settings listed as unusable, a #tag left out."""
    kw = {"Camp North": 900, "big weekend": 40, "color war": 60, "fire pit": 130, "sunset": 20}
    raw = {**good(), "only": ["Camp North"], "mood": "cozy", "pace": "quick",
           "shape": [{"part": "a", "share": 2, "pace": "slow"}, {"part": "b", "share": 2, "pace": "zoom"}],
           "look_for": [{"text": "color war games", "weight": 3, "keyword": "color war"},
                        {"text": "the big weekend", "weight": 1, "keyword": "big weekend"},
                        {"text": "campfire", "weight": 0.1, "keyword": "fire pit"}],
           "couldnt_use": ["Edit for: Horizontal, with a vertical copy too", "make it pop"],
           "couldnt_promise": []}
    b, fixes = interpret.guard(raw, kw, "Color War", "for the girls' cabins", "color war at the #fire-pit, #sunset",
                               only=[])
    assert b["only"] == [] and any("Only" in f for f in fixes)                       # never the model's "only"
    linked = {w["text"]: w["keyword"] for w in b["look_for"]}
    assert linked["color war games"] == "color war"                                   # named in the Title
    assert linked["the big weekend"] is None                                          # never written
    assert linked["campfire"] == "fire pit"                                           # written as #fire-pit
    assert linked["#sunset"] == "sunset"                                              # a #tag the model left out
    assert [w["weight"] for w in b["look_for"][:3]] == [2.0, 1.0, 0.5]                # held to 0.5-2
    assert b["couldnt_use"] == ["make it pop"]                                        # no form settings
    assert any("girls" in x for x in b["couldnt_promise"])                            # who's in the shot
    assert [p["share"] for p in b["shape"]] == [0.5, 0.5] and b["shape"][1]["pace"] == "medium"
    assert b["mood"] == "upbeat" and b["pace"] == "medium"


def test_read_retries_once_caches_and_gives_up(tmp_path, monkeypatch):
    answers = ["{not json", json.dumps(good())]
    calls = []

    def fake(system, user, n, retry):
        calls.append(retry)
        return answers[len(calls) - 1]
    args = ("Title", "desc", "campfire #fire-pit", 30, "horizontal", KW, [])
    b, notes = interpret.read(*args, cache_dir=tmp_path, log=lambda m: None, generate=fake)
    assert notes["tries"] == 2 and calls == [None, "{not json"] and b["look_for"][0]["keyword"] == "fire pit"
    b2, notes2 = interpret.read(*args, cache_dir=tmp_path, log=lambda m: None, generate=lambda *a: 1 / 0)
    assert b2 == b and notes2["cached"]                                               # the variants reuse it
    none, notes3 = interpret.read("T", "d", "other", 30, "horizontal", KW, [], cache_dir=tmp_path,
                                  log=lambda m: None, generate=lambda *a: "nope")
    assert none is None and notes3["failed"] and notes3["tries"] == 2


def test_model_interpreter_falls_back_to_simple(tmp_path, monkeypatch):
    from campmemories import brief as B
    monkeypatch.setattr(interpret, "available", lambda: True)
    monkeypatch.setattr(interpret, "read", lambda *a, **k: (None, {"failed": True, "seconds": 3}))
    b = B.interpret("end at the campfire", "model", title="T", cache_dir=tmp_path, log=lambda m: None)
    assert b["interpreter"] == "simple" and b["last"] == "the campfire" and "no usable answer" in b["read"]["by"]


def test_from_v3_gives_the_matcher_words_tags_first_and_last():
    from campmemories import brief as B
    v3, _ = interpret.guard(good(), KW, "", "", "campfire at the #fire-pit", only=[])
    b = B.from_v3({**v3, "last": "kids asleep"}, "campfire at the #fire-pit")
    assert [w["text"] for w in b["wants"]] == ["campfire", "#fire-pit", "dusk", "kids asleep"]
    assert b["first"] == "dusk" and b["shape"][0]["pace"] == "slow" and b["avoid"][0]["text"] == "rain"
    assert b["interpreter"] == "model" and b["version"] == 3


def test_avoid_drops_never_and_lowers_the_rest(tmp_path):
    from campmemories import brief as B
    from campmemories.analyze import SPEECH_VERSION
    from campmemories.config import Config
    from campmemories.media import ClipCache
    cfg = Config()
    ClipCache(tmp_path, "f").save("speech", SPEECH_VERSION, [
        {"start": 0.0, "end": 2.0, "text": "it's raining again"}, {"start": 10.0, "end": 12.0, "text": "I miss home"}])
    scored = [{"fp": "f", "start": a, "end": a + 4, "score": 1.0, "desc": None} for a in (0.0, 10.0, 20.0)]
    brief = {"avoid": [{"text": "raining", "strict": False}, {"text": "miss home", "strict": True}]}
    kept, hit = B.avoid(brief, scored, tmp_path, cfg, log=lambda m: None)
    assert [m["start"] for m in kept] == [0.0, 20.0] and hit == {"raining": 1, "miss home": 1}
    assert kept[0]["score"] < 1.0 and kept[1]["score"] == 1.0 and kept[0]["avoided"] == ["raining"]
    # a soft Avoid never pushes down a moment the Prompt wants as much (flashlights vs campfire at night)
    wanted = [{"fp": "f", "start": 0.0, "end": 4.0, "score": 2.0, "desc": None,
               "prompt": {"phrase": "campfire", "how": "picture", "strength": 1.0}}]
    kept, hit = B.avoid({"avoid": [{"text": "raining", "strict": False}]}, wanted, tmp_path, cfg, log=lambda m: None)
    assert kept[0]["score"] == 2.0 and hit == {"raining": 0}


def test_shape_orders_picks_into_parts_and_paces_them():
    from campmemories import brief as B
    from campmemories.config import Config
    cfg = Config()

    def pick(t, parts, must=None):
        m = {"start": t, "end": t + 10, "_parts": parts, **({"_must": must} if must else {})}
        return {"fp": "f", "src_in": t, "src_out": t + 3, "_m": m}
    # capture order: bedtime-ish shots early in the day list, dusk ones later; the shape wants dusk first
    picked = [pick(0, [0, 1]), pick(20, [0, 1]), pick(40, [1, 0]), pick(60, [1, 0]), pick(80, [0, 0], "last")]
    brief = {"shape": [{"part": "dusk", "share": 0.5, "pace": "slow"}, {"part": "bedtime", "share": 0.5, "pace": "fast"}],
             "pace": "medium", "first": None, "last": "x"}
    feats = lambda fp: (None, None)  # noqa: E731
    import campmemories.moments as M
    real = M.best_subclip
    M.best_subclip = lambda a, b, v, au, n: (a, a + n)
    try:
        out = B.arrange_for(brief, cfg, feats)(picked)
    finally:
        M.best_subclip = real
    assert [p["src_in"] for p in out] == [40, 60, 0, 20, 80]                       # dusk, then bedtime, then the last
    assert [p["part"] for p in out] == [0, 0, 1, 1, 1]
    slow, fast = out[0]["src_out"] - out[0]["src_in"], out[2]["src_out"] - out[2]["src_in"]
    assert slow > 3 > fast and abs(sum(p["src_out"] - p["src_in"] for p in out) - 15) < 0.6   # total kept
    assert B.arrange_for({"shape": [], "first": None, "last": None}, cfg) is None


def test_guard_softens_avoid_and_broad_keywords_and_stock_lines():
    kw = {"campers": 1800, "fire pit": 130, "waterfront": 256}
    raw = {**good(), "only": [], "look_for": [{"text": "campers", "weight": 2, "keyword": "campers"}],
           "avoid": [{"text": "girls", "strict": True}, {"text": "editorial", "strict": True}],
           "couldnt_promise": ["Cannot make slow motion or follow editing style advice.", "Names: faces aren't recognised"]}
    b, fixes = interpret.guard(raw, kw, "Boys", "", "boys at #campers, not editorial", only=[])
    assert b["look_for"][0]["weight"] == 0.5                                             # broad keyword
    assert [a["strict"] for a in b["avoid"]] == [False, False]                           # no "never" written
    assert b["couldnt_promise"][0] == "Names: faces aren't recognised" and len(b["couldnt_promise"]) == 2
    b2, _ = interpret.guard({**raw, "avoid": [{"text": "rain", "strict": True}]}, kw, "", "", "never rain", only=[])
    assert b2["avoid"][0]["strict"] is True
