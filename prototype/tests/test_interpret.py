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
