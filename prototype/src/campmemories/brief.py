"""The edit's brief: what a video's Prompt asks for, in a fixed shape any interpreter can fill.

An interpreter turns the Prompt into a brief; the rest (matching moments, picking, ordering, the report) only
reads the brief. Today there is one interpreter, "simple" (phrases and start/end words, no language model).
A local or cloud language model can be added later as another interpreter that fills the same brief.

Brief, version 1:
{
  "version": 1, "interpreter": "simple", "prompt": "<as typed>",
  "wants": [{"text": "lake at sunrise", "weight": 1.0}, ...],   # what to look and listen for
  "first": "lake at sunrise" | null,                            # the phrase the video should open on
  "last": "campfire" | null,                                    # ... and end on
  "ignored": ["..."]                                            # parts this interpreter couldn't use
}
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from .config import Config
from .media import ClipCache

BRIEF_VERSION = 1

FIRST = re.compile(r"^(?:start|starting|begin|beginning|open|opening|kick off)(?: (?:it|the video|the edit|things))?"
                   r"(?: (?:on|with|at|by|from))?\s+(.+)$")
LAST = re.compile(r"^(?:end|ending|finish|finishing|close|closing|wrap up|wrap it up)(?: (?:it|the video|the edit|things))?"
                  r"(?: (?:on|with|at|by))?\s+(.+)$")
MORE = re.compile(r"^(?:lots of|a lot of|plenty of|loads of|mostly|more|focus on|especially|tons of)\s+(.+)$")
LESS = re.compile(r"^(?:a little|a bit of|a few|some|maybe|a touch of)\s+(.+)$")
FILLER = re.compile(r"^(?:and|then|also|plus|with|show|include|including|use|get|we want|i want|please)\s+")
STOP = {"the", "a", "an", "of", "on", "at", "in", "with", "and", "to", "for", "our", "some", "lots", "from", "into"}


def empty(prompt: str = "", interpreter: str = "simple") -> dict:
    return {"version": BRIEF_VERSION, "interpreter": interpreter, "prompt": prompt, "wants": [],
            "first": None, "last": None, "ignored": []}


def simple(prompt: str) -> dict:
    """Commas, semicolons, full stops and "then" separate phrases. "Start on / open with ..." and "end at /
    finish with ..." set the first and last moments. "Lots of / more ..." weighs a phrase up, "a little / some
    ..." down. Nothing else is understood (mood, who, how many): those need a language model."""
    brief = empty(prompt, "simple")
    parts = re.split(r"[,;.\n!?]+|\bthen\b|\band then\b", prompt.lower())
    for raw in parts:
        text = raw.strip(" -–—:'\"")
        while True:
            t = FILLER.sub("", text)
            if t == text:
                break
            text = t
        if not text:
            continue
        place = None
        for rx, where in ((FIRST, "first"), (LAST, "last")):
            m = rx.match(text)
            if m:
                text, place = m.group(1).strip(), where
        weight = 1.0
        for rx, w in ((MORE, 1.5), (LESS, 0.6)):
            m = rx.match(text)
            if m:
                text, weight = m.group(1).strip(), w
        words = [w for w in re.findall(r"[a-z0-9']+", text) if w not in STOP]
        if not words or len(text) > 80:
            brief["ignored"].append(raw.strip())
            continue
        if place and brief[place] is None:
            brief[place] = text
        if all(w["text"] != text for w in brief["wants"]):
            brief["wants"].append({"text": text, "weight": weight})
    brief["wants"] = brief["wants"][:12]
    return brief


INTERPRETERS = {"simple": simple}


def interpret(prompt: str | None, interpreter: str = "simple") -> dict:
    prompt = (prompt or "").strip()
    if not prompt:
        return empty("", interpreter)
    if interpreter not in INTERPRETERS:
        raise ValueError(f"unknown interpreter {interpreter!r}; this Mac has {', '.join(INTERPRETERS)}")
    return INTERPRETERS[interpreter](prompt)


# --- matching moments to the brief ---------------------------------------------------------------

def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in STOP and len(w) > 2}


def _heard(phrase: str, segments: list[dict], a: float, b: float, pad: float = 2.0) -> bool:
    """Every word of the phrase said in speech overlapping the moment (give or take `pad` seconds)."""
    want = _words(phrase)
    if not want:
        return False
    said: set[str] = set()
    for s in segments:
        if s["start"] < b + pad and s["end"] > a - pad:
            said |= _words(s.get("text", ""))
    return want <= said


def match(brief: dict, scored: list[dict], cache_root: Path, cfg: Config, log=print) -> dict:
    """How well each moment matches each wanted phrase, by picture (SigLIP) and by speech (Whisper).
    Sets m["prompt"] = {"phrase", "how", "strength"} for its best match and boosts m["score"]; marks the best
    moment for the first and last phrases. Returns a summary for the report."""
    from . import analyze as A
    from . import embed as E

    wants = brief.get("wants") or []
    summary = {"phrases": {w["text"]: 0 for w in wants}, "picture": False, "speech": False}
    if not wants or not scored:
        return summary
    n, k = len(scored), len(wants)
    rel = np.zeros((n, k))
    how = np.full((n, k), "", dtype=object)
    if E.available():
        vecs = [m.get("desc") for m in scored]
        ok = np.array([v is not None and len(v) == E.DIM for v in vecs])
        if ok.any():
            D = np.stack([v.astype(np.float32) for v, o in zip(vecs, ok) if o])
            Q = np.stack([E.embed_text(w["text"]) for w in wants]).astype(np.float32)
            sims = D @ Q.T                                     # moments x phrases
            r = np.clip((sims - cfg.prompt_sim_lo) / (cfg.prompt_sim_hi - cfg.prompt_sim_lo), 0, 1)
            rel[ok] = r
            how[ok] = np.where(r > 0, "picture", "")
            summary["picture"] = True
    speech: dict[str, list] = {}
    for i, m in enumerate(scored):
        if m["fp"] not in speech:
            speech[m["fp"]] = ClipCache(cache_root, m["fp"]).load("speech", A.SPEECH_VERSION) or []
        segs = speech[m["fp"]]
        if not segs:
            continue
        summary["speech"] = True
        for j, w in enumerate(wants):
            if _heard(w["text"], segs, m["start"], m["end"]):
                rel[i, j], how[i, j] = 1.0, "speech" if how[i, j] != "picture" else "picture and speech"
    weights = np.array([w["weight"] for w in wants])
    weighted = rel * weights
    for i, m in enumerate(scored):
        j = int(weighted[i].argmax())
        if rel[i, j] <= 0:
            continue
        m["prompt"] = {"phrase": wants[j]["text"], "how": how[i, j], "strength": round(float(rel[i, j]), 2)}
        m["score"] *= 1 + cfg.prompt_weight * float(weighted[i, j])
        if rel[i, j] >= cfg.prompt_min_rel:
            summary["phrases"][wants[j]["text"]] += 1
    for place in ("first", "last"):
        phrase = brief.get(place)
        if not phrase:
            continue
        j = next(i for i, w in enumerate(wants) if w["text"] == phrase)
        best = int(rel[:, j].argmax())
        if rel[best, j] >= cfg.prompt_min_rel:
            scored[best]["_must"] = place
            scored[best].setdefault("prompt", {"phrase": phrase, "how": how[best, j],
                                               "strength": round(float(rel[best, j]), 2)})
    log(f"Prompt: {', '.join(w['text'] for w in wants)}"
        + (f"; first: {brief['first']}" if brief.get("first") else "") + (f"; last: {brief['last']}" if brief.get("last") else "")
        + ("" if summary["picture"] else " (no picture matching on this Mac: the vision extra isn't installed)"))
    return summary


def arrange(picked: list[dict]) -> list[dict]:
    """Capture order, except the brief's first and last moments, which open and close the video."""
    first = [p for p in picked if p["_m"].get("_must") == "first"]
    last = [p for p in picked if p["_m"].get("_must") == "last" and p not in first]
    middle = [p for p in picked if p not in first and p not in last]
    return first + middle + last
