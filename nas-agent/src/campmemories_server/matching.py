"""Which Mac can take which job, when several workers share the queue.

Every worker says what it can do (its "caps") when it claims a job and in its status reports: speech to text
(Whisper), picture search (SigLIP), finding people for vertical crops (Apple Vision), and whether it has an
edits folder. A job names what it needs, and a worker only gets jobs it can do in full.

That matters most for indexing. A clip is indexed once and the results are kept for good ("index once"), so a
Mac without Whisper, SigLIP or the describer must not index: its clips would never have speech, picture search
or shot descriptions. By default indexing needs all three (CAMPMEMORIES_INDEX_NEEDS="speech,vision,describe";
empty lets any worker index). Leaving "describe" out also stops the server asking for descriptions.

Edits read the stored analysis, so they need less: an edits folder, Apple Vision when the video is vertical (or
exports both shapes), SigLIP when it has a Prompt (text-to-picture matching), and the describer's model when
that Prompt is read by the language model (the "model" interpreter runs the same Qwen3-VL). A video with an end card
or a fade needs a Mac app that knows about them.

A worker that sends no caps (an older version) is treated as able to do everything, as before.

The server never runs any of this itself; it only matches jobs to Macs.
"""

from __future__ import annotations

import json

# What a worker can report, in the words the pages use.
CAPS = {
    "speech": "speech to text (Whisper)",
    "vision": "picture search (SigLIP)",
    "describe": "describing shots (Qwen3-VL)",
    "subjects": "finding people for vertical crops (Apple Vision)",
    "edits": "an edits folder",
    "endcard": "end cards (update the Mac app)",
    "fades": "fades from and to black (update the Mac app)",
}
DEFAULT_INDEX_NEEDS = ("speech", "vision", "describe")


def parse_needs(text: str | None) -> tuple[str, ...]:
    """CAMPMEMORIES_INDEX_NEEDS: comma-separated caps. Unknown names are an error, so a typo doesn't quietly
    let every worker index."""
    if text is None:
        return DEFAULT_INDEX_NEEDS
    out = tuple(dict.fromkeys(w.strip().lower() for w in text.split(",") if w.strip()))
    bad = [w for w in out if w not in CAPS]
    if bad:
        raise ValueError(f"CAMPMEMORIES_INDEX_NEEDS: unknown {', '.join(bad)} (use any of {', '.join(CAPS)})")
    return out


def needs(kind: str, params, index_needs: tuple[str, ...] = DEFAULT_INDEX_NEEDS) -> set[str]:
    """What a job needs from the worker that takes it."""
    if kind == "index":
        return set(index_needs)
    if kind == "edit":
        p = json.loads(params) if isinstance(params, str) else (params or {})
        out = {"edits"}
        if p.get("edit_for") == "vertical" or p.get("export_both"):
            out.add("subjects")
        if p.get("end_card"):      # a Mac app from before end cards would leave the card out without a word
            out.add("endcard")
        if p.get("fade_in") or p.get("fade_out"):   # likewise
            out.add("fades")
        if str(p.get("prompt") or "").strip():
            out.add("vision")
            if p.get("interpreter") == "model":
                out.add("describe")
        return out
    return set()


def has(caps: dict | None) -> set[str] | None:
    """The caps a worker has, or None when it didn't say (an older worker: anything goes)."""
    if not isinstance(caps, dict) or not isinstance(caps.get("can"), dict):
        return None
    return {k for k, v in caps["can"].items() if v is True and k in CAPS}


def can_do(caps: dict | None, kind: str, params, index_needs: tuple[str, ...] = DEFAULT_INDEX_NEEDS) -> bool:
    got = has(caps)
    return got is None or needs(kind, params, index_needs) <= got


def missing(caps: dict | None, kind: str, params, index_needs: tuple[str, ...] = DEFAULT_INDEX_NEEDS) -> set[str]:
    got = has(caps)
    return set() if got is None else needs(kind, params, index_needs) - got


def describe(names) -> str:
    """"speech to text (Whisper) and picture search (SigLIP)"."""
    words = [CAPS[n] for n in sorted(names) if n in CAPS]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1] if words else ""


def takes(caps: dict | None, index_needs: tuple[str, ...] = DEFAULT_INDEX_NEEDS) -> dict:
    """For the pages: what kinds of work this worker takes, and what it would need for the rest."""
    got = has(caps)
    if got is None:
        return {"known": False}
    kinds = {
        "indexing": needs("index", None, index_needs),
        "edits": needs("edit", {}),
        "vertical edits": needs("edit", {"edit_for": "vertical"}),
        "edits with a Prompt": needs("edit", {"prompt": "x"}),
    }
    out = {"known": True, "yes": [], "no": []}
    for name, need in kinds.items():
        lack = need - got
        if lack:
            out["no"].append({"work": name, "needs": describe(lack)})
        else:
            out["yes"].append(name)
    return out
