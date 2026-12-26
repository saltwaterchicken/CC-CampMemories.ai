"""Command line.

  campmemories ingest <folder|files...> [--season 2026]     analyze new footage once, add it to the season
  campmemories season-reel [--season 2026] [--length 60]    cut a reel from everything in the season so far
  campmemories search "rock climbing" [--season 2026]       find moments by description
  campmemories status [--season 2026]                       what's in the season: hours per day and camera
  campmemories reel <video>                                 one file in, one reel out (no season needed)
  campmemories analyze <video>                              list a single file's best moments
  campmemories worker --server http://nas:8750 --share Footage=/Volumes/Footage [--edits-out "/Volumes/CampMemories Edits"]
                                                      index the clips added to the pool on the server,
                                                      and make the queued edits
  campmemories service install --server ... --token-file ... --share ... --edits-out ...
                                                      run the worker in the background, from login on
"""

from __future__ import annotations

import argparse
import json
import os
import random
import signal
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import analyze as A
from .catalog import Catalog
from .config import Config
from .ingest import ingest
from .media import ClipCache, default_cache_root, move_old_folders
from .moments import pool_scores
from .music import analyze_track, choose_section, cut_slots, frame_lengths
from .planner import make_edl, plan_pool
from . import brief as B
from . import endcard as EC
from . import fades as F
from . import subjects as S
from .render import render, to_fcpxml, to_xmeml


def season_path(cache_root: Path, season: str) -> Path:
    return cache_root / "seasons" / f"{season}.sqlite"


def feature_loader(cache_root: Path):
    @lru_cache(maxsize=64)
    def load(fp: str) -> tuple[dict, dict]:
        cache = ClipCache(cache_root, fp)
        visual = cache.load("visual", A.VISUAL_VERSION)
        audio = cache.load("audio", A.AUDIO_VERSION)
        if audio is None:  # clip without sound
            n = len(visual["t"])
            audio = {"t": visual["t"], "rms_db": [-90.0] * n, "onset": [0.0] * n}
        return visual, audio
    return load


class ReelError(Exception):
    pass


class SameCut(ReelError):
    """The plan repeats an earlier variant's cut exactly; args[0] names that variant."""


def cut_reel(catalog: Catalog, clips: dict[str, dict], cfg: Config, cache_root: Path, out_dir: Path, *,
             length: float, label: str, music: str | None = None, camp_sound: str = "duck", crop: bool = False,
             used: list | None = None, seed: int = 0, name: str = "reel", record: dict | None = None,
             same_as=None, drone_max: dict | None = None, edit_for: str = "horizontal", export_both: bool = False,
             prompt: str | None = None, interpreter: str = "simple", title: str = "", description: str = "",
             keyword_counts: dict[str, int] | None = None, recent: list | None = None, proxies_left_out: int = 0,
             cloud=None, cloud_off: str | None = None, end_card: dict | None = None,
             fade_in: float = 0, fade_out: float = 0, progress=None, log=print) -> dict:
    """Plan, render and report a reel from `clips` into out_dir. Raises ReelError when nothing can be cut.
    A non-zero seed nudges every moment's score a little (cfg.variant_jitter), for another version of the same
    brief. With `record` (the edit's params), the moments used are saved in the catalog. `same_as(picks)` may
    name an earlier cut the plan repeats; then SameCut is raised before anything is written or rendered.
    `edit_for` ("horizontal" or "vertical") is the shape the moments and crops are chosen for; `export_both`
    also renders the same cut in the other shape. `prompt` is read by `interpreter` (brief.py) into a brief
    that favours matching moments and can set the first and last. The "model" interpreter also reads `title`
    and `description` with the library's `keyword_counts`, and its brief adds Avoid, a Shape (parts in order,
    each with its share and pace) and the video's pace. `recent` ([fp, in, out] used by the last few other
    videos) lowers those moments' scores (cfg.recent_weight), so videos don't keep repeating the same shots;
    `proxies_left_out` (the server's count of proxies dropped in favour of their originals) is for the report.
    `cloud` (a cloud.Session) has Claude read the Prompt and plan the cut from text; any step it can't do is done
    here as usual, and the report says what was sent, what it cost and what fell back. `cloud_off`: why the
    server didn't give this video Claude though it asked (no key, the month's cap), for the report.
    `end_card` ({"horizontal": a card from endcard.load, "vertical": its own version, or the same card}) is laid
    over the end; the video keeps its length and the final shot is held under it as far as its footage goes.
    `fade_in` and `fade_out` are seconds from and to black (fades.py)."""
    if edit_for not in SHAPES:
        raise ValueError(f"edit_for must be one of {', '.join(SHAPES)}")
    if not clips:
        raise ReelError("Nothing to cut: no clips match.")
    rows = catalog.moments(list(clips))
    scored = pool_scores(rows, cfg)
    apply_stars(scored, clips, cfg)
    lowered = cool_down(scored, recent or [], cfg)
    if lowered:
        log(f"Cooldown: {lowered} moment(s) used by recent videos are less likely this time")
    cloud_info = {"fell_back": []} if cloud is not None else None
    brief = None
    if cloud is not None and (prompt or "").strip():
        brief = B.claude(prompt.strip(), cloud, title=title, description=description, length=length,
                         edit_for=edit_for, keywords=keyword_counts or {}, cache_dir=cache_root / "briefs", log=log)
        if brief is None:
            cloud_info["fell_back"].append("reading the Prompt")
    if brief is None:
        brief = B.interpret(prompt, interpreter, title=title, description=description, length=length,
                            edit_for=edit_for, keywords=keyword_counts or {}, cache_dir=cache_root / "briefs", log=log)
    matched = B.match(brief, scored, cache_root, cfg, log, clips) if brief["wants"] else None
    scored, avoided = B.avoid(brief, scored, cache_root, cfg, log, clips)
    if matched is not None or avoided:
        matched = {**(matched or {}), "avoided": avoided}
    if not scored:
        raise ReelError("Nothing to cut: every moment matched something the Prompt said never to show.")
    B.parts(brief, scored, cache_root, cfg, clips)
    if seed:
        rng = random.Random(seed)
        for m in scored:
            m["score"] *= 1 + cfg.variant_jitter * rng.uniform(-1, 1)
    track = slots = None
    if music:
        track = analyze_track(str(Path(music).expanduser().resolve()))
        slots = cut_slots(track, *choose_section(track, length), cfg)
        log(f"Music: {track.tempo:.0f} BPM, {len(slots)} cuts from {slots[0][0]:.1f}s")
    drone_cap = None
    if drone_max:
        drone_cap = (length * drone_max["value"] / 100 if drone_max["unit"] == "pct" else drone_max["value"] * 60)
    if edit_for == "vertical":
        vertical_scores(scored, clips, crop, cache_root, cfg, log)
    arrange = B.arrange_for(brief, cfg, feature_loader(cache_root), bool(slots))
    if cloud is not None:
        from . import cloud as C
        pace = B.pace_factor(brief.get("pace"), cfg)
        shots = len(slots) if slots else max(1, round(length / ((cfg.clip_min_s + cfg.clip_max_s) / 2 * pace)))
        cands = C.candidates(scored, clips, cache_root, used)
        log(f"Claude: planning the cut from {len(cands)} moments (text only)")
        try:
            cloud_info["plan"] = C.plan(cloud, brief, cands, clips, cache_root, title, description, length,
                                        edit_for, shots, bool(slots))
            arrange = C.arrange_for(brief, cfg, feature_loader(cache_root), bool(slots))
            log(f"Claude: picked {cloud_info['plan']['picks']} moments")
        except C.CloudError as e:
            cloud_info["fell_back"].append(f"planning the cut ({e})")
            log(f"Claude: couldn't plan the cut ({e}); planning it on this Mac")
    edl_clips, stats = plan_pool(scored, clips, length, cfg, feature_loader(cache_root), used or [],
                                 [b - a for a, b in slots] if slots else None, drone_cap_s=drone_cap,
                                 arrange=arrange, pace=B.pace_factor(brief.get("pace"), cfg))
    if cloud is not None:
        stats["cloud"] = {**cloud.summary(), **cloud_info}
    elif cloud_off:
        stats["cloud"] = {"off": cloud_off}
        log(f"Claude: not used ({cloud_off}); made on this Mac")
    stats["recent_lowered"] = lowered
    stats["recent_picked"] = sum(1 for c in edl_clips if c.get("recent"))
    stats["proxies_left_out"] = proxies_left_out
    if not edl_clips:
        raise ReelError("No usable moments found (everything was too dark, blurry or already used).")
    unfilled = len(slots) - len(edl_clips) if slots else 0
    n_slots = len(slots or [])
    if end_card:
        last = edl_clips[-1]
        room = None
        if drone_cap is not None and clips[last["fp"]].get("drone"):
            room = max(0.0, drone_cap - sum(c["src_out"] - c["src_in"] for c in edl_clips[:-1]
                                            if clips[c["fp"]].get("drone")))
        edl_clips, held = EC.hold_last(edl_clips, scored, end_card[edit_for]["duration"], cfg,
                                       slots=slots[:len(edl_clips)] if slots else None, used=used, room_s=room)
        stats["drone_s"] = round(sum(c["src_out"] - c["src_in"] for c in edl_clips if clips[c["fp"]].get("drone")), 1)
        stats["recent_picked"] = sum(1 for c in edl_clips if c.get("recent"))
        if slots:
            slots = held
    earlier = same_as(edl_clips) if same_as else None
    if earlier:
        raise SameCut(earlier)
    sources = {fp: {k: c[k] for k in ("path", "name", "day", "camera", "probe", "crop")} for fp, c in clips.items()}
    if not crop:
        for s in sources.values():
            s["crop"] = {"top": 0, "bottom": 0}
    edl = make_edl(sources, edl_clips, length, "pool-heuristic-v1")
    if brief["wants"] or brief["ignored"] or brief.get("only") or brief.get("read"):
        edl["brief"] = {**brief, "matched": matched}
    if track:
        add_music(edl, track, slots[:len(edl_clips)], cache_root, camp_sound, cfg)
        if end_card:
            edl["music"]["fade_s"] = cfg.end_card_fade_s
        if unfilled > 0:
            log(f"Only {n_slots - unfilled} of {n_slots} music cuts could be filled; the reel is shorter.")
    fades = F.plan(fade_in, fade_out, edl["length"], cfg, music=bool(track), card=bool(end_card))
    if fades and track and fades["out_s"]:
        edl["music"]["fade_s"] = fades["sound_out_s"]
    shapes = [edit_for] + ([s for s in SHAPES if s != edit_for] if export_both else [])
    out_dir.mkdir(parents=True, exist_ok=True)
    files, main = [], None
    for k, shape in enumerate(shapes):
        e = shaped(edl, shape, cache_root, cfg)
        base = name + (" - Vertical" if shape == "vertical" else "")
        e["shape"], e["edited_for"] = shape, edit_for
        if end_card:
            e["end_card"] = end_card[shape]
        if fades:
            e["fades"] = fades
        edl_name = "edl.json" if k == 0 else f"edl - {shape.title()}.json"
        (out_dir / edl_name).write_text(json.dumps(e, indent=2))
        files.append(edl_name)
        if shape == "horizontal":  # Final Cut's own crops aren't written yet, so no FCPXML for vertical
            (out_dir / f"{base}.fcpxml").write_text(to_fcpxml(e, label))
            files.append(f"{base}.fcpxml")
        (out_dir / f"{base} - Premiere.xml").write_text(to_xmeml(e, label + (" (vertical)" if shape == "vertical" else "")))
        files.append(f"{base} - Premiere.xml")
        o = e["output"]
        log(f"Rendering {len(edl_clips)} clips from {len(e['sources'])} file(s), {e['length']:.1f}s "
            f"at {o['width']}x{o['height']} ({shape})")
        part = (lambda f, k=k: progress((k + f) / len(shapes))) if progress else None
        render(e, out_dir / f"{base}.mp4", cfg, progress=part)
        files.append(f"{base}.mp4")
        main = main or e
    (out_dir / "report.md").write_text(report(main, stats, clips, rows, crop, cfg))
    files.append("report.md")
    if record is not None:
        catalog.record_edit(label, main["length"], str(out_dir), record, edl_clips)
    return {"out_dir": out_dir, "length": main["length"], "clips": edl_clips, "sources": len(main["sources"]),
            "pool_s": sum(c.get("duration") or 0 for c in clips.values()), "stats": stats, "files": files}


SHAPES = ("horizontal", "vertical")


def cloud_section(stats: dict, edl: dict) -> list[str]:
    """The report's Claude (cloud) part: what it did, what was sent, what it cost, and what fell back."""
    c = stats["cloud"]
    b = edl.get("brief") or {}
    lines = ["", "## Claude (cloud)", ""]
    if c.get("off"):
        return lines + [f"- Not used: {c['off']}. This video was made on this Mac; nothing was sent."]
    if b.get("interpreter") == "claude":
        lines.append("- **Read the Prompt**" + (" (this video's earlier reading, no new cost)"
                                                if (b.get("read") or {}).get("cached") else ""))
    plan = c.get("plan")
    if plan:
        kept = stats.get("cloud_kept", 0)
        lines.append(f"- **Planned the cut:** picked {plan['picks']} of the {plan['sent']['moments']} moments sent; "
                     f"{kept} made it in" + (f" (the rest broke a rule here: length, drone limit, a near-duplicate "
                                            f"or too close in one file)" if kept < plan["picks"] else "")
                     + (f"; this Mac added {len(edl['clips']) - kept} to fill the length"
                        if len(edl["clips"]) > kept else ""))
        if plan.get("notes"):
            lines.append(f"- Claude's notes: {plan['notes']}")
    for what in c.get("fell_back") or []:
        lines.append(f"- Done on this Mac instead: {what}")
    lines.append("- Sent: text only. " + ("The Title, Description and Prompt with the keyword list; " if b.get(
        "interpreter") == "claude" else "") + (f"{plan['sent']['moments']} moments as one line each (day, camera, "
        f"length, score, the shot's description, what's said, keywords). " if plan else "")
        + "No video, pictures, file names or paths.")
    calls = c.get("calls") or []
    if calls:
        lines.append(f"- Cost: **${c['usd']:.2f}** (" + "; ".join(
            f"{k['what']}: {k['input_tokens'] + k['cache_read'] + k['cache_write']:,} tokens in, "
            f"{k['output_tokens']:,} out, ${k['usd']:.3f}" + (f", answered by {k['model']}" if k["model"] != c["model"] else "")
            for k in calls) + ")")
    else:
        lines.append("- Cost: nothing this time")
    return lines


def cool_down(scored: list[dict], recent: list, cfg: Config) -> int:
    """Moments that overlap what recent videos used get their score cut to cfg.recent_weight of it (they can
    still win, if they're far better than anything else). Returns how many were lowered."""
    used: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for fp, a, b in recent:
        used[fp].append((float(a), float(b)))
    n = 0
    for m in scored:
        if any(m["start"] < b and m["end"] > a for a, b in used.get(m["fp"], ())):
            m["score"] *= cfg.recent_weight
            m["recent"] = True
            n += 1
    return n


def apply_stars(scored: list[dict], clips: dict, cfg: Config) -> None:
    """Someone rated the clip in CC Media Sherpa or Premiere: lean towards (or away from) its moments, a little.
    Rejects (-1) never reach here: the server leaves them out."""
    for m in scored:
        stars = clips.get(m["fp"], {}).get("stars")
        if stars and stars > 0:
            m["score"] *= 1 + cfg.star_weight * (stars - 3)


def _frac(src: dict) -> float:
    p, cr = src["probe"], src["crop"]
    return S.crop_frac(p["width"], p["height"] - cr["top"] - cr["bottom"])


def vertical_scores(scored: list[dict], clips: dict, crop: bool, cache_root: Path, cfg: Config, log=print) -> None:
    """Editing for vertical: weigh each moment by how much of its subject a 9:16 window can hold."""
    known = 0
    for fp, c in clips.items():
        subj = S.for_clip(cache_root, fp)
        known += subj is not None
        cr = c["crop"] if crop else {"top": 0, "bottom": 0}
        frac = _frac({"probe": c["probe"], "crop": cr})
        for m in scored:
            if m["fp"] != fp:
                continue
            fit = (S.best_window(S.in_range(subj, m["start"], m["end"]), frac, cfg)[1] if subj
                   else cfg.vertical_unknown_fit)
            m["vfit"] = fit
            m["score"] *= 1 - cfg.vertical_fit_weight + cfg.vertical_fit_weight * fit
    log(f"Vertical: subjects known for {known} of {len(clips)} clip(s)"
        + ("; the rest are judged when picked" if known < len(clips) else ""))


def shaped(edl: dict, shape: str, cache_root: Path, cfg: Config) -> dict:
    """A copy of the EDL for one output shape. Vertical: every shot gets a full-height 9:16 window over its
    subject, and the output is cfg.vertical_size. Horizontal: the shots as they are."""
    import copy

    e = copy.deepcopy(edl)
    if shape == "horizontal":
        for c in e["clips"]:
            c.pop("window", None)
        return e
    e["output"]["width"], e["output"]["height"] = cfg.vertical_size
    subj_cache: dict[str, dict | None] = {}
    for c in e["clips"]:
        src = e["sources"][c["fp"]]
        p, cr = src["probe"], src["crop"]
        if c["fp"] not in subj_cache:
            subj_cache[c["fp"]] = S.for_clip(cache_root, c["fp"])
        subj = subj_cache[c["fp"]]
        boxes = S.in_range(subj, c["src_in"], c["src_out"])
        if subj is None and S.available():
            try:
                boxes = S.sample_original(Path(p["path"]), c["src_in"], c["src_out"])
            except Exception:  # the crop just stays centred
                boxes = []
        frac = _frac(src)
        x0, fit = S.best_window(boxes, frac, cfg)
        w = int(round(frac * p["width"])) // 2 * 2
        x = min(max(0, int(round(x0 * p["width"]))), p["width"] - w)
        c["window"] = {"x": x, "y": cr["top"], "w": w, "h": p["height"] - cr["top"] - cr["bottom"]}
        c["vfit"] = round(fit, 3)
    return e


def make_reel(catalog: Catalog, fps: list[str] | None, days: list[str] | None, cfg: Config, args,
              label: str, record: bool) -> int:
    """Plan, render and report a reel from the given clips (all clips in the catalog if fps is None)."""
    clips = {c["fp"]: c for c in catalog.clips(days) if fps is None or c["fp"] in fps}
    used = [] if getattr(args, "allow_reuse", True) else catalog.recent_uses(cfg.reuse_cooldown_edits)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out_dir = Path(args.out).expanduser() / f"{label}_reel_{stamp}"
    crop_on = (cfg.crop_burnins or args.crop_burnins) and not args.no_crop_burnins
    try:
        card = EC.load(Path(args.end_card).expanduser().resolve(), Path(args.end_card).stem, cfg) if args.end_card else None
        upright = args.end_card_vertical
        cards = card and {"horizontal": card, "vertical": EC.load(Path(upright).expanduser().resolve(),
                                                                  Path(upright).stem, cfg) if upright else card}
    except ValueError as e:
        print(f"campmemories: {e}", file=sys.stderr)
        return 1
    try:
        made = cut_reel(catalog, clips, cfg, Path(args.cache), out_dir, length=args.length, label=f"{label} reel {stamp}",
                        music=args.music, camp_sound=args.camp_sound, crop=crop_on, used=used, end_card=cards,
                        fade_in=args.fade_in, fade_out=args.fade_out,
                        edit_for=args.edit_for, export_both=args.export_both, prompt=args.prompt,
                        interpreter=args.interpreter, title=args.title or "", description=args.description or "",
                        keyword_counts=dict(Counter(k for c in clips.values() for k in c.get("keywords") or [])),
                        record={"length": args.length, "days": days} if record else None,
                        log=lambda m: print(m, flush=True))
    except ReelError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"\nDone -> {out_dir}")
    for c in made["clips"]:
        print(f"  {c['day']} {c['camera']:<12} {c['name'][:38]:<38} {c['src_in']:8.2f}-{c['src_out']:<8.2f} "
              f"score {c['score']:.2f}  {c['reason']}")
    return 0


def add_music(edl: dict, track, slots: list, cache_root: Path, camp_sound: str, cfg: Config) -> None:
    fps = edl["output"]["fps_num"] / edl["output"]["fps_den"]
    for c, frames in zip(edl["clips"], frame_lengths(slots, fps)):
        c["out_frames"] = frames
        # Pop-up only when the cue is actually heard inside this clip (a cue often follows the action)
        speech = ClipCache(cache_root, c["fp"]).load("speech", A.SPEECH_VERSION) or []
        heard = [s for s in A.find_cues(speech, cfg) if s["start"] < c["src_out"] and s["end"] > c["src_in"]]
        c["popup"] = camp_sound == "duck" and bool(heard)
        c["camp_gain"] = 0.0 if camp_sound == "mute" else cfg.camp_popup if c["popup"] else cfg.camp_duck
    edl["length"] = round(sum(c["out_frames"] for c in edl["clips"]) / fps, 3)
    edl["music"] = {"path": track.path, "start": slots[0][0], "length": edl["length"],
                    "tempo": track.tempo, "track_duration": track.duration,
                    "dip": cfg.music_dip, "fade_s": cfg.music_fade_s}


def read_section(b: dict, edl: dict, m: dict) -> list[str]:
    """"How your Prompt was read": the model's brief in plain words (nothing for Simple's)."""
    r = b.get("read") or {}
    out = []
    if r.get("by", "").startswith("simple"):
        out += [f"- Read by Simple: {r['by'].split(': ', 1)[-1]}.", ""]
    if b.get("interpreter") != "model":
        return out
    secs = f" in {r['seconds']:.0f} s" if r.get("seconds") and not r.get("cached") else ""
    out += ["### How your Prompt was read", "",
            f"Read by the language model{secs}{' (an earlier reading of the same Prompt, reused)' if r.get('cached') else ''}. "
            f"Mood: **{b.get('mood') or 'not set'}**, pace: **{b.get('pace') or 'medium'}**.", ""]
    shape = b.get("shape") or []
    if shape:
        out.append("**Shape**, in order:")
        clips = edl["clips"]
        for k, part in enumerate(shape):
            secs_used = sum(c["src_out"] - c["src_in"] for c in clips if c.get("part") == k)
            out.append(f"{k + 1}. {part['part']}: {part['share'] * 100:.0f}% of the length, {part['pace']} "
                       f"({sum(1 for c in clips if c.get('part') == k)} shot(s), {secs_used:.0f} s)")
        out.append("")
    items = b.get("avoid") or []
    if items:
        hit = (m or {}).get("avoided") or {}
        out.append("**Avoid:** " + "; ".join(
            f"{a['text']} ({'never shown' if a.get('strict') else 'kept to a minimum'}"
            + (f", {hit.get(a['text'], 0)} moment(s) matched" if hit else "") + ")" for a in items))
    hints = b.get("footage_hints") or []
    if hints:
        out.append("**Footage hints** (not used to filter yet; pick these folders when queuing): "
                   + "; ".join(f"{h.get('text')} ({h.get('kind')})" for h in hints))
    for title, key in (("Assumed", "assumed"), ("Couldn't promise", "couldnt_promise"), ("Couldn't use", "couldnt_use")):
        if b.get(key):
            out.append(f"**{title}:**")
            out += [f"- {x}" for x in b[key]]
    if r.get("fixes"):
        out.append("**Checked by the app:**")
        out += [f"- {x}" for x in r["fixes"]]
    return out + [""]


def report(edl: dict, stats: dict, clips: dict, rows: list[dict], crop_on: bool, cfg: Config) -> str:
    by_day = defaultdict(lambda: [0.0, 0, 0.0])
    for c in clips.values():
        by_day[c["day"]][0] += c["duration"]
        by_day[c["day"]][1] += 1
        by_day[c["day"]][2] += c.get("unusable_s") or 0.0
    picks_day = defaultdict(int)
    for c in edl["clips"]:
        picks_day[c["day"]] += 1
    lines = [
        f"# CampMemories.ai reel report", "",
        f"- Pool: **{stats['pool_clips']} clips, {stats['pool_hours']} h** over {stats['days']} day(s)",
        f"- Candidate moments: {stats['candidates']} usable of {len(rows)} "
        f"(the rest had nothing visible, were blown out, or were among the blurriest daylight moments for their camera)",
        f"- **Dark footage:** {sum(r['luma'] < cfg.night_luma for r in rows)} dark moments, "
        f"{stats['dark_candidates']} usable; the reel uses {stats['dark_picked']} "
        f"(at least {stats['dark_quota']} guaranteed)",
        f"- **Drone footage:** " + (
            f"{stats['drone_clips']} drone clip(s) in the sources; the reel uses {stats['drone_s']:.1f}s"
            + (f" (limit {stats['drone_cap_s']:.1f}s)" if stats.get("drone_cap_s") is not None else " (no limit)")
            if stats.get("drone_clips") else "none in the sources"),
        f"- Excluded as used in recent edits: {stats['excluded_as_recently_used']}",
        *([f"- Used by recent videos (less likely this time): {stats['recent_lowered']} moment(s); "
           f"{stats['recent_picked']} of them made it in anyway"] if stats.get("recent_lowered") else []),
        *([f"- Proxies left out (their originals are in the sources): {stats['proxies_left_out']}"]
          if stats.get("proxies_left_out") else []),
        f"- Skipped for variety: " + (", ".join(f"{v} {k}" for k, v in stats["skipped"].items()) or "none"),
        f"- Reel: {len(edl['clips'])} clips, {edl['length']:.1f}s, "
        f"{edl['output']['width']}x{edl['output']['height']}, edited for **{edl.get('edited_for', 'horizontal')}**"
        + (" (vertical crops placed over each shot's subject)" if edl.get("shape") == "vertical" else ""), "",
        "| Day | Clips | Footage | Unusable (dark/blown) | Picks |", "|---|---|---|---|---|",
    ]
    for d in sorted(by_day):
        s, n, u = by_day[d]
        lines.append(f"| {d} | {n} | {s / 60:.1f} min | {u / 60:.1f} min | {picks_day[d]} |")
    gone = [r for r in rows if r["luma"] < cfg.night_luma and r["cull"]]
    if gone:
        lines += ["", "**Dark moments left out (nothing visible):**"]
        lines += [f"- {clips[r['fp']]['name']} {r['start']:.1f}-{r['end']:.1f}s" for r in gone]
    crops = [(s["name"], s["crop"]) for s in edl["sources"].values() if s["crop"]["top"] or s["crop"]["bottom"]]
    lines += ["", f"**Burn-in crop:** {'on' if crop_on else 'off'}"]
    for name, cr in crops:
        lines.append(f"- {name}: cropped {cr['top']} px top, {cr['bottom']} px bottom")
    if edl.get("music"):
        m = edl["music"]
        lines.append(f"- Music: {Path(m['path']).name}, {m['tempo']:.0f} BPM, from {m['start']:.1f}s; "
                     f"{sum(c['popup'] for c in edl['clips'])} camp-sound pop-up(s)")
    card = edl.get("end_card")
    if card:
        kind = {"none": "no transparency, so it covers the picture", "straight": "transparent",
                "premultiplied": "transparent (premultiplied)"}[card["alpha"]]
        last, shown = edl["clips"][-1], min(card["duration"], edl["length"])
        alone = last["src_out"] - last["src_in"]
        lines.append(f"- End card: {card['name']} ({kind}), over the last {shown:.1f}s; "
                     + ("all of it over the final shot" if alone >= shown - 0.1 else
                        f"the final shot is under its last {alone:.1f}s, as long as it could be held")
                     + (" (held longer for it)" if last.get("held") else ""))
    if edl.get("fades"):
        f = edl["fades"]
        lines.append("- Fades: " + " and ".join(
            [f"in from black over {f['in_s']:g}s"] * bool(f["in_s"]) + [f"out to black over {f['out_s']:g}s"] * bool(f["out_s"]))
            + (", with the end card staying on top" if card and f["out_s"] else ""))
    b = edl.get("brief")
    if b:
        m = b.get("matched") or {}
        who = "read by Claude, cloud" if b["interpreter"] == "claude" else f"{b['interpreter']} interpreter"
        lines += ["", f"## Prompt ({who})", "", f"> {b['prompt']}", ""]
        lines += read_section(b, edl, m)
        if b.get("only"):
            lines.append(f"- **Only clips tagged** {', '.join('#' + t for t in b['only'])}: "
                         f"{len(clips)} clip(s) had one of them")
        tagged = m.get("tags") or {}
        for w in b["wants"]:
            tag = " (opens the video)" if w["text"] == b.get("first") else " (closes the video)" if w["text"] == b.get("last") else ""
            lines.append(f"- **{w['text']}**{tag}: weight {w['weight']:g}, "
                         + (f"{tagged[w['text']]} clip(s) with the tag, " if w["text"] in tagged else "")
                         + f"{(m.get('phrases') or {}).get(w['text'], 0)} good match(es) in the sources, "
                         f"{sum(1 for c in edl['clips'] if (c.get('prompt') or {}).get('phrase') == w['text'])} used")
        if b.get("ignored"):
            lines.append(f"- Not understood (this interpreter knows phrases, start/end, #tags and \"only #tag\"): "
                         f"{'; '.join(b['ignored'])}")
        if m and not m.get("picture"):
            lines.append("- Picture matching was off on this Mac (no vision extra); only speech was matched.")
        for place in ("first", "last"):
            if b.get(place) and not any(c.get("prompt", {}).get("phrase") == b[place] for c in
                                        (edl["clips"][:1] if place == "first" else edl["clips"][-1:])):
                lines.append(f"- No moment matched **{b[place]}** well enough to {'open' if place == 'first' else 'close'} the video.")
    if stats.get("cloud"):
        lines += cloud_section(stats, edl)
    lines += ["", "## Picks", "", "| # | Day | Camera | File | In | Out | Score | Why |", "|---|---|---|---|---|---|---|---|"]
    for i, c in enumerate(edl["clips"], 1):
        src = clips.get(c.get("fp"), {})
        cam = c["camera"] + (" (drone)" if src.get("drone") else "")
        tags = (("★" * src["stars"] + " ") if (src.get("stars") or 0) > 0 else "") + ", ".join(src.get("keywords") or [])
        lines.append(f"| {i} | {c['day']} | {cam} | {c['name']} | {c['src_in']:.2f} | {c['src_out']:.2f} "
                     f"| {c['score']:.2f} | {c['reason']}"
                     + (f", vertical fit {c['vfit']:.2f}" if "vfit" in c else "")
                     + (f"; tagged {tags.strip()}" if tags.strip() else "")
                     + (f"; prompt: {c['prompt']['phrase']} ({c['prompt']['how']}, {c['prompt']['strength']:.2f})"
                        if c.get("prompt") else "")
                     + (f"; Claude: {c['claude']}" if c.get("claude") else "") + " |")
    return "\n".join(lines) + "\n"


# --- commands ---------------------------------------------------------------------

def cmd_ingest(args) -> int:
    cfg = Config()
    t0 = time.time()
    cat = Catalog(season_path(Path(args.cache), args.season))
    ingest([Path(p) for p in args.paths], cat, Path(args.cache), cfg, transcribe=not args.no_transcribe)
    print(f"\nIngest done in {time.time() - t0:.0f}s. Season '{args.season}' now holds:")
    return cmd_status(args)


def cmd_status(args) -> int:
    p = season_path(Path(args.cache), args.season)
    if not p.exists():
        print(f"No season '{args.season}' yet. Run `campmemories ingest <folder> --season {args.season}`.")
        return 1
    cat = Catalog(p)
    clips = cat.clips()
    by = defaultdict(lambda: defaultdict(float))
    for c in clips:
        by[c["day"]][c["camera"]] += c["duration"]
    total = sum(c["duration"] for c in clips)
    print(f"  {len(clips)} clips, {total / 3600:.2f} h, {cat.edit_count()} edit(s) made")
    for d in sorted(by):
        cams = ", ".join(f"{cam} {s / 60:.1f} min" for cam, s in sorted(by[d].items()))
        print(f"  {d}: {cams}")
    return 0


def cmd_search(args) -> int:
    import numpy as np

    from .embed import DIM, available, embed_text

    p = season_path(Path(args.cache), args.season)
    if not p.exists():
        print(f"No season '{args.season}' yet.", file=sys.stderr)
        return 1
    if not available():
        print("Search needs the vision extra: `uv sync --all-extras`", file=sys.stderr)
        return 1
    cat = Catalog(p)
    clips = {c["fp"]: c for c in cat.clips()}
    q = embed_text(args.query)
    best: dict[str, tuple[float, dict]] = {}
    for m in cat.moments(list(clips)):
        if m["cull"] is None and m["desc"] is not None and len(m["desc"]) == DIM:
            s = float(np.dot(q, m["desc"].astype(np.float32)))
            if s > best.get(m["fp"], (-1.0, {}))[0]:
                best[m["fp"]] = (s, m)
    if not best:
        print("No embeddings in this season yet; run `campmemories ingest` again.")
        return 1
    for s, m in sorted(best.values(), key=lambda x: -x[0])[: args.top]:
        c = clips[m["fp"]]
        print(f"  {s:.3f}  {c['day']} {c['camera']:<10} {c['name'][:40]:<40} {m['start']:7.2f}-{m['end']:.2f}")
    return 0


def cmd_season_reel(args) -> int:
    cfg = Config()
    cat = Catalog(season_path(Path(args.cache), args.season))
    days = args.days.split(",") if args.days else None
    return make_reel(cat, None, days, cfg, args, label=args.season, record=True)


def cmd_reel(args) -> int:
    cfg = Config()
    cat = Catalog(":memory:")
    fps = ingest([Path(args.video)], cat, Path(args.cache), cfg, transcribe=not args.no_transcribe)
    args.allow_reuse = True
    return make_reel(cat, fps, None, cfg, args, label=Path(args.video).stem, record=False)


def cmd_analyze(args) -> int:
    cfg = Config()
    cat = Catalog(":memory:")
    fps = ingest([Path(args.video)], cat, Path(args.cache), cfg, transcribe=not args.no_transcribe)
    for m in sorted(pool_scores(cat.moments(fps), cfg), key=lambda m: -m["score"])[: args.top]:
        cue = f'  [{m["cue"]}] "{m["cue_text"]}"' if m.get("cue") else ""
        print(f"  {m['start']:8.2f}-{m['end']:<8.2f} score {m['score']:.2f}  motion {m['motion_r']:.2f} "
              f"audio {m['audio_r']:.2f} sharp {m['sharp_r']:.2f}{cue}")
    return 0


def _one_worker(cache: Path):
    """Take this Mac's worker lock, or say who holds it. Two workers on one Mac share one catalog and one
    name on the server, and their variants of a video can't see each other. The lock goes with the process."""
    import fcntl
    cache.mkdir(parents=True, exist_ok=True)
    fh = open(cache / "worker.lock", "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.seek(0)
        pid = fh.read().strip()
        print(f"campmemories worker: another worker is already running on this Mac{f' (pid {pid})' if pid else ''}. "
              "Stop it first (Ctrl-C in its window, or `campmemories service uninstall`).", file=sys.stderr)
        fh.close()
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def cmd_worker(args) -> int:
    from .worker import Server, ServerError, work
    token = args.token or os.environ.get("CAMPMEMORIES_TOKEN") or os.environ.get("SHERPA_TOKEN", "")
    if not token and args.token_file:
        token = Path(args.token_file).expanduser().read_text().strip()
    if not args.server or not token:
        print("campmemories worker: needs --server (or CAMPMEMORIES_SERVER) and a token (--token, --token-file or CAMPMEMORIES_TOKEN)",
              file=sys.stderr)
        return 2
    shares = {}
    for s in args.share or []:
        name, sep, path = s.partition("=")
        # With --watch (the background service) a share may not be mounted yet: the worker waits for it.
        if not sep or not (args.watch or Path(path).expanduser().is_dir()):
            print(f"campmemories worker: --share needs NAME=FOLDER with a folder that exists, not {s!r}", file=sys.stderr)
            return 2
        shares[name] = Path(path).expanduser()
    edits_out = Path(args.edits_out).expanduser() if args.edits_out else None
    if edits_out and not args.watch and not edits_out.is_dir():
        print(f"campmemories worker: --edits-out {edits_out} isn't a folder (is the share mounted?)", file=sys.stderr)
        return 2
    lock = _one_worker(Path(args.cache))
    if lock is None:
        return 2
    cat = Catalog(season_path(Path(args.cache), args.season))
    t0 = time.time()

    def on_term(*_):  # a service manager stopping the worker: stop like Ctrl-C, so the server hears "stopped"
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # once is enough (uv run passes the signal on too)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, on_term)
    try:
        rep = work(Server(args.server, token), shares, cat, Path(args.cache), Config(), worker=args.name,
                   transcribe=not args.no_transcribe, watch=args.watch, limit=args.limit, edits_out=edits_out)
    except ServerError as e:
        print(f"campmemories worker: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ncampmemories worker: stopped. A job it was working on goes back to the queue when its claim runs out.",
              file=sys.stderr)
        return 130
    print(f"\nFinished {len(rep.done)} job(s) in {time.time() - t0:.0f}s"
          + (f"; {len(rep.failed)} failed" if rep.failed else "") + (". The queue is empty." if not args.limit else "."))
    return 1 if rep.failed and not rep.done else 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:   # a real command line, not a test: carry this Mac's folders over from the old name, once
        for moved in move_old_folders():
            print(f"campmemories: moved to the new name: {moved}", file=sys.stderr)
    p = argparse.ArgumentParser(prog="campmemories", description="CampMemories.ai prototype")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp):
        sp.add_argument("--cache", default=str(default_cache_root()), help="analysis cache and season catalogs")

    def cutting(sp):
        sp.add_argument("--length", type=float, default=60.0, help="target length in seconds")
        sp.add_argument("--out", default="out", help="output folder")
        sp.add_argument("--music", help="cut to this music file")
        sp.add_argument("--end-card", help="lay this clip or PNG (usually with an alpha channel) over the end")
        sp.add_argument("--fade-in", type=float, default=0, help="fade in from black over this many seconds")
        sp.add_argument("--fade-out", type=float, default=0, help="fade out to black over this many seconds")
        sp.add_argument("--end-card-vertical", help="its version for vertical videos (else it's scaled to fit)")
        sp.add_argument("--camp-sound", choices=["duck", "low", "mute"], default="duck",
                        help="camp sound under music: duck (low, spoken cues pop up), low, or mute")
        sp.add_argument("--edit-for", choices=SHAPES, default="horizontal",
                        help="the shape the moments and crops are chosen for (vertical = 9:16 for social)")
        sp.add_argument("--export-both", action="store_true", help="also render the cut in the other shape")
        sp.add_argument("--prompt", help='what the video should show, e.g. "start on the lake, lots of color war, end at the campfire"')
        sp.add_argument("--interpreter", choices=sorted(B.INTERPRETERS), default="simple",
                        help="how the Prompt is read: simple (phrases, start/end) or model (the language model)")
        sp.add_argument("--title", help="the video's title (the model interpreter reads it)")
        sp.add_argument("--description", help="who it's for and how it should feel (the model interpreter reads it)")
        sp.add_argument("--crop-burnins", action="store_true",
                        help="crop burned-in timecode/filename bars if detected (off by default)")
        sp.add_argument("--no-crop-burnins", action="store_true", help=argparse.SUPPRESS)

    s = sub.add_parser("ingest", help="analyze new footage once and add it to a season")
    s.add_argument("paths", nargs="+", help="folders and/or video files (never modified)")
    s.add_argument("--season", default=str(datetime.now().year))
    s.add_argument("--no-transcribe", action="store_true", help="skip speech-to-text")
    common(s)
    s.set_defaults(func=cmd_ingest)

    s = sub.add_parser("season-reel", help="cut a reel from the whole season pool")
    s.add_argument("--season", default=str(datetime.now().year))
    s.add_argument("--days", help="comma-separated days to draw from, e.g. 2026-07-01,2026-07-02")
    s.add_argument("--allow-reuse", action="store_true", help="allow moments used in recent edits")
    common(s)
    cutting(s)
    s.set_defaults(func=cmd_season_reel)

    s = sub.add_parser("status", help="show what's in a season")
    s.add_argument("--season", default=str(datetime.now().year))
    common(s)
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("search", help="find moments by description, e.g. 'rock climbing'")
    s.add_argument("query")
    s.add_argument("--season", default=str(datetime.now().year))
    s.add_argument("--top", type=int, default=10)
    common(s)
    s.set_defaults(func=cmd_search)

    r = sub.add_parser("reel", help="make a highlight reel from one clip")
    r.add_argument("video", help="source video file (never modified)")
    r.add_argument("--no-transcribe", action="store_true", help="skip speech-to-text")
    common(r)
    cutting(r)
    r.set_defaults(func=cmd_reel)

    a = sub.add_parser("analyze", help="analyze a clip and list its best moments")
    a.add_argument("video")
    a.add_argument("--no-transcribe", action="store_true")
    a.add_argument("--top", type=int, default=20)
    common(a)
    a.set_defaults(func=cmd_analyze)

    w = sub.add_parser("worker", help="index the clips added to the pool on the CampMemories.ai server")
    w.add_argument("--server", default=os.environ.get("CAMPMEMORIES_SERVER") or os.environ.get("SHERPA_SERVER"), help="e.g. http://nas.local:8750")
    w.add_argument("--token", help="the server's token (or set CAMPMEMORIES_TOKEN)")
    w.add_argument("--token-file", help="a file holding the token, e.g. the server's token.txt")
    w.add_argument("--share", action="append", metavar="NAME=FOLDER",
                   help="where a server share is mounted on this Mac, e.g. Footage=/Volumes/Footage (repeatable)")
    w.add_argument("--season", default=str(datetime.now().year))
    w.add_argument("--name", help="this Mac's name in the queue (default: its host name)")
    w.add_argument("--watch", action="store_true", help="keep waiting for new jobs instead of stopping when done")
    w.add_argument("--limit", type=int, default=0, help="stop after this many jobs")
    w.add_argument("--no-transcribe", action="store_true", help="skip speech-to-text")
    w.add_argument("--edits-out", help="make the queued edits too, into this folder (e.g. a NAS share for edits, "
                                       "mounted on this Mac); without it, the worker only indexes")
    common(w)
    w.set_defaults(func=cmd_worker)

    from .service import add_parser as service_parser
    service_parser(sub, common)

    args = p.parse_args(argv)
    for attr in ("video",):
        v = getattr(args, attr, None)
        if v is not None and not Path(v).expanduser().is_file():
            print(f"campmemories: can't find the video file: {v}\n"
                  "Tip: drag the clip from Finder into the terminal to paste its full path.", file=sys.stderr)
            return 2
    music = getattr(args, "music", None)
    if music and not Path(music).expanduser().is_file():
        print(f"campmemories: can't find the music file: {music}", file=sys.stderr)
        return 2
    for card in (getattr(args, "end_card", None), getattr(args, "end_card_vertical", None)):
        if card and not Path(card).expanduser().is_file():
            print(f"campmemories: can't find the end card: {card}", file=sys.stderr)
            return 2
    for v in getattr(args, "paths", []) or []:
        if not Path(v).expanduser().exists():
            print(f"campmemories: can't find: {v}", file=sys.stderr)
            return 2
    try:
        return args.func(args)
    except subprocess.CalledProcessError as e:
        tool = Path(str(e.cmd[0])).name
        print(f"campmemories: {tool} failed (exit {e.returncode}). Is every input a video file ffmpeg can read?",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
