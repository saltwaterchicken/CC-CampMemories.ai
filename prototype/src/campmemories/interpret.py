"""The language-model Prompt interpreter (brief version 3): what the model is told, and how its answer is checked.

Not wired into the editor yet. The bench (prototype/bench/interpret_bench.py) runs it against a test set of real
Prompts so the model can be chosen; the editor moves from brief v2 to v3 after that.

Brief, version 3 (agreed 2026-12-15):
{
  "version": 3,
  "shape": [{"part": "dusk and warm light", "share": 0.25, "pace": "slow"}, ...],  # in order; shares add up to 1
  "look_for": [{"text": "campfire", "weight": 1.0, "keyword": "fire pit" | null}, ...],
  "first": "dusk" | null,
  "last": "kids snuggled up at bedtime" | null,
  "avoid": [{"text": "homesick kids", "strict": false}, ...],  # strict only when the user wrote "never"
  "mood": "calm" | "upbeat" | "energetic" | "emotional" | "funny" | "epic",
  "pace": "slow" | "medium" | "fast",
  "only": ["keyword", ...],                                   # the hard filter; only when the user clearly asked
  "footage_hints": [{"kind": "date" | "week" | "place" | "time of day" | "other", "text": "week 2"}, ...],
  "assumed": ["..."],            # guesses made, for the report
  "couldnt_promise": ["..."],    # asked for, but the index can't do it reliably (who someone is, slow motion)
  "couldnt_use": ["..."]         # words that aren't about the footage
}
The form decides length and frame shape; the model is told them so it can note a clash, never to change them.
"""

from __future__ import annotations

import json
import re

from .brief import tag_key

BRIEF_VERSION = 3
MOODS = ("calm", "upbeat", "energetic", "emotional", "funny", "epic")
PACES = ("slow", "medium", "fast")
HINT_KINDS = ("date", "week", "place", "time of day", "other")
LISTS = ("shape", "look_for", "avoid", "only", "footage_hints", "assumed", "couldnt_promise", "couldnt_use")
KEYS = ("shape", "look_for", "first", "last", "avoid", "mood", "pace", "only", "footage_hints",
        "assumed", "couldnt_promise", "couldnt_use")

INSTRUCTIONS = """You plan short videos made automatically from a library of video clips.
A person fills in a form: a Title, a Length, a Description (who it's for and how it should feel) and a Prompt (what to show).
Read all three and turn them into a plan, written as JSON in exactly the shape below.

What the editor can do: find moments in clips by what they look like and what is said in them (speech is transcribed),
use the clips' keywords, put moments in order, and set the pace of the cuts.
What it can't do reliably: tell who a person is or their gender or age, recognise faces, make slow motion,
or follow general advice about editing style.

The plan:
{
  "shape": [{"part": "<what this part shows>", "share": <fraction of the length>, "pace": "slow"|"medium"|"fast"}],
  "look_for": [{"text": "<short phrase to find by picture or speech>", "weight": <0.5 to 2>, "keyword": "<an exact keyword from the list, or null>"}],
  "first": "<what the video opens on, or null>",
  "last": "<what it ends on, or null>",
  "avoid": [{"text": "<what to avoid>", "strict": <true only if the person wrote never or similar>}],
  "mood": "calm"|"upbeat"|"energetic"|"emotional"|"funny"|"epic",
  "pace": "slow"|"medium"|"fast",
  "only": ["<exact keyword>"],
  "footage_hints": [{"kind": "date"|"week"|"place"|"time of day"|"other", "text": "<as the person said it>"}],
  "assumed": ["<each guess you made, in plain words>"],
  "couldnt_promise": ["<each thing asked for that the editor can't do reliably>"],
  "couldnt_use": ["<words the person wrote that can't steer the edit at all, such as advice on editing style>"]
}

Rules:
- shape: 2 to 4 parts in order, shares adding up to 1. If the person described an order, a build or a peak
  (in the Prompt or the Description), follow it. If not, choose a shape that suits the mood (something
  competitive builds to a peak; something cozy stays gentle), or a build-up that ends on a strong moment,
  and say so under assumed.
- look_for: the things to show, as short phrases, each once. Merge repeats. Read the Description for these too:
  "funny moments" or "moments of achievement" there are things to look for. Give weight 2 to what the video is
  mainly about and 0.5 to minor things. When a phrase matches a keyword in the list, put that exact keyword in
  "keyword" (a #tag like #fire-pit means the keyword "fire pit"; a typo still counts). Never make up a keyword
  that isn't in the list; a phrase with no matching keyword gets "keyword": null. Keywords marked "broad" are
  on a large share of all clips and narrow nothing: give them weight 0.5 at most.
- Attach a keyword only when the phrase is about that keyword itself, not merely related to it: "headed to bed"
  is not #tent, "nature" is not a camp name, "sports" is not #gym. When in doubt, null.
- Keywords that name an event, a themed day or weekend, or a place are different things when their names differ.
  Never match a phrase to an event keyword with another name: "color war" is not "big weekend", and "song and
  cheer" is not "big weekend" unless the person said so.
- Every #tag the person wrote is a thing to look for: keep each one in look_for with its keyword.
- Never add subjects, keywords, places or features the person didn't ask for (no extra activities, no text
  overlays, no music choices).
- only: leave it empty unless the words say only, just or nothing but about a keyword or place ("only #waterfront",
  "just the waterfront stuff"). Never fill it because a keyword is the main subject or is in the Title;
  give that keyword weight 2 instead. A filter on who is in the shot (girls only, boys only, co-ed) is not
  "only": put it under couldnt_promise.
- A person's name: keep it in look_for (it may be heard in speech) and add to couldnt_promise that faces
  aren't recognised.
- footage_hints: anything in the Title, Description or Prompt that says which footage to use by time or place:
  dates, weeks ("week 2"), days, and times of day ("evenings", "at night", "morning"). Don't filter by them;
  just list them.
- The form's Length and Edit for settings always win. If the words ask for something else (another length,
  vertical or social media), say so under assumed.
- If the Description and Prompt disagree about the subject, follow the Prompt and the Title, never the
  Description's subject, and say so under assumed.
- Don't raise the energy beyond what's asked. Read who the video is for and why: a video for shy kids or about
  quiet activities is gentle and varied, not high energy. Only build to high energy when the words say so
  (excitement, thrill, competitive, crazy, fast).
- avoid: anything the person said not to show or not to be ("no boys", "anything but home sick", "not editorial"),
  including a style; strict only with never. A who-is-in-the-shot filter goes in both avoid and couldnt_promise.
- couldnt_promise and couldnt_use: only for words the person actually wrote, quoted or named. No stock warnings
  (don't mention slow motion, faces or editing style unless the person asked for them), and never the form's
  settings (Length, Edit for, the vertical copy). Empty lists are fine and common.
- mood: exactly one of the six words, the nearest one (cozy or warm means calm or emotional; competitive means
  energetic or epic; fun means upbeat or funny). pace: exactly one of slow, medium, fast; the same three words
  for each part of the shape.
- The answer must be valid JSON: double quotes, no comments, no trailing commas, [] for an empty list.
Answer with the JSON only."""


BROAD = 0.5  # a keyword on at least this share of the most-used keyword's clips is marked broad


def keyword_list(counts: dict[str, int]) -> str:
    top = max(counts.values(), default=0)
    return "\n".join(f"- {k} ({n} clips{', broad' if top and n >= BROAD * top else ''})"
                     for k, n in sorted(counts.items(), key=lambda kv: -kv[1]))


def request(title: str, length: float, edit_for: str, description: str, prompt: str,
            keywords: dict[str, int]) -> str:
    """The user message for one video."""
    return (f"Keywords in the library, with how many clips have each:\n{keyword_list(keywords)}\n\n"
            f"Title: {title}\nLength: {length:g} seconds\nEdit for: {edit_for}\n"
            f"Description: {description}\nPrompt: {prompt}")


def parse(text: str) -> dict | None:
    """The JSON object in a model's answer (thinking and code fences removed), or None."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        brief = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return brief if isinstance(brief, dict) else None


def problems(brief: dict | None, keywords: dict[str, int]) -> list[str]:
    """What's wrong with a brief: missing or mistyped fields, made-up keywords, shares that don't add up."""
    if brief is None:
        return ["not valid JSON"]
    out = [f"missing {k}" for k in KEYS if k not in brief]
    brief = {k: ([] if v is None and k in LISTS else v) for k, v in brief.items()}  # null for a list means none
    known = {tag_key(k) for k in keywords}

    def strs(v):
        return isinstance(v, list) and all(isinstance(x, str) for x in v)

    shape = brief.get("shape")
    if not isinstance(shape, list) or not shape or not all(isinstance(p, dict) for p in shape):
        out.append("shape is not a list of parts")
    else:
        try:
            total = sum(float(p.get("share", 0)) for p in shape)
            if abs(total - 1) > 0.05:
                out.append(f"shape shares add up to {total:.2f}")
        except (TypeError, ValueError):
            out.append("shape share is not a number")
        if any(p.get("pace") not in PACES for p in shape):
            out.append("shape pace not in the list")
    look = brief.get("look_for")
    if not isinstance(look, list) or not all(isinstance(w, dict) and isinstance(w.get("text"), str) for w in look):
        out.append("look_for is not a list of phrases")
    else:
        for w in look:
            k = w.get("keyword")
            if k and tag_key(str(k)) not in known:
                out.append(f"made-up keyword {k!r}")
            if not isinstance(w.get("weight"), (int, float)):
                out.append(f"weight missing for {w.get('text')!r}")
    if not strs(brief.get("only", [])):
        out.append("only is not a list")
    else:
        out += [f"made-up keyword in only {k!r}" for k in brief.get("only", []) if tag_key(k) not in known]
    if brief.get("mood") not in MOODS:
        out.append(f"mood {brief.get('mood')!r} not in the list")
    if brief.get("pace") not in PACES:
        out.append(f"pace {brief.get('pace')!r} not in the list")
    avoid = brief.get("avoid", [])
    if not isinstance(avoid, list) or not all(isinstance(a, dict) and "text" in a for a in avoid):
        out.append("avoid is not a list")
    hints = brief.get("footage_hints", [])
    if not isinstance(hints, list) or not all(isinstance(h, dict) and h.get("kind") in HINT_KINDS for h in hints):
        out.append("footage_hints malformed")
    for k in ("assumed", "couldnt_promise", "couldnt_use"):
        if not strs(brief.get(k, [])):
            out.append(f"{k} is not a list of sentences")
    for k in ("first", "last"):
        if brief.get(k) is not None and not isinstance(brief.get(k), str):
            out.append(f"{k} is not text")
    return out


def text_of(brief: dict, *fields: str) -> str:
    """The brief's words in the given fields (all when none), lower case, for loose checks."""
    parts = [brief.get(f) for f in (fields or KEYS)]
    return json.dumps(parts, ensure_ascii=False).casefold()


def keywords_used(brief: dict) -> set[str]:
    used = {tag_key(str(w.get("keyword"))) for w in brief.get("look_for") or [] if isinstance(w, dict) and w.get("keyword")}
    return used | {tag_key(k) for k in brief.get("only") or [] if isinstance(k, str)}
