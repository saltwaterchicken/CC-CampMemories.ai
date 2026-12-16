"""Bench for the Prompt interpreter: runs a test set of Prompts through a local model and checks the briefs.

    cd prototype
    uv run --extra describe --with mlx-lm python bench/interpret_bench.py <tests.json> <model> [--runs 3] [--only 1,4]

<tests.json> holds "keywords" (name -> clip count) and "prompts" (id, title, length, description, prompt, checks);
the real test set stays out of git because it names a camp's keywords. <model> is a Hugging Face name (already
downloaded) or a folder. Writes runs/<model>/ beside the test file: each brief and raw answer, and summary.md.

Run 1 is greedy (temperature 0), as the editor would run it; later runs use temperature 0.7 to see how steady
the reading is. Checks are a first pass only: the user judges the briefs blind afterwards.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from campmemories import interpret  # noqa: E402
from campmemories.brief import tag_key  # noqa: E402

EDIT_FOR = "Horizontal (the footage's shape), with a vertical copy too"


def model_path(name: str) -> str:
    if Path(name).exists():
        return name
    from huggingface_hub import snapshot_download
    try:
        return snapshot_download(name, local_files_only=True)
    except Exception:  # noqa: BLE001 - downloaded at a pinned revision, so there's no "main" ref: use that copy
        from huggingface_hub.constants import HF_HUB_CACHE
        snaps = sorted((Path(HF_HUB_CACHE) / f"models--{name.replace('/', '--')}" / "snapshots").glob("*"))
        if len(snaps) != 1:
            raise
        return str(snaps[0])


class Model:
    """mlx-lm for text models; mlx-vlm for vision-language ones (used here with text only)."""

    def __init__(self, name: str):
        self.path = model_path(name)
        try:
            from mlx_lm import load
            self.model, self.tok = load(self.path)
            self.kind = "mlx-lm"
        except Exception as e:  # noqa: BLE001 - architecture mlx-lm doesn't know
            print(f"mlx-lm can't load it ({type(e).__name__}); using mlx-vlm", flush=True)
            from mlx_vlm import load
            self.model, self.proc = load(self.path)
            self.tok = getattr(self.proc, "tokenizer", self.proc)
            self.kind = "mlx-vlm"

    def chat(self, system: str, user: str) -> str:
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True,
                                                enable_thinking=False)
        except TypeError:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)

    def generate(self, prompt: str, temp: float, seed: int, max_tokens: int = 1500) -> str:
        import mlx.core as mx
        mx.random.seed(seed)
        if self.kind == "mlx-lm":
            from mlx_lm import generate
            from mlx_lm.sample_utils import make_sampler
            return generate(self.model, self.tok, prompt, max_tokens=max_tokens, sampler=make_sampler(temp=temp),
                            verbose=False)
        from mlx_vlm import generate
        out = generate(self.model, self.proc, prompt, max_tokens=max_tokens, temperature=temp, verbose=False)
        return getattr(out, "text", out)


def check(brief: dict, c: dict) -> str | None:
    """None when the check passes, else what failed."""
    if "keyword" in c:
        return None if tag_key(c["keyword"]) in interpret.keywords_used(brief) else f"keyword {c['keyword']} not used"
    if "no_keyword" in c:
        bad = sorted({tag_key(k) for k in c["no_keyword"]} & interpret.keywords_used(brief))
        return f"keywords not asked for: {bad}" if bad else None
    if "max_weight" in c:
        keys = {tag_key(k) for k in c["max_weight"]}
        heavy = [w.get("keyword") for w in brief.get("look_for") or [] if isinstance(w, dict) and w.get("keyword")
                 and tag_key(str(w["keyword"])) in keys and float(w.get("weight") or 0) > c["value"]]
        return f"broad keywords weighted over {c['value']}: {heavy}" if heavy else None
    f = c["field"]
    v = brief.get(f)
    if c.get("empty"):
        return None if not v else f"{f} should be empty: {v}"
    if "min_parts" in c:
        return None if isinstance(v, list) and len(v) >= c["min_parts"] else f"{f} has under {c['min_parts']} parts"
    text = interpret.text_of(brief, f)
    if "has_any" in c:
        return None if any(w in text for w in c["has_any"]) else f"{f} lacks any of {c['has_any']}"
    if "none_of" in c:
        bad = [w for w in c["none_of"] if w in text]
        return f"{f} mentions {bad}" if bad else None
    return f"unknown check {c}"


def jaccard(a: set, b: set) -> float:
    return 1.0 if not a and not b else len(a & b) / len(a | b)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("tests", type=Path)
    ap.add_argument("model")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="runs", help="folder beside the test file for this round's results")
    ap.add_argument("--rescore", action="store_true", help="check the saved answers again; no model is loaded")
    a = ap.parse_args()

    data = json.loads(a.tests.read_text())
    keywords = data["keywords"]["counts"]
    prompts = [p for p in data["prompts"] if not a.only or str(p["id"]) in a.only.split(",")]
    out = a.tests.parent / a.out / a.model.replace("/", "--")
    out.mkdir(parents=True, exist_ok=True)

    import mlx.core as mx
    t0 = time.time()
    m = None if a.rescore else Model(a.model)
    load_s = time.time() - t0

    rows, lines = [], []
    for p in prompts:
        user = interpret.request(p["title"], p["length"], EDIT_FOR, p["description"], p["prompt"], keywords)
        chat = None if a.rescore else m.chat(interpret.INSTRUCTIONS, user)
        briefs = []
        for r in range(a.runs):
            saved = out / f"{p['id']:02d}-run{r + 1}.json"
            if a.rescore:
                old = json.loads(saved.read_text())
                raw, secs = old["raw"], old["seconds"]
            else:
                t = time.time()
                raw = m.generate(chat, temp=0.0 if r == 0 else 0.7, seed=r)
                secs = time.time() - t
            brief = interpret.parse(raw)
            probs = interpret.problems(brief, keywords)
            fails = [x for c in p.get("checks", []) if brief and (x := check(brief, c))]
            saved.write_text(json.dumps(
                {"id": p["id"], "title": p["title"], "run": r + 1, "seconds": round(secs, 1), "brief": brief,
                 "problems": probs, "check_fails": fails, "raw": raw}, indent=2, ensure_ascii=False))
            briefs.append(brief)
            rows.append({"id": p["id"], "run": r + 1, "secs": secs, "valid": brief is not None,
                         "problems": len(probs), "checks": len(p.get("checks", [])),
                         "fails": len(fails) if brief else len(p.get("checks", []))})
            print(f"#{p['id']:>2} run {r + 1}: {secs:5.1f}s  problems {len(probs)}  check fails "
                  f"{rows[-1]['fails']}/{rows[-1]['checks']}  {'; '.join(probs + fails)[:160]}", flush=True)
        ok = [b for b in briefs if b]
        moods = {b.get("mood") for b in ok}
        kw = [interpret.keywords_used(b) for b in ok]
        sim = min((jaccard(x, y) for i, x in enumerate(kw) for y in kw[i + 1:]), default=1.0)
        lines.append(f"| {p['id']} | {p['title']} | {len(ok)}/{a.runs} | "
                     f"{sum(r['problems'] for r in rows if r['id'] == p['id'])} | "
                     f"{sum(r['fails'] for r in rows if r['id'] == p['id'])}/{len(p.get('checks', [])) * a.runs} | "
                     f"{', '.join(sorted(str(x) for x in moods))} | {sim:.2f} |")

    n = len(rows)
    first = [r for r in rows if r["run"] == 1]
    summary = [
        f"# {a.model}", "",
        *([] if a.rescore else [f"Loaded by {m.kind} in {load_s:.0f} s. Peak memory {mx.get_peak_memory() / 1e9:.1f} GB "
                                f"(this Mac; speed on the mini and NAS is measured there).", ""]),
        f"- Valid JSON: {sum(r['valid'] for r in rows)}/{n}",
        f"- Briefs with no format problems: {sum(r['valid'] and r['problems'] == 0 for r in rows)}/{n}",
        f"- Checks passed: {sum(r['checks'] - r['fails'] for r in rows)}/{sum(r['checks'] for r in rows)} "
        f"(greedy run only: {sum(r['checks'] - r['fails'] for r in first)}/{sum(r['checks'] for r in first)})",
        f"- Seconds per Prompt: median {sorted(r['secs'] for r in rows)[n // 2]:.1f}, "
        f"max {max(r['secs'] for r in rows):.1f}", "",
        "| # | Title | Valid | Problems | Check fails | Moods | Keyword agreement (lowest pair) |",
        "|---|---|---|---|---|---|---|", *lines]
    (out / "summary.md").write_text("\n".join(summary) + "\n")
    print("\n".join(summary))


if __name__ == "__main__":
    main()
