#!/usr/bin/env python3
"""results/raw_qwen3.5_9b__p*__think-off.jsonl -> results/scale.md: many plans (JSON schema) and chat lines at once.

The first batch after a load is a warm-up and is left out; the rest are pooled per config and load.
"""
import contextlib
import io
import json
import statistics
from pathlib import Path

with contextlib.redirect_stdout(io.StringIO()):
    import summarize as Z

R = Path(__file__).resolve().parent / "results"
CONF = {"p16c8k": ("16", "8192", "-"), "p32c8k": ("32", "8192", "-"), "p16c4k": ("16", "4096", "-"),
        "p16c8kfa": ("16", "8192", "flash attention + KV q8_0")}
rows = []
for label, (par, ctx, extra) in CONF.items():
    f = R / f"raw_qwen3.5_9b__{label}__think-off.jsonl"
    if not f.exists():
        continue
    recs = [json.loads(l) for l in f.open(encoding="utf-8") if l.strip()]
    ps = next(r for r in recs if r.get("type") == "ps")
    psm = ps["ps"]["models"][0]
    # batches in order; drop the first plan batch and its chat batch (warm-up)
    batches, cur = [], []
    for r in recs:
        if r.get("type") in ("conc", "cchat"):
            cur.append(Z.recheck(r))
        elif r.get("type") in ("concurrency", "concurrency_chat"):
            batches.append((r, cur))
            cur = []
    for kind in ("concurrency", "concurrency_chat"):
        bs = [b for b in batches if b[0]["type"] == kind][1:]
        for n in sorted({b[0]["n"] for b in bs}):
            sel = [b for b in bs if b[0]["n"] == n]
            lats = [x for b in sel for x in b[0]["latencies"]]
            walls = [b[0]["wall_s"] for b in sel]
            tps = [b[0]["agg_gen_tps"] for b in sel]
            reqs = [r for b in sel for r in b[1]]
            if kind == "concurrency":
                ok = f"{100 * sum(bool(r['check'].get('valid')) for r in reqs) / len(reqs):.0f}% valid"
            else:
                ok = (f"{100 * sum(bool(r['check'].get('fits_100')) for r in reqs) / len(reqs):.0f}% ≤100, "
                      f"{100 * sum(bool(r['check'].get('cyrillic')) for r in reqs) / len(reqs):.0f}% Cyrillic")
            rows.append(f"| {par} | {ctx} | {extra} | {ps['nvidia_smi'].split(',')[0]} | "
                        f"{psm['size_vram'] / 1e9:.1f} / {psm['size'] / 1e9:.1f} | {'plans (schema)' if kind == 'concurrency' else 'chat'} | "
                        f"{n} × {len(sel)} | {statistics.median(walls):.1f} | {Z.med(lats)} / {Z.pct(lats, .9)} | "
                        f"{n / statistics.median(walls):.2f} | {statistics.median(tps):.0f} | {ok} |")
out = ["| slots | num_ctx | extra | nvidia-smi | /api/ps VRAM / total GB | load | at once × batches | batch wall s (med) | "
       "one request med / p90 s | requests/s | sum gen tok/s | quality |", "|" + "---|" * 12] + rows
(R / "scale.md").write_text("\n".join(out) + "\n", encoding="utf-8")
print("\n".join(out))
