#!/usr/bin/env python3
"""
results/engines/raw_<label>.jsonl (+ gpu/dmon_<label>.txt) -> results/engines/<label>.md and the summary table.

Checked with the agent's own code (run with the agent's venv and its folder on the path):
plans and events by ``mind.backend.parse_answer`` (valid commands), every ``say`` and chat line by the
``society.chat_filter.ChatFilter`` (language refusals) and for Cyrillic.

    engines_report.py --agent ~/workspace/llmtest/l2_agent ollama_q4km vllm_awq vllm_fp8
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "results" / "engines"
CYR = re.compile(r"[а-яіїєґ]", re.I)
LAT = re.compile(r"[a-z]", re.I)


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 2) if xs else None


def dmon(label: str, start: float, end: float) -> tuple[float | None, int | None]:
    """The GPU's mean SM use (%) and the most memory (MiB) between ``start`` and ``end`` (local time of the VM)."""
    import datetime  # noqa: PLC0415

    path = OUT / "gpu" / f"dmon_{label}.txt"
    if not path.exists():
        return None, None
    day = datetime.datetime.fromtimestamp(start).date()
    sm, mem = [], []
    for line in path.read_text().splitlines():
        parts = line.split()
        if not parts or line.startswith("#") or len(parts) < 9:
            continue
        try:
            t = datetime.datetime.combine(day, datetime.time.fromisoformat(parts[0])).timestamp()
        except ValueError:
            continue
        if start <= t <= end:
            sm.append(float(parts[2]))
            mem.append(int(parts[8]) if parts[8].isdigit() else 0)
    return (round(statistics.mean(sm)) if sm else None), (max(mem) if mem else None)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("labels", nargs="+")
    p.add_argument("--agent", type=Path, default=Path.home() / "workspace/llmtest/l2_agent")
    a = p.parse_args()
    sys.path.insert(0, str(a.agent))
    from l2_agent.mind.backend import parse_answer  # noqa: PLC0415
    from l2_agent.society.chat_filter import ChatFilter  # noqa: PLC0415

    flt = ChatFilter(name="x")
    rows = ["| engine | kind | at once | requests/s | sum gen tok/s | one request p50 / p90 s | TTFT p50 / p90 s | "
            "valid commands | lines refused by the filter (language) | Cyrillic | GPU SM % | GPU MiB | errors |",
            "|" + "---|" * 13]
    examples = []
    for label in a.labels:
        recs = [json.loads(x) for x in (OUT / f"raw_{label}.jsonl").read_text(encoding="utf-8").splitlines()]
        batches = [r for r in recs if r["type"] == "batch"]
        reqs = [r for r in recs if r["type"] == "req"]
        for kind in ("schema", "chat"):
            for level in sorted({b["level"] for b in batches}):
                bs = [b for b in batches if b["kind"] == kind and b["level"] == level]
                rs = [r for r in reqs if r["kind"] == kind and r["level"] == level]
                if not bs:
                    continue
                n = sum(b["n"] for b in bs)
                wall = sum(b["wall_s"] for b in bs)
                gen = sum(b["gen_tokens"] for b in bs)
                lines, valid, answers = [], 0, 0
                for r in rs:
                    if r["error"]:
                        continue
                    answers += 1
                    if kind == "schema":
                        parsed = parse_answer(r["text"])
                        valid += not parsed.errors
                        lines += [str((c.get("args") or {}).get("text") or "") for c in parsed.commands
                                  if c.get("kind") == "say"]
                    else:
                        lines.append(r["text"].strip())
                lines = [x for x in lines if x and x != "-"]
                checks = [flt.check(x) for x in lines]
                lang = sum(1 for c in checks if not c.ok and ("Latin" in c.problem or "Russian" in c.problem))
                refused = sum(1 for c in checks if not c.ok)
                cyr = sum(1 for x in lines if CYR.search(x) and len(LAT.findall(x)) <= 3)
                sm, mem = dmon(label, min(b["start"] for b in bs), max(b["start"] + b["wall_s"] for b in bs))
                rows.append(
                    f"| {label} | {'plans+events (schema)' if kind == 'schema' else 'chat'} | {level} | {n / wall:.2f} | "
                    f"{gen / wall:.0f} | {pct([r['wall_s'] for r in rs], .5)} / {pct([r['wall_s'] for r in rs], .9)} | "
                    f"{pct([r['ttft_s'] for r in rs], .5)} / {pct([r['ttft_s'] for r in rs], .9)} | "
                    f"{f'{100 * valid / max(answers, 1):.0f}%' if kind == 'schema' else '-'} | "
                    f"{100 * refused / max(len(lines), 1):.0f}% ({100 * lang / max(len(lines), 1):.0f}%) | "
                    f"{100 * cyr / max(len(lines), 1):.0f}% | {sm if sm is not None else '-'} | "
                    f"{mem if mem is not None else '-'} | {sum(1 for r in rs if r['error'])} |")
                if level == 8:
                    examples += [f"- {label}, {kind}: {x[:100]}" for x in lines[:3]]
    text = "\n".join(rows) + "\n\nExamples (8 at once):\n" + "\n".join(examples) + "\n"
    (OUT / "summary_table.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
