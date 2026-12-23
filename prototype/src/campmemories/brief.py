"""The edit's brief: what a video's Prompt asks for, in a fixed shape any interpreter can fill.

An interpreter turns the Prompt into a brief; the rest (matching moments, picking, ordering, the report) only
reads the brief. Two interpreters: "simple" (phrases and start/end words, no language model) and "model"
(interpret.py: Qwen3-VL 8B reads the Title, Description and Prompt into brief v3, guarded by code; `from_v3`
turns that into this brief, keeping its extra parts). If the model gives no usable answer, Simple reads it.

Keywords (tags from CC Media Sherpa or Premiere) are written in the Prompt as #tags: "#waterfront", or
"#color-war" for "color war" (spaces, hyphens and underscores count the same, case is ignored).
- A #tag in a phrase steers like any phrase: moments of clips with that tag match it ("start on #sunset",
  "lots of #waterfront"). With other words beside it ("kids jumping at #waterfront"), those words are matched by
  picture and speech, and only in clips with the tag.
- "only #tag" (any of several) is the hard filter: the edit uses only clips with one of those tags. The server
  applies it before the clips reach the Mac (it reads the same syntax), and the brief records it for the report.

Brief, version 3 (the same keys as version 2, plus the model's parts, empty for Simple):
{
  "version": 3, "interpreter": "simple" | "model", "prompt": "<as typed>",
  "wants": [{"text": "lake at sunrise", "weight": 1.0}, ...],   # what to look and listen for (may hold #tags)
  "first": "lake at sunrise" | null,                            # the phrase the video should open on
  "last": "campfire" | null,                                    # ... and end on
  "only": ["waterfront", ...],                                  # "only #tag": tag keys, see tag_key()
  "ignored": ["..."],                                           # parts this interpreter couldn't use
  "shape": [{"part": "...", "share": 0.3, "pace": "slow"}],     # the video's parts in order (model only)
  "avoid": [{"text": "...", "strict": false}],                  # strict: left out; else pushed down
  "mood": "calm" | ... | null, "pace": "slow" | "medium" | "fast" | null,
  "footage_hints": [...], "assumed": [...], "couldnt_promise": [...], "couldnt_use": [...],
  "read": {"by": "model" | "simple, after the model failed", "fixes": [...], "seconds": 40}
}
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from .config import Config
from .media import ClipCache

BRIEF_VERSION = 3

TAG = re.compile(r"#([^\s,;.!?#]+)")
ONLY = re.compile(r"^only\s+(.+)$")

FIRST = re.compile(r"^(?:start|starting|begin|beginning|open|opening|kick off)(?: (?:it|the video|the edit|things))?"
                   r"(?: (?:on|with|at|by|from))?\s+(.+)$")
LAST = re.compile(r"^(?:end|ending|finish|finishing|close|closing|wrap up|wrap it up)(?: (?:it|the video|the edit|things))?"
                  r"(?: (?:on|with|at|by))?\s+(.+)$")
MORE = re.compile(r"^(?:lots of|a lot of|plenty of|loads of|mostly|more|focus on|especially|tons of)\s+(.+)$")
LESS = re.compile(r"^(?:a little|a bit of|a few|some|maybe|a touch of)\s+(.+)$")
FILLER = re.compile(r"^(?:and|then|also|plus|with|show|include|including|use|get|we want|i want|please)\s+")
STOP = {"the", "a", "an", "of", "on", "at", "in", "with", "and", "to", "for", "our", "some", "lots", "from", "into"}


def tag_key(tag: str) -> str:
    """One spelling for a keyword: "#Color War", "color-war" and "color_war" are all "color-war".
    The server's matching uses the same rule (campmemories_server.api.tag_key)."""
    return re.sub(r"[\s_-]+", "-", tag.strip().lstrip("#").casefold()).strip("-")


def _rest(text: str) -> str | None:
    """A phrase without its #tags, or None when nothing worth matching by picture or speech is left."""
    rest = re.sub(r"\s+", " ", TAG.sub(" ", text)).strip()
    return rest if [w for w in re.findall(r"[a-z0-9']+", rest.lower()) if w not in STOP] else None


def empty(prompt: str = "", interpreter: str = "simple") -> dict:
    return {"version": BRIEF_VERSION, "interpreter": interpreter, "prompt": prompt, "wants": [],
            "first": None, "last": None, "only": [], "ignored": [], "shape": [], "avoid": [], "mood": None,
            "pace": None, "footage_hints": [], "assumed": [], "couldnt_promise": [], "couldnt_use": []}


def from_v3(v3: dict, prompt: str) -> dict:
    """The model's guarded reading (interpret.py) as the editor's brief. A phrase linked to a keyword becomes
    two wants: the words (matched by picture and speech in any clip) and the #tag (clips with that keyword).
    The first and last are wants too, so the matcher can place them."""
    b = empty(prompt, "model")
    for w in v3.get("look_for") or []:
        text = str(w["text"]).strip()
        if not text:
            continue
        if text.startswith("#") and w.get("keyword"):
            b["wants"].append({"text": "#" + tag_key(w["keyword"]), "weight": w["weight"]})
            continue
        b["wants"].append({"text": text, "weight": w["weight"]})
        if w.get("keyword") and not any(x["text"] == "#" + tag_key(w["keyword"]) for x in b["wants"]):
            b["wants"].append({"text": "#" + tag_key(w["keyword"]), "weight": w["weight"]})
    for place in ("first", "last"):
        if v3.get(place):
            b[place] = v3[place]
            if all(x["text"] != v3[place] for x in b["wants"]):
                b["wants"].append({"text": v3[place], "weight": 1.0})
    b["wants"] = b["wants"][:16]
    for k in ("only", "shape", "avoid", "mood", "pace", "footage_hints", "assumed", "couldnt_promise", "couldnt_use"):
        b[k] = v3.get(k) if v3.get(k) is not None else b[k]
    return b


def simple(prompt: str) -> dict:
    """Commas, semicolons, full stops and "then" separate phrases. "Start on / open with ..." and "end at /
    finish with ..." set the first and last moments. "Lots of / more ..." weighs a phrase up, "a little / some
    ..." down. "#tag" matches clips with that keyword; "only #tag" keeps the edit to them. Nothing else is
    understood (mood, who, how many): those need a language model."""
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
        m = ONLY.match(text)
        if m:  # "only #tag": the filter, not something to look for
            tags = [tag_key(t) for t in TAG.findall(m.group(1))]
            if tags:
                brief["only"] += [t for t in tags if t and t not in brief["only"]]
            else:
                brief["ignored"].append(raw.strip())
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


def model(prompt: str, title: str = "", description: str = "", length: float = 60, edit_for: str = "horizontal",
          keywords: dict[str, int] | None = None, cache_dir: Path | None = None, log=print) -> dict:
    """The language model's reading (interpret.read), or Simple's when the model gives no usable answer twice."""
    from . import interpret as I
    only = simple(prompt)["only"]  # the server's rule for "only #tag" (api.only_tags), never the model's
    if not I.available():
        b = simple(prompt)
        b["read"] = {"by": "simple: this Mac can't run the language model", "fixes": []}
        return b
    v3, notes = I.read(title, description, prompt, length, edit_for, keywords or {}, only, cache_dir, log)
    if v3 is None:
        b = simple(prompt)
        b["read"] = {"by": "simple: the language model gave no usable answer twice", "fixes": [],
                     "seconds": notes.get("seconds")}
        log("Prompt: the model's answers weren't usable; read with Simple instead")
        return b
    b = from_v3(v3, prompt)
    b["read"] = {"by": "model", "fixes": notes.get("fixes") or [], "seconds": notes.get("seconds"),
                 "cached": bool(notes.get("cached"))}
    return b


def claude(prompt: str, session, title: str = "", description: str = "", length: float = 60,
           edit_for: str = "horizontal", keywords: dict | None = None, cache_dir: Path | None = None,
           log=print) -> dict | None:
    """Claude (cloud.py) reads the Prompt with the local model's instructions and checks. None when it can't
    (the caller then reads it locally)."""
    from . import cloud as C
    from . import interpret as I
    only = simple(prompt)["only"]
    try:
        v3, notes = I.read(title, description, prompt, length, edit_for, keywords or {}, only, cache_dir, log,
                           generate=C.reader(session), model_id=C.MODEL)
    except C.CloudError as e:
        log(f"Prompt: Claude couldn't read it ({e}); reading it on this Mac")
        return None
    if v3 is None:
        log("Prompt: Claude's answers weren't usable; reading it on this Mac")
        return None
    b = from_v3(v3, prompt)
    b["interpreter"] = "claude"
    b["read"] = {"by": "Claude (cloud)", "fixes": notes.get("fixes") or [], "seconds": notes.get("seconds"),
                 "cached": bool(notes.get("cached"))}
    return b


INTERPRETERS = {"simple": simple, "model": model}


def interpret(prompt: str | None, interpreter: str = "simple", **context) -> dict:
    """The brief for a Prompt. `context` (title, description, length, edit_for, keywords, cache_dir, log) is
    read by the "model" interpreter only."""
    prompt = (prompt or "").strip()
    if not prompt:
        return empty("", interpreter)
    if interpreter not in INTERPRETERS:
        raise ValueError(f"unknown interpreter {interpreter!r}; this Mac has {', '.join(INTERPRETERS)}")
    if interpreter == "simple":
        return simple(prompt)
    return INTERPRETERS[interpreter](prompt, **context)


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


def _relevance(texts: list[str], scored: list[dict], cache_root: Path, cfg: Config, clips: dict | None = None,
               speech_cache: dict | None = None):
    """How well each moment matches each phrase (0-1), by picture (SigLIP), by speech (Whisper) and by its clip's
    keywords (#tags; `clips` maps fp -> {"keywords": [...]}). Returns (rel, how, summary) with rel and how shaped
    moments x phrases, and summary {"picture", "speech", "tags": {phrase: clips with the tag}}."""
    from . import analyze as A
    from . import embed as E

    n, k = len(scored), len(texts)
    rel = np.zeros((n, k))
    how = np.full((n, k), "", dtype=object)
    summary = {"picture": False, "speech": False, "tags": {}}
    if not n or not k:
        return rel, how, summary
    tags = [{tag_key(t) for t in TAG.findall(t)} - {""} for t in texts]
    rest = [_rest(t) for t in texts]
    text_j = [j for j in range(k) if rest[j]]
    if E.available() and text_j:
        vecs = [m.get("desc") for m in scored]
        ok = np.array([v is not None and len(v) == E.DIM for v in vecs])
        if ok.any():
            D = np.stack([v.astype(np.float32) for v, o in zip(vecs, ok) if o])
            Q = np.stack([E.embed_text(rest[j]) for j in text_j]).astype(np.float32)
            sims = D @ Q.T                                     # moments x phrases with words
            r = np.clip((sims - cfg.prompt_sim_lo) / (cfg.prompt_sim_hi - cfg.prompt_sim_lo), 0, 1)
            sub = rel[ok]
            sub[:, text_j] = r
            rel[ok] = sub
            hsub = how[ok]
            hsub[:, text_j] = np.where(r > 0, "picture", "")
            how[ok] = hsub
            summary["picture"] = True
    speech = speech_cache if speech_cache is not None else {}
    for i, m in enumerate(scored):
        if m["fp"] not in speech:
            speech[m["fp"]] = ClipCache(cache_root, m["fp"]).load("speech", A.SPEECH_VERSION) or []
        segs = speech[m["fp"]]
        if not segs:
            continue
        summary["speech"] = True
        for j in text_j:
            if _heard(rest[j], segs, m["start"], m["end"]):
                rel[i, j], how[i, j] = 1.0, "speech" if how[i, j] != "picture" else "picture and speech"
    if any(tags):  # #tags: only moments of clips with one of the phrase's tags match it
        keys = {fp: {tag_key(t) for t in (c.get("keywords") or [])} for fp, c in (clips or {}).items()}
        for j in range(k):
            if not tags[j]:
                continue
            on = np.array([bool(keys.get(m["fp"], set()) & tags[j]) for m in scored])
            if rest[j]:
                rel[:, j] *= on
                how[:, j] = np.where(on & (rel[:, j] > 0), np.char.add("tag and ", how[:, j].astype(str)), "")
            else:
                rel[:, j], how[:, j] = on.astype(float), np.where(on, "tag", "")
            summary["tags"][texts[j]] = len({m["fp"] for m, o in zip(scored, on) if o})
    return rel, how, summary


def match(brief: dict, scored: list[dict], cache_root: Path, cfg: Config, log=print,
          clips: dict | None = None) -> dict:
    """How well each moment matches each wanted phrase (see _relevance).
    Sets m["prompt"] = {"phrase", "how", "strength"} for its best match and boosts m["score"]; marks the best
    moment for the first and last phrases. Returns a summary for the report."""
    wants = brief.get("wants") or []
    summary = {"phrases": {w["text"]: 0 for w in wants}, "picture": False, "speech": False, "tags": {}}
    if not wants or not scored:
        return summary
    rel, how, found = _relevance([w["text"] for w in wants], scored, cache_root, cfg, clips)
    summary.update(found)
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
        j = next((i for i, w in enumerate(wants) if w["text"] == phrase), None)
        if j is None:
            continue
        # The strongest match; among equals (every moment of a tagged clip), the best-scoring one
        best = int(np.lexsort((-np.array([m["score"] for m in scored]), -rel[:, j]))[0])
        if rel[best, j] >= cfg.prompt_min_rel:
            scored[best]["_must"] = place
            scored[best].setdefault("prompt", {"phrase": phrase, "how": how[best, j],
                                               "strength": round(float(rel[best, j]), 2)})
    log(f"Prompt: {', '.join(w['text'] for w in wants)}"
        + (f"; first: {brief['first']}" if brief.get("first") else "") + (f"; last: {brief['last']}" if brief.get("last") else "")
        + ("" if summary["picture"] else " (no picture matching on this Mac: the vision extra isn't installed)"))
    return summary


def avoid(brief: dict, scored: list[dict], cache_root: Path, cfg: Config, log=print,
          clips: dict | None = None) -> tuple[list[dict], dict]:
    """The brief's Avoid: a moment that strongly matches a strict one ("never", cfg.avoid_min_rel) is left out; one
    that matches a soft one more strongly than anything the Prompt asked for has its score lowered
    (cfg.avoid_weight). Picture matching is loose ("flashlights" looks like any campfire at night), so a soft
    Avoid never pushes down a moment the Prompt wants more. Run after match(). Returns (the moments still usable,
    {phrase: moments affected})."""
    items = brief.get("avoid") or []
    out = {a["text"]: 0 for a in items}
    if not items or not scored:
        return scored, out
    rel, _, _ = _relevance([a["text"] for a in items], scored, cache_root, cfg, clips)
    keep = []
    for i, m in enumerate(scored):
        drop = False
        for j, a in enumerate(items):
            r = float(rel[i, j])
            if r < cfg.avoid_min_rel:
                continue
            if a.get("strict"):
                drop = True
            elif r > (m.get("prompt") or {}).get("strength", 0):
                m["score"] *= max(0.05, 1 - cfg.avoid_weight * r)
            else:
                continue
            out[a["text"]] += 1
            m.setdefault("avoided", []).append(a["text"])
        if not drop:
            keep.append(m)
    if any(out.values()):
        log("Avoid: " + ", ".join(f"{t} ({n} moment(s){', left out' if next(a for a in items if a['text'] == t).get('strict') else ''})"
                                  for t, n in out.items()))
    return keep, out


def parts(brief: dict, scored: list[dict], cache_root: Path, cfg: Config, clips: dict | None = None) -> bool:
    """How well each moment fits each part of the brief's Shape: m["_parts"] = [0-1 per part].
    False when there's no shape or nothing matched any part (then parts go by capture order)."""
    shape = brief.get("shape") or []
    if not shape or not scored:
        return False
    rel, _, _ = _relevance([p["part"] for p in shape], scored, cache_root, cfg, clips)
    for i, m in enumerate(scored):
        m["_parts"] = [float(x) for x in rel[i]]
    return bool(rel.max() > 0)


PACE_KEYS = ("slow", "medium", "fast")


def pace_factor(pace: str | None, cfg: Config) -> float:
    """How much longer (slow) or shorter (fast) the shots are than usual."""
    return {"slow": cfg.pace_slow, "fast": cfg.pace_fast}.get(pace or "medium", 1.0)


def arrange_for(brief: dict, cfg: Config, features=None, music: bool = False):
    """The order for the picks: the brief's first and last open and close the video; with a Shape, the rest go
    into its parts in order (each part takes about its share of the length; a pick goes to the part it fits
    best, by m["_parts"], else by capture order), capture order within a part. Without music, each part's pace
    then makes its shots longer or shorter, keeping the total length. Returns None when there's nothing to do."""
    shape = brief.get("shape") or []
    if not shape and not brief.get("first") and not brief.get("last"):
        return None

    def go(picked: list[dict]) -> list[dict]:
        first = [p for p in picked if p["_m"].get("_must") == "first"]
        last = [p for p in picked if p["_m"].get("_must") == "last" and p not in first]
        middle = [p for p in picked if p not in first and p not in last]
        if not shape or not middle:
            return first + middle + last
        dur = lambda p: p["src_out"] - p["src_in"]  # noqa: E731
        total = sum(dur(p) for p in picked)
        room = [s["share"] * total for s in shape]
        fill = [0.0] * len(shape)
        for p in first:
            fill[0] += dur(p)
        for p in last:
            fill[-1] += dur(p)
        where: dict[int, int] = {}
        if any(max(p["_m"].get("_parts") or [0]) > 0 for p in middle):
            pairs = sorted(((p["_m"].get("_parts") or [0] * len(shape))[k], i, k)
                           for i, p in enumerate(middle) for k in range(len(shape)))
            for r, i, k in reversed(pairs):  # strongest fits first, while the part has room
                if r <= 0 or i in where or fill[k] + dur(middle[i]) > room[k] * 1.25:
                    continue
                where[i] = k
                fill[k] += dur(middle[i])
        bounds = np.cumsum([s["share"] for s in shape]) * total
        t = sum(dur(p) for p in first)
        for i, p in enumerate(middle):  # the rest by capture order: where it would fall in the timeline
            if i not in where:
                k = int(min(len(shape) - 1, np.searchsorted(bounds, t + dur(p) / 2)))
                if fill[k] + dur(p) > room[k] * 1.25:
                    k = int(np.argmax([room[x] - fill[x] for x in range(len(shape))]))
                where[i] = k
                fill[k] += dur(p)
            t += dur(p)
        for p in first:
            p["part"] = 0
        for p in last:
            p["part"] = len(shape) - 1
        for i, p in enumerate(middle):
            p["part"] = where[i]
        ordered = first + [p for k in range(len(shape)) for p in middle if p["part"] == k] + last
        if not music and features is not None:
            _pace(ordered, shape, pace_factor(brief.get("pace"), cfg), cfg, features)
        return ordered
    return go


def _pace(ordered: list[dict], shape: list[dict], base: float, cfg: Config, features) -> None:
    """Each part's pace against the video's: longer or shorter shots, the total kept (within each moment)."""
    from .moments import best_subclip
    total = sum(p["src_out"] - p["src_in"] for p in ordered)
    want = []
    for p in ordered:
        f = pace_factor(shape[p["part"]].get("pace"), cfg) / base
        want.append((p["src_out"] - p["src_in"]) * f)
    scale = total / sum(want) if sum(want) else 1.0
    for p, w in zip(ordered, want):
        m = p["_m"]
        n = min(max(w * scale, cfg.clip_min_s * 0.8), m["end"] - m["start"])
        if abs(n - (p["src_out"] - p["src_in"])) < 0.2:
            continue
        visual, audio = features(p["fp"])
        p["src_in"], p["src_out"] = best_subclip(m["start"], m["end"], visual, audio, n)


def arrange(picked: list[dict]) -> list[dict]:
    """Capture order, except the brief's first and last moments, which open and close the video."""
    first = [p for p in picked if p["_m"].get("_must") == "first"]
    last = [p for p in picked if p["_m"].get("_must") == "last" and p not in first]
    middle = [p for p in picked if p not in first and p not in last]
    return first + middle + last
