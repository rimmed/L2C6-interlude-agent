import json, statistics, sys, csv, datetime
S = "/tmp/claude-1000/-home-agent-workspace/c0ca076e-c861-59e9-accf-f8fd8108828a/scratchpad"
res = json.load(open(f"{S}/synth.json"))
gpu = []
for line in open(f"{S}/synth_gpu.csv"):
    p = [x.strip() for x in line.split(",")]
    try:
        t = datetime.datetime.strptime(p[0], "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=datetime.timezone.utc).timestamp()
        gpu.append((t, float(p[1])))
    except (ValueError, IndexError):
        pass
DEAD = {"chat": 6, "event": 15, "plan": 20, "bg": 1e9}


def q(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 2) if xs else 0


for level in dict.fromkeys(r["level"] for r in res):
    rr = [r for r in res if r["level"] == level and r["role"] != "metrics"]
    mm = [r for r in res if r["level"] == level and r["role"] == "metrics"]
    t0, t1 = min(r["t"] for r in rr), max(r["t"] for r in rr)
    g = [u for t, u in gpu if t0 <= t <= t1]
    print(f"== {level}: {len(rr)} requests in {(t1 - t0) / 60:.1f} min ({len(rr) / ((t1 - t0) / 60):.0f}/min)")
    for role in ("chat", "event", "plan", "bg"):
        x = [r for r in rr if r["role"] == role]
        if x:
            s = [r["s"] for r in x]
            late = sum(1 for r in x if r["s"] > DEAD[role] or not r["ok"])
            print(f"  {role}: {len(x)} p50 {q(s, .5)} p90 {q(s, .9)} max {q(s, 1)} s, late/failed {100 * late / len(x):.1f}%"
                  + (f", tokens/s {sum(r['gen'] for r in x) / (t1 - t0):.0f}" if role == "bg" else ""))
    run = [m.get("num_requests_running", 0) for m in mm]
    wait = [m.get("num_requests_waiting", 0) for m in mm]
    kv = [m.get("kv_cache_usage_perc", 0) for m in mm]
    print(f"  running p50 {q(run, .5)} p90 {q(run, .9)} max {max(run, default=0)} | waiting max {max(wait, default=0)},"
          f" >0 in {100 * sum(1 for w in wait if w > 0) / max(len(wait), 1):.0f}% | kv max {100 * max(kv, default=0):.0f}%"
          f" | idle (0 running) {100 * sum(1 for r in run if r == 0) / max(len(run), 1):.0f}% of seconds")
    if g:
        print(f"  GPU util mean {statistics.mean(g):.0f}%, 0% in {100 * sum(1 for u in g if u == 0) / len(g):.0f}% of seconds")
