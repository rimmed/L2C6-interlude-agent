#!/usr/bin/env python3
"""results/raw_*.jsonl -> a markdown table (printed; summary.md is written by hand around it)."""
import json
import statistics
import sys
from pathlib import Path

R = Path(__file__).resolve().parent / "results"


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo = int(k)
    return round(xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (k - lo), 2)


def med(xs):
    return round(statistics.median(xs), 2) if xs else None


def share(xs):
    return f"{100 * sum(xs) / len(xs):.0f}%" if xs else "-"


# the checks are computed again from the raw answers with the current parser (pass the mind-port checkout)
import bench  # noqa: E402
import scenarios as S  # noqa: E402
REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
DIR, TUN = bench.load(REPO, "directives"), bench.load(REPO, "tuning")
ACCEPT = {sid: acc for sid, _, acc in S.PLAN + S.EVENT}


def recheck(r):
    if r.get("type") in ("plan", "event", "conc") and not r.get("error"):
        r["check"] = bench.plan_check(r.get("content") or "", DIR, TUN, ACCEPT[r["scenario"]])
    elif r.get("type") == "chat" and not r.get("error"):
        r["check"] = bench.chat_check(r.get("content") or "")
    return r


tags = {}
if (R / "tags.json").exists():
    for m in json.loads((R / "tags.json").read_text()).get("models", []):
        tags[m["name"]] = m
rows, crow, chatrows = [], [], []
for f in sorted(R.glob("raw_*.jsonl")):
    recs = [recheck(json.loads(l)) for l in f.open(encoding="utf-8") if l.strip()]
    model = next((r["model"] for r in recs if "model" in r), f.stem)
    par = f.stem.split("__par")[1].split("__")[0] if "__par" in f.stem else ""
    label = model + (f" [par {par}]" if par else "") + (" think" if f.stem.endswith("think-on") else "")
    t = tags.get(model, {})
    det = t.get("details", {})
    ps = next((r for r in recs if r.get("type") == "ps"), {})
    if not ps:  # the think-on file has no cold start; take the VRAM from the think-off one
        other = f.with_name(f.name.replace("think-on", "think-off"))
        if other.exists():
            ps = next((json.loads(l) for l in other.open(encoding="utf-8") if '"type": "ps"' in l), {})
    psm = next((m for m in ps.get("ps", {}).get("models", []) if m["name"] == model), {})
    cold = next((r for r in recs if r.get("variant") == "cold"), {})
    warm = [r for r in recs if r.get("type") in ("plan", "event", "chat") and r.get("variant") != "cold" and not r.get("error")]

    def lat(typ, var=None):
        xs = [r["wall_s"] for r in warm if r["type"] == typ and (var is None or r["variant"] == var)]
        return f"{med(xs)} / {pct(xs, .9)}"

    def valid(typ, var=None, key="valid"):
        return share([bool(r["check"].get(key)) for r in warm if r["type"] == typ and (var is None or r["variant"] == var)])

    gen = med([r["gen_tps"] for r in warm if r.get("gen_tps")])
    pre = med([r["prefill_tps"] for r in warm if r.get("prefill_tps")])
    conc = {r["n"]: r for r in recs if r.get("type") == "concurrency"}
    cut = share([r.get("done_reason") == "length" for r in warm])
    toks = med([r["eval_count"] for r in warm if r["type"] in ("plan", "event") and r.get("eval_count")])
    if not par:
        rows.append(f"| {label} | {det.get('parameter_size', '?')} {det.get('quantization_level', '?')} | "
                    f"{t.get('size', 0) / 1e9:.1f} | {psm.get('size_vram', 0) / 1e9:.1f} / {(ps.get('nvidia_smi') or '-').split(',')[0]} | "
                    f"{cold.get('wall_s')} (load {cold.get('load_s')}) | {lat('plan', 'free')} | {lat('plan', 'schema')} | "
                    f"{lat('event')} | {lat('chat')} | {gen} / {pre} | "
                    f"{valid('plan', 'free')} / {valid('plan', 'json')} / {valid('plan', 'schema')} | "
                    f"{valid('plan', None, 'fits')} | {valid('event')} / {valid('event', None, 'fits')} | "
                    f"{valid('plan', 'free', 'valid_if_why')} / {valid('event', None, 'valid_if_why')} | {toks} | {cut} |")
    for n, c in sorted(conc.items()):
        crow.append(f"| {label} | {n} | {c['wall_s']} | {c['agg_gen_tps']} | {med(c['latencies'])} / {max(c['latencies'])} | {c['errors']} | {c.get('nvidia_smi') or '-'} |")
    ch = [r for r in warm if r["type"] == "chat"]
    if not par:
        chatrows.append(f"| {label} | {share([r['check']['fits_100'] for r in ch])} | {share([r['check']['lines'] == 1 for r in ch])} | "
                        f"{share([r['check']['cyrillic'] for r in ch])} | {share([r['check']['russian_letters'] for r in ch])} | "
                        f"{share([r['check']['ai_leak'] for r in ch])} | {med([r['check']['len_latin'] for r in ch])} |")

print("| model | params quant | disk GB | VRAM: /api/ps GB / nvidia-smi | cold s | plan free med/p90 s | plan schema med/p90 s | event med/p90 s | chat med/p90 s | gen / prefill tok/s | valid plan free/json/schema | plan fits | event valid/fits | valid if 'why' filled plan free/event | plan+event out tokens med | cut by num_predict |")
print("|" + "---|" * 16)
print("\n".join(rows))
print("\n| model | parallel | wall s | sum gen tok/s | latency med / max s | errors | nvidia-smi after |")
print("|---|---|---|---|---|---|---|")
print("\n".join(crow))
print("\n| model | chat ≤100 | one line | Cyrillic | ru letters (ыэъё) | AI leak | median length |")
print("|---|---|---|---|---|---|---|")
print("\n".join(chatrows))
