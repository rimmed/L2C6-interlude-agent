"""Synthetic load on vLLM: the real prompts of the 10-party test replayed at the rates of 30 / 100 / 300 agents."""
import glob, json, random, statistics, sys, threading, time, urllib.request
from l2_agent.llm.client import OpenAIClient
from l2_agent.llm.config import LLMConfig

URL = "http://192.168.1.131:8000"
T0, T1 = int(sys.argv[1]), int(sys.argv[2])
OUT = sys.argv[3]
rows = [json.loads(l) for p in glob.glob("/home/agent/workspace/llmtest/l2_agent/dataset/llm/2026-12-25/*.jsonl")
        for l in open(p)]
rows = [r for r in rows if T0 <= r["time"] <= T1 and r.get("messages")]
by_role = {k: [r for r in rows if r["role"] == k] for k in ("chat", "event", "plan")}
mix = {k: len(v) / len(rows) for k, v in by_role.items()}
BASE = len(rows) / ((T1 - T0) / 60.0) / 30.0  # requests a minute per agent
cfg = LLMConfig.load()
from l2_agent.llm.tools import Tools
SCHEMAS = Tools().schemas()  # the log keeps the tools' names only
client = OpenAIClient(URL)
lock = threading.Lock()
results = []


def one(r, level, bg=False):
    t = time.time()
    reply = client.chat("qwen", r["messages"], fmt=r.get("format"), think=False, tools=SCHEMAS if r.get("tools") else None,
                        timeout=120, options={"temperature": 0.7, "num_predict": 512 if bg else cfg.max_tokens(r["role"])})
    with lock:
        results.append({"level": level, "role": "bg" if bg else r["role"], "s": time.time() - t,
                        "ok": reply.ok, "gen": reply.gen_tokens, "t": t})


def sample_metrics(stop, level):
    while not stop.is_set():
        try:
            text = urllib.request.urlopen(URL + "/metrics", timeout=3).read().decode()
            v = {}
            for line in text.splitlines():
                for k in ("num_requests_running", "num_requests_waiting", "kv_cache_usage_perc"):
                    if line.startswith(f"vllm:{k}{{"):
                        v[k] = float(line.split()[-1])
            with lock:
                results.append({"level": level, "role": "metrics", "t": time.time(), **v})
        except Exception:
            pass
        stop.wait(1.0)


def level(name, agents, minutes, background=0):
    rate = agents * BASE / 60.0  # requests a second
    rng = random.Random(agents)
    stop = threading.Event()
    threads = [threading.Thread(target=sample_metrics, args=(stop, name), daemon=True)]
    for _ in range(background):
        def bg():
            while not stop.is_set():
                one(rng.choice(by_role["plan"]), name, bg=True)
        threads.append(threading.Thread(target=bg, daemon=True))
    for t in threads:
        t.start()
    end = time.time() + minutes * 60
    print(f"{name}: {agents} agents, {rate * 60:.1f}/min, bg {background}", flush=True)
    while time.time() < end:
        # a burst now and then (a death in a party: events of three at once), otherwise one
        n = rng.choice((3, 4, 5, 6)) if rng.random() < 0.08 else 1
        for _ in range(n):
            role = rng.choices(list(mix), weights=list(mix.values()))[0]
            threading.Thread(target=one, args=(rng.choice(by_role[role]), name), daemon=True).start()
        time.sleep(rng.expovariate(rate / (1 + 0.08 * 3.5)))
    time.sleep(20)  # the last answers
    stop.set()


print(f"{len(rows)} prompts, mix {({k: round(v, 2) for k, v in mix.items()})}, {BASE:.3f}/min per agent", flush=True)
for name, agents, minutes, bg in (("a100", 100, 6, 0), ("a300", 300, 6, 0), ("a100bg8", 100, 6, 8)):
    level(name, agents, minutes, bg)
    json.dump(results, open(OUT, "w"))
json.dump(results, open(OUT, "w"))
print("done", flush=True)
