"""The language-model Prompt interpreter (brief version 3): what the model is told, and how its answer is checked.

The editor's "model" interpreter (brief.py) calls `read()`: Qwen3-VL 8B (the describer's model, chosen
2026-12-17 in a blind review) reads the Title, Description and Prompt with the library's keywords, and `guard()`
then fixes what that model gets wrong (see its docstring). The bench (prototype/bench/interpret_bench.py) runs
the same instructions against a test set of real Prompts.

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

import hashlib
import json
import re
from pathlib import Path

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



# --- the editor's reading: the model, then code guards -------------------------------------------------------

READ_VERSION = 1      # bump when the instructions, guards or model change: cached readings are redone
RETRY_NOTE = "Your last answer was not valid JSON in the shape asked for. Answer again with the JSON only."
PEOPLE = re.compile(r"\b(boys?|girls?|co-?ed|guys|gals|gender|male|female|men|women)\b", re.I)
NEVER = re.compile(r"\b(never|under no circumstances|absolutely no)\b", re.I)
STOCK = (("slow motion", re.compile(r"\bslo(w)?[ -]?mo(tion)?\b", re.I)),
         ("editing style", re.compile(r"\b(editing|edit) style\b|\bstyle advice\b", re.I)))
FORM_WORDS = re.compile(r"^\s*(edit for|length|the vertical copy|vertical copy|horizontal|export both)\b", re.I)


def _words_of(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", text.casefold()))


def guard(brief: dict, keywords: dict[str, int], title: str, description: str, prompt: str,
          only: list[str]) -> tuple[dict, list[str]]:
    """Fixes what the chosen model (Qwen3-VL 8B) gets wrong, so the editor can trust the brief. Returns the brief
    and the fixes made (for the report). Needs a brief with no structural problems (see problems()).
    - "only" is the server's own reading of "only #tag" (the same rule as api.only_tags), never the model's.
    - A keyword stays linked to a phrase only if it is in the library and the person wrote it: as a #tag, or
      all of its words appear in the Title, Description or Prompt. Otherwise the phrase is kept, unlinked.
    - Who is in the shot (boys, girls, co-ed) can't be filtered: always said under Couldn't promise.
    - Couldn't promise / Couldn't use lines about the form's settings (Edit for, Length) are dropped.
    - Lines about slow motion or editing style are dropped unless the person wrote about them (stock warnings).
    - Keywords marked broad (interpret.BROAD) weigh 0.5 at most: they're on most clips and narrow nothing.
    - Avoid is strict ("never shown") only if the person wrote never; a who-is-in-the-shot avoid is never strict
      (picture matching can't tell boys from girls, so strict would drop good footage at random).
    - Weights are held to 0.5-2, shares made to add up to 1, unknown moods and paces set to the nearest default."""
    from .brief import TAG, tag_key
    fixes: list[str] = []
    b = {k: ([] if v is None and k in LISTS else v) for k, v in brief.items()}
    known = {tag_key(k): k for k in keywords}
    said = f"{title}\n{description}\n{prompt}"
    said_tags = {tag_key(t) for t in TAG.findall(said)}
    said_words = _words_of(said)
    top = max(keywords.values(), default=0)
    broad = {tag_key(k) for k, n in keywords.items() if top and n >= BROAD * top}

    if sorted(map(tag_key, b.get("only") or [])) != sorted(only):
        if b.get("only"):
            fixes.append(f"Only: the model asked for {', '.join('#' + tag_key(k) for k in b['only'])}; only "
                         "\"only #tag\" in the Prompt limits the footage, so that was ignored")
    b["only"] = list(only)

    look = []
    for w in b.get("look_for") or []:
        w = dict(w)
        k = w.get("keyword")
        if k:
            key = tag_key(str(k))
            ok = key in known and (key in said_tags or _words_of(known[key].replace("-", " ")) <= said_words)
            if not ok:
                fixes.append(f"Unlinked {w['text']!r} from #{key}: " + ("not a keyword in the library"
                             if key not in known else "the Title, Description and Prompt don't name it"))
                w["keyword"] = None
            else:
                w["keyword"] = known[key]
        try:
            w["weight"] = min(2.0, max(0.5, float(w.get("weight", 1))))
        except (TypeError, ValueError):
            w["weight"] = 1.0
        if w.get("keyword") and tag_key(w["keyword"]) in broad and w["weight"] > 0.5:
            fixes.append(f"#{tag_key(w['keyword'])} is on most clips: weight 0.5")
            w["weight"] = 0.5
        look.append(w)
    for t in sorted(said_tags - {tag_key(str(w.get("keyword") or "")) for w in look} - set(only)):
        if t in known:  # every #tag the person wrote is something to look for
            look.append({"text": "#" + t, "weight": 0.5 if t in broad else 1.0, "keyword": known[t]})
            fixes.append(f"Added #{t}: it's in the Prompt")
    b["look_for"] = look

    for k in ("couldnt_promise", "couldnt_use"):
        kept = [x for x in b.get(k) or [] if not FORM_WORDS.match(x)]
        if len(kept) < len(b.get(k) or []):
            fixes.append(f"Dropped {len(b[k]) - len(kept)} line(s) about the form's settings from {k.replace('_', ' ')}")
        for name, rx in STOCK:
            if not rx.search(said) and any(rx.search(x) for x in kept):
                kept = [x for x in kept if not rx.search(x)]
                fixes.append(f"Dropped a {name} warning: the Prompt didn't ask for it")
        b[k] = kept
    people = sorted({m.group(0).lower() for m in PEOPLE.finditer(said)})
    if people and not any(PEOPLE.search(x) for x in b["couldnt_promise"]):
        b["couldnt_promise"].append(f"Who is in the shot ({', '.join(people)}): the editor can't tell, "
                                    "so it isn't used as a filter")

    shape = [dict(p) for p in b.get("shape") or []]
    total = sum(float(p.get("share") or 0) for p in shape)
    for p in shape:
        p["share"] = (float(p.get("share") or 0) / total) if total > 0 else 1 / len(shape)
        if p.get("pace") not in PACES:
            p["pace"] = "medium"
    b["shape"] = shape
    if b.get("mood") not in MOODS:
        fixes.append(f"Mood {b.get('mood')!r} isn't one of the six; used upbeat")
        b["mood"] = "upbeat"
    if b.get("pace") not in PACES:
        b["pace"] = "medium"
    avoid = []
    for a in b.get("avoid") or []:
        if not isinstance(a, dict) or not a.get("text"):
            continue
        strict = a.get("strict") is True
        if strict and PEOPLE.search(str(a["text"])):
            fixes.append(f"Avoid {a['text']!r}: kept to a minimum, not left out (the editor can't tell who's in a shot)")
            strict = False
        elif strict and not NEVER.search(said):
            fixes.append(f"Avoid {a['text']!r}: kept to a minimum; only \"never\" leaves things out")
            strict = False
        avoid.append({"text": str(a["text"]), "strict": strict})
    b["avoid"] = avoid
    for k in ("first", "last"):
        b[k] = (b.get(k) or "").strip() or None
    return b, fixes


def _generate(system: str, user: str, max_tokens: int, retry: str | None = None) -> str:
    """One greedy answer from the describer's model (mlx-vlm, text only). `retry`: the earlier bad answer."""
    from mlx_vlm import generate
    from . import describe as D
    model, processor, _ = D._model()
    tok = getattr(processor, "tokenizer", processor)
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if retry is not None:
        msgs += [{"role": "assistant", "content": retry}, {"role": "user", "content": RETRY_NOTE}]
    try:
        text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    except TypeError:
        text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    out = generate(model, processor, text, max_tokens=max_tokens, temperature=0.0, verbose=False)
    return getattr(out, "text", out)


def available() -> bool:
    from . import describe as D
    return D.available()


def read(title: str, description: str, prompt: str, length: float, edit_for: str, keywords: dict[str, int],
         only: list[str], cache_dir: Path | None = None, log=print, generate=None,
         model_id: str | None = None) -> tuple[dict | None, dict]:
    """The model's reading of one video, guarded. Returns (brief or None, notes): notes has "fixes", "tries",
    "seconds" and, when the model gave no usable answer twice, "failed" (the caller falls back to Simple).
    Readings are cached by everything they depend on, so a video's variants read the Prompt once. `generate` and
    `model_id` put another model in (cloud.py: Claude); the default is the describer's local model."""
    import time
    from . import describe as D
    generate = generate or _generate
    user = request(title, length, edit_for, description, prompt, keywords)
    who = model_id or D.MODEL
    key = hashlib.sha256(json.dumps([READ_VERSION, who, D.REVISION if who == D.MODEL else "", INSTRUCTIONS, user, sorted(only)]
                                    ).encode()).hexdigest()[:24]
    cached = cache_dir / f"{key}.json" if cache_dir else None
    if cached and cached.exists():
        got = json.loads(cached.read_text())
        log("Prompt: using this video's earlier reading")
        return got["brief"], {**got["notes"], "cached": True}
    log(f"Prompt: reading it with {who.split('/')[-1]} (a minute or less)")
    t0, answer, brief, tries = time.time(), None, None, 0
    for tries in (1, 2):
        answer = generate(INSTRUCTIONS, user, 1500, answer if tries == 2 else None)
        brief = parse(answer)
        if brief is not None and not [p for p in problems(brief, keywords) if not p.startswith("made-up keyword")
                                      and not p.startswith("shape shares") and "pace not in" not in p
                                      and "not in the list" not in p]:
            break
        log(f"Prompt: answer {tries} wasn't usable ({'; '.join(problems(brief, keywords)[:3])})")
        brief = None
    notes = {"tries": tries, "seconds": round(time.time() - t0, 1), "fixes": []}
    if brief is None:
        notes["failed"] = True
        return None, notes
    brief, notes["fixes"] = guard(brief, keywords, title, description, prompt, only)
    if cached:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps({"brief": brief, "notes": notes}, indent=1))
    return brief, notes
