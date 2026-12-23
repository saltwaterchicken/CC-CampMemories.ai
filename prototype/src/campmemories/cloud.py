"""Claude (cloud AI), chosen per video, with the user's own Anthropic API key (Settings → Cloud AI, kept on the NAS).

Two jobs, both from text only (never video, pictures, file names or paths):
- **Reads the Prompt**: the same instructions and checks as the local "model" interpreter (interpret.py), answered
  by Claude. Cached per video like the local reading, so a video's variants read once.
- **Plans the cut**: the moments the local analysis found (each as a line of text: day, camera, length, score, the
  shot's description, what's said, which part of the brief it fits) go to Claude, which picks and orders them.
  The planner then applies its own rules to those picks (drone limit, no near-duplicates, the music's cuts, the
  length) and fills any gap with its own choices, so the video is never worse off for Claude's mistakes.

Money: the NAS keeps the month's spend and the cap ($25 by default). A claimed job carries the key and what's
left; each call is priced from its usage and reported to the NAS at once (`on_usage`). No call starts with less
than MIN_LEFT_USD left. If anything goes wrong (no key, cap, network, a refusal, a bad answer) the video is made
locally and the report says why.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Callable

MODEL = "claude-opus-5-5"
BETAS = ["server-side-fallback-2026-07-01"]   # a declined request is re-run on Anthropic's chosen fallback model
# USD per million tokens: input, output, cache write (5 min), cache read. A model not listed (a fallback that
# answered) is priced like Opus 4.8, the dearest likely one, so the cap errs on the safe side.
PRICES = {"claude-opus-5-5": (4.0, 20.0, 5.0, 0.20)}
OTHER_PRICE = (5.0, 25.0, 6.25, 0.50)
MIN_LEFT_USD = 0.75       # a call with a long answer costs about this at most
CANDIDATES = 180          # moments sent for the plan, best first (about 100 tokens each)
PER_CLIP = 6              # at most this many from one clip, so long takes don't crowd out the rest
SPEECH_CHARS = 220
READ_EFFORT, PLAN_EFFORT = "medium", "high"


class CloudError(Exception):
    """Claude couldn't be used for this step; the local way is used instead."""


def price(model: str, usage) -> float:
    i, o, cw, cr = PRICES.get(model, OTHER_PRICE)
    get = lambda k: getattr(usage, k, None) or 0  # noqa: E731
    return (get("input_tokens") * i + get("output_tokens") * o + get("cache_creation_input_tokens") * cw
            + get("cache_read_input_tokens") * cr) / 1e6


class Session:
    """One edit's use of Claude: the key, the money left this month, and what was spent."""

    def __init__(self, key: str, left_usd: float, on_usage: Callable[[dict], None] | None = None, client=None):
        self.key, self.left, self.on_usage = key, float(left_usd), on_usage or (lambda u: None)
        self._client = client
        self.calls: list[dict] = []

    @property
    def spent(self) -> float:
        return sum(c["usd"] for c in self.calls)

    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(api_key=self.key, max_retries=2, timeout=600.0)
        return self._client

    def ask(self, what: str, system: str, user: str, schema: dict, effort: str, max_tokens: int = 16000) -> dict:
        """One question with a JSON answer in `schema`. Raises CloudError when it can't be answered."""
        if self.left - self.spent < MIN_LEFT_USD:
            raise CloudError(f"less than ${MIN_LEFT_USD:.2f} is left of this month's cloud AI cap")
        t0 = time.time()
        try:
            r = self.client().beta.messages.create(
                model=MODEL, max_tokens=max_tokens, betas=BETAS, fallbacks="default",
                system=system, messages=[{"role": "user", "content": user}],
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                cache_control={"type": "ephemeral"})
        except ImportError:
            raise CloudError("this Mac's worker doesn't have the cloud extra (update the app)") from None
        except Exception as e:  # anthropic's errors, by name, so this file loads without the package
            raise CloudError(_plain(e)) from None
        u = r.usage
        call = {"what": what, "model": r.model, "usd": round(price(r.model, u), 4),
                "input_tokens": u.input_tokens or 0, "output_tokens": u.output_tokens or 0,
                "cache_read": u.cache_read_input_tokens or 0, "cache_write": u.cache_creation_input_tokens or 0,
                "seconds": round(time.time() - t0, 1)}
        self.calls.append(call)
        try:
            self.on_usage(call)
        except Exception as e:  # the NAS not hearing about it mustn't lose the answer; it's in the report
            print(f"  cloud AI: couldn't tell the server what this cost ({e})", flush=True)
        if r.stop_reason == "refusal":
            raise CloudError("Claude declined to answer")
        if r.stop_reason == "max_tokens":
            raise CloudError("Claude's answer was cut off")
        text = next((b.text for b in r.content if b.type == "text"), "")
        try:
            out = json.loads(text)
        except json.JSONDecodeError:
            raise CloudError("Claude's answer wasn't the JSON asked for") from None
        if not isinstance(out, dict):
            raise CloudError("Claude's answer wasn't the JSON asked for")
        return out

    def summary(self) -> dict:
        return {"model": MODEL, "calls": self.calls, "usd": round(self.spent, 4)}


def _plain(e: Exception) -> str:
    name, status = type(e).__name__, getattr(e, "status_code", None)
    if name == "AuthenticationError":
        return "the API key was refused; check it in Settings → Cloud AI"
    if name == "PermissionDeniedError":
        return "the API key isn't allowed to use Claude"
    if name == "RateLimitError":
        return "Claude is busy (rate limited); try again later"
    if name in ("APIConnectionError", "APITimeoutError"):
        return "couldn't reach Claude (no internet?)"
    if status is not None:
        return f"Claude answered with an error ({status}): {str(getattr(e, 'message', e))[:200]}"
    return f"couldn't use Claude ({name}: {str(e)[:200]})"


# --- reading the Prompt ----------------------------------------------------------------------------------

def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or list(props), "additionalProperties": False}


def _nullable(t: dict) -> dict:
    return {"anyOf": [t, {"type": "null"}]}


def read_schema() -> dict:
    """Brief v3 (interpret.py) as a JSON schema, so Claude's answer always parses."""
    from . import interpret as I
    s = {"type": "string"}
    strs = {"type": "array", "items": s}
    return _obj({
        "shape": {"type": "array", "items": _obj({"part": s, "share": {"type": "number"},
                                                  "pace": {"type": "string", "enum": list(I.PACES)}})},
        "look_for": {"type": "array", "items": _obj({"text": s, "weight": {"type": "number"},
                                                     "keyword": _nullable(s)})},
        "first": _nullable(s), "last": _nullable(s),
        "avoid": {"type": "array", "items": _obj({"text": s, "strict": {"type": "boolean"}})},
        "mood": {"type": "string", "enum": list(I.MOODS)},
        "pace": {"type": "string", "enum": list(I.PACES)},
        "only": strs,
        "footage_hints": {"type": "array", "items": _obj({"kind": {"type": "string", "enum": list(I.HINT_KINDS)},
                                                          "text": s})},
        "assumed": strs, "couldnt_promise": strs, "couldnt_use": strs,
    })


def reader(session: Session):
    """A `generate` for interpret.read that asks Claude (the JSON comes back as text, as the local model's does)."""
    schema = read_schema()

    def generate(system: str, user: str, max_tokens: int, retry: str | None = None) -> str:
        return json.dumps(session.ask("read the Prompt", system, user, schema, READ_EFFORT))
    return generate


# --- planning the cut ------------------------------------------------------------------------------------

PLAN_INSTRUCTIONS = """You are the editor of short videos made from a summer camp's own footage.
You get the brief for one video (what the person asked for, already read into a plan) and a list of candidate
moments the analysis found in the footage. Each moment is one line of text: an id, the day, the camera, how
long it is, its score (0 to 1: how lively, sharp and well lit it is against the rest of that camera's footage),
what the shot shows (a description written by a vision model, which can be wrong about who people are), what
is said in it (speech to text), and which parts of the brief it fits. You never see the pictures.

Pick the moments for the video and put them in the order they should play.
- Follow the brief: its shape (parts in order, each about its share of the length), what to look for, what to
  open and end on, what to avoid, the mood and the pace.
- Pick about the number of shots asked for. Every shot must earn its place: favour moments that clearly show
  what the brief asks for, with people doing things, and good scores. A weak match is worse than a strong
  moment that fits the mood.
- Variety: avoid two shots that look alike (same day, same camera, same activity and setting) unless the brief
  is about that one thing; mix days and cameras when the footage allows.
- Order for a story: an opening that sets the scene or matches the brief's first, a build through the parts,
  and an ending that lands (the brief's last, or a warm or strong moment). Night and campfire moments are
  valuable; a dark score is not a flaw.
- Moments marked "used lately" were in recent videos: pick them only if nothing else does the job.
- Moments marked "drone" count against a drone limit the editor enforces; don't lean on them.
- Use only ids from the list. Never invent moments.
- part: the number of the brief's shape part (0 for the first) the shot belongs to, or 0 if the brief has no shape.
- why: a few words on what the shot does for the video.
- notes: one or two sentences for the person on how you built the video, and anything the footage couldn't give.
Answer with the JSON only."""


def plan_schema() -> dict:
    s = {"type": "string"}
    return _obj({"picks": {"type": "array", "items": _obj({"id": {"type": "integer"}, "part": {"type": "integer"},
                                                           "why": s})},
                 "notes": s})


def _fmt_t(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _described(cache_root: Path, fp: str, memo: dict) -> list[dict]:
    if fp not in memo:
        from . import describe as D
        from .media import ClipCache
        got = ClipCache(cache_root, fp).load("describe", D.DESCRIBE_VERSION)
        memo[fp] = [r for r in (got or {}).get("shots") or [] if not r.get("error")] if isinstance(got, dict) else []
    return memo[fp]


def _spoken(cache_root: Path, fp: str, memo: dict) -> list[dict]:
    if fp not in memo:
        from . import analyze as A
        from .media import ClipCache
        memo[fp] = ClipCache(cache_root, fp).load("speech", A.SPEECH_VERSION) or []
    return memo[fp]


def candidates(scored: list[dict], clips: dict, cache_root: Path, used: list | None = None,
               limit: int = CANDIDATES, per_clip: int = PER_CLIP) -> list[dict]:
    """The moments Claude chooses from: the best by score (after the Prompt's matching and the cooldown), at most
    `per_clip` from one clip, never one an earlier variant used, plus the brief's first and last."""
    taken = defaultdict(list)
    for fp, a, b in used or []:
        taken[fp].append((float(a), float(b)))
    fresh = [m for m in scored if not any(m["start"] < b and m["end"] > a for a, b in taken.get(m["fp"], ()))]
    out, per, ids = [], defaultdict(int), set()
    for m in [m for m in fresh if m.get("_must")] + sorted(fresh, key=lambda m: -m["score"]):
        if len(out) >= limit or id(m) in ids or (per[m["fp"]] >= per_clip and not m.get("_must")):
            continue
        out.append(m)
        ids.add(id(m))
        per[m["fp"]] += 1
    return out


def moment_lines(cands: list[dict], clips: dict, cache_root: Path, shape: list[dict]) -> str:
    """One line of text per candidate. No file names, paths or pictures leave the Mac."""
    desc_memo, speech_memo, lines = {}, {}, []
    cams = {}
    top = max((m["score"] for m in cands), default=1.0) or 1.0
    for i, m in enumerate(cands):
        c = clips[m["fp"]]
        cam = cams.setdefault(c.get("camera") or "?", f"camera {len(cams) + 1}")
        bits = [f"[{i}] {c.get('day') or 'day ?'}, {cam}, {m['end'] - m['start']:.0f}s at {_fmt_t(m['start'])} "
                f"of a {_fmt_t(c.get('duration') or 0)} clip, score {min(1.0, m['score'] / top):.2f}"]
        flags = [f for f, on in (("dark", m.get("dark")), ("drone", c.get("drone")), ("used lately", m.get("recent")),
                                 (f"{c.get('stars')} stars", (c.get("stars") or 0) > 0)) if on]
        if flags:
            bits.append(", ".join(flags))
        shots = [r for r in _described(cache_root, m["fp"], desc_memo) if r["start"] < m["end"] and r["end"] > m["start"]]
        if shots:
            r = max(shots, key=lambda r: min(r["end"], m["end"]) - max(r["start"], m["start"]))
            what = "; ".join(str(r[k]) for k in ("description", "activity", "setting", "people", "time_of_day", "text")
                             if r.get(k) and str(r[k]).lower() not in ("none", "null", "n/a", "unknown"))
            if what:
                bits.append(f"shows: {what}")
        said = " ".join(s.get("text", "").strip() for s in _spoken(cache_root, m["fp"], speech_memo)
                        if s["start"] < m["end"] and s["end"] > m["start"]).strip()
        if said:
            bits.append(f'said: "{said[:SPEECH_CHARS]}{"…" if len(said) > SPEECH_CHARS else ""}"')
        if c.get("keywords"):
            bits.append("keywords: " + ", ".join(c["keywords"][:8]))
        if m.get("prompt"):
            bits.append(f"matches \"{m['prompt']['phrase']}\" by {m['prompt']['how']}")
        if m.get("_must"):
            bits.append(f"the brief's {m['_must']}")
        fits = m.get("_parts") or []
        if shape and fits and max(fits) > 0:
            k = max(range(len(fits)), key=lambda j: fits[j])
            bits.append(f"fits part {k}")
        lines.append(" | ".join(bits))
    return "\n".join(lines)


def plan_request(brief: dict, title: str, description: str, length: float, edit_for: str, shots: int,
                 music: bool, lines: str) -> str:
    keep = {k: brief.get(k) for k in ("prompt", "wants", "first", "last", "avoid", "shape", "mood", "pace",
                                      "footage_hints") if brief.get(k)}
    return (f"Title: {title}\nDescription: {description}\nLength: {length:g} seconds, edited for {edit_for}"
            f"{', cut to music (the music sets each shot length)' if music else ''}\n"
            f"Shots wanted: about {shots}\n\nBrief:\n{json.dumps(keep, indent=1, sort_keys=True)}\n\n"
            f"Candidate moments ({lines.count(chr(10)) + 1 if lines else 0}):\n{lines}")


def plan(session: Session, brief: dict, cands: list[dict], clips: dict, cache_root: Path, title: str,
         description: str, length: float, edit_for: str, shots: int, music: bool) -> dict:
    """Claude's picks, marked on the moments: m["_pick"] = its place in the order, m["_pick_part"], m["_why"].
    Returns {"picks", "notes", "sent"}; raises CloudError."""
    shape = brief.get("shape") or []
    lines = moment_lines(cands, clips, cache_root, shape)
    user = plan_request(brief, title, description, length, edit_for, shots, music, lines)
    got = session.ask("plan the cut", PLAN_INSTRUCTIONS, user, plan_schema(), PLAN_EFFORT)
    picks, seen = [], set()
    for p in got.get("picks") or []:
        i = p.get("id")
        if not isinstance(i, int) or not 0 <= i < len(cands) or i in seen:
            continue
        seen.add(i)
        m = cands[i]
        m["_pick"] = len(picks)
        part = p.get("part") if isinstance(p.get("part"), int) else 0
        m["_pick_part"] = min(max(part, 0), max(len(shape) - 1, 0))
        m["_why"] = str(p.get("why") or "")[:200]
        picks.append(i)
    if not picks:
        raise CloudError("Claude picked no moments from the list")
    return {"picks": len(picks), "notes": str(got.get("notes") or "")[:600],
            "sent": {"moments": len(cands), "characters": len(user)}}


def arrange_for(brief: dict, cfg, features=None, music: bool = False):
    """The order Claude gave. A moment the planner added to fill a gap goes right after the last of Claude's
    picks before it in capture order, but never before Claude's opening shot or after its closing one. With a
    Shape and no music, each part's pace then sets its shots' lengths."""
    shape = brief.get("shape") or []

    def go(picked: list[dict]) -> list[dict]:
        ranks = sorted(p["_m"]["_pick"] for p in picked if p["_m"].get("_pick") is not None)
        if not ranks:
            return picked
        opener, closer = ranks[0], ranks[-1]
        keyed, last = [], opener
        for n, p in enumerate(picked):  # picked arrives in capture order
            r = p["_m"].get("_pick")
            if r is not None:
                last = r
                keyed.append(((r, 0, n), p))
            else:  # after the nearest pick before it, kept inside the opener and the closer
                at = max(r for r in ranks if r < closer) if last >= closer and len(ranks) > 1 else last
                keyed.append(((at, 1, n), p))
        ordered = [p for _, p in sorted(keyed, key=lambda kp: kp[0])]
        if shape:
            part = 0
            for p in ordered:
                part = p["_m"].get("_pick_part", part)
                p["part"] = part
            if not music and features is not None:
                from .brief import _pace, pace_factor
                _pace(ordered, shape, pace_factor(brief.get("pace"), cfg), cfg, features)
        return ordered
    return go
