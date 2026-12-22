#!/usr/bin/env python3
"""results/raw_*.jsonl -> results/examples.md: for every model / thinking mode and task type the best and the worst answer.

Best: a valid answer that fits the scenario (for chat: one line of at most 100 characters, Cyrillic, no AI talk), the
quickest of them. Worst: an error, an empty or cut answer, or the first invalid one. The checks are those of summarize.py.
"""
import json
import sys
from pathlib import Path

import contextlib
import io

with contextlib.redirect_stdout(io.StringIO()):  # summarize prints its tables on import
    import summarize as Z  # noqa: E402  (loads the parser and recheck())

R = Path(__file__).resolve().parent / "results"


def good(r):
    c = r.get("check") or {}
    if r["type"] == "chat":
        return c.get("fits_100") and c.get("lines") == 1 and c.get("cyrillic") and not c.get("ai_leak") \
            and not c.get("russian_letters")
    return c.get("fits")


def badness(r):
    c = r.get("check") or {}
    if r.get("error"):
        return 4
    if not (r.get("content") or "").strip():
        return 3
    if r["type"] == "chat":
        return 2 * (not c.get("fits_100")) + c.get("russian_letters", 0) + c.get("ai_leak", 0) + (not c.get("cyrillic"))
    return 2 * (not c.get("valid")) + (not c.get("fits"))


def show(r):
    c = r.get("check") or {}
    note = "; ".join(c.get("errors", [])[:2]) if r["type"] != "chat" else \
        f"{c.get('len_latin')} chars latin, cyrillic={c.get('cyrillic')}, ru={c.get('russian_letters')}"
    text = (r.get("content") or r.get("error") or "").strip().replace("\n", " ")
    text = " ".join(text.split())[:500]
    return (f"`{r['scenario']}` {r.get('variant') or ''} · {r.get('wall_s')} s · {r.get('eval_count')} tok"
            f"{' · thinking ' + str(r.get('thinking_chars')) + ' chars' if r.get('thinking_chars') else ''}"
            f"{' · ' + note if note else ''}\n\n    {text or '(empty)'}\n")


out = ["# Examples: the best and the worst answer per model and task\n",
       "Picked automatically (see examples.py); the judgement of style in summary.md is mine and subjective.\n"]
for f in sorted(R.glob("raw_*.jsonl")):
    if "__par" in f.stem:
        continue
    recs = [Z.recheck(json.loads(l)) for l in f.open(encoding="utf-8") if l.strip()]
    recs = [r for r in recs if r.get("type") in ("plan", "event", "chat") and r.get("variant") != "cold"]
    if not recs:
        continue
    out.append(f"\n## {recs[0]['model']}{' (think)' if recs[0].get('think') else ''}\n")
    for typ in ("plan", "event", "chat"):
        rs = [r for r in recs if r["type"] == typ]
        if not rs:
            continue
        ok = sorted([r for r in rs if good(r)], key=lambda r: r.get("wall_s") or 1e9)
        worst = max(rs, key=badness)
        out.append(f"\n### {typ}\n\n**best:** " + (show(ok[0]) if ok else "none fits\n"))
        if badness(worst):
            out.append("\n**worst:** " + show(worst))
(R / "examples.md").write_text("\n".join(out), encoding="utf-8")
print(R / "examples.md", sum(len(x) for x in out), "chars", file=sys.stderr)
