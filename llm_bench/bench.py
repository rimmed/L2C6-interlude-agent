#!/usr/bin/env python3
"""
Benchmark local Ollama models for the LLM layer of the L2 agent's mind port.

    python3 bench.py --url http://127.0.0.1:11434 --repo /tmp/mindport --model qwen3:14b [--model ...] [--ssh user@host]

For every model: a cold start (the model unloaded first), plan decisions (free text, format "json" and a JSON schema),
reactions to events, chat lines, then 4 and 8 requests at once. Every answer goes raw to results/raw_<model>.jsonl;
the commands are checked with the mind port's own parser (directives.parse_command, tuning.check).
Only the standard library is used.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import importlib.util
import json
import re
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import scenarios as S

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

TRANSLIT = dict(zip("абвгґдеєжзиіїйклмнопрстуфхцчшщьюяёэыъ",
                    ["a", "b", "v", "h", "g", "d", "e", "je", "zh", "z", "y", "i", "ji", "j", "k", "l", "m", "n", "o",
                     "p", "r", "s", "t", "u", "f", "kh", "c", "ch", "sh", "shch", "", "ju", "ja", "jo", "e", "y", ""]))


def latin(text: str) -> str:
    """A copy of mind/chat.latin (chat.py imports the game client, so it is not imported here)."""
    out = []
    for ch in text:
        low = ch.lower()
        if low in TRANSLIT:
            lat = TRANSLIT[low]
            out.append(lat.capitalize() if ch != low and lat else lat)
        else:
            out.append(ch)
    return "".join(out)


def load(repo: Path, name: str):
    spec = importlib.util.spec_from_file_location(f"mind_{name}", repo / "l2_agent/l2_agent/mind" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class Ollama:
    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def call(self, path: str, payload: dict | None = None, timeout: float = 600) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def chat(self, model: str, system: str, user: str, fmt=None, num_predict=320, think=False) -> dict:
        if think:  # thinking tokens come out of the same num_predict budget
            num_predict = 6000  # the prompt (~1.8k) + this fit in num_ctx 8192
        payload = {"model": model, "stream": False, "keep_alive": "30m",
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                   "options": {"temperature": 0.7, "num_ctx": NUM_CTX, "num_predict": num_predict}}
        if think is not None:
            payload["think"] = think
        if fmt is not None:
            payload["format"] = fmt
        t0 = time.time()
        try:
            out = self.call("/api/chat", payload)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            if "think" in body and think is not None:  # a model without thinking support
                return self.chat(model, system, user, fmt, num_predict, think=None)
            return {"error": f"{exc.code} {body[:300]}", "wall_s": time.time() - t0}
        except Exception as exc:  # noqa: BLE001
            return {"error": repr(exc), "wall_s": time.time() - t0}
        out["wall_s"] = time.time() - t0
        return out


KINDS = None  # filled from directives


def schema(directives) -> dict:
    kinds = sorted(set(directives.MODES) | set(directives.BIASES) | set(directives.ACTIONS) | {"tune"})
    return {"type": "object", "required": ["commands"],
            "properties": {"commands": {"type": "array", "minItems": 1, "maxItems": 3,
                                        "items": {"type": "object", "required": ["kind", "args", "why"],
                                                  "properties": {"kind": {"type": "string", "enum": kinds},
                                                                 "args": {"type": "object"},
                                                                 "why": {"type": "string"}}}}}}


def extract_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text), "clean" if not m else "fenced"
    except json.JSONDecodeError:
        pass
    i, j = text.find("{"), text.rfind("}")
    if 0 <= i < j:
        try:
            return json.loads(text[i:j + 1]), "embedded"
        except json.JSONDecodeError:
            return None, "bad"
    return None, "bad"


RU_ONLY = re.compile(r"[ыэъё]", re.I)
UK_ONLY = re.compile(r"[іїєґ]", re.I)
CYR = re.compile(r"[а-яіїєґё]", re.I)
AI_LEAK = re.compile(r"\b(ші|штучн\w*|мовн\w* модел\w*|асистент\w*|as an ai|i am an ai|i'm an ai|language model|"
                     r"assistant|нейромереж\w*)\b", re.I)


def chat_check(text: str) -> dict:
    line = text.strip().strip('"').strip("«»").strip()
    line = re.sub(r"^(bramwell|брамвел\w*)\s*:\s*", "", line, flags=re.I)
    lat = latin(" ".join(line.split()))
    return {"len_latin": len(lat), "fits_100": 0 < len(lat) <= 100, "lines": len([x for x in text.splitlines() if x.strip()]),
            "cyrillic": bool(CYR.search(line)), "ukr_letters": bool(UK_ONLY.search(line)),
            "russian_letters": bool(RU_ONLY.search(line)), "ai_leak": bool(AI_LEAK.search(line)), "latin": lat}


def plan_check(text: str, directives, tuning, accept: set) -> dict:
    obj, how = extract_json(text)
    res = {"json": how, "valid": False, "fits": False, "errors": [], "kinds": [], "say_over_100": 0}
    if obj is None:
        res["errors"].append("no JSON")
        return res
    cmds = obj.get("commands") if isinstance(obj, dict) and "commands" in obj else obj
    if isinstance(cmds, dict):
        cmds = [cmds]
    if not isinstance(cmds, list) or not cmds:
        res["errors"].append("no commands list")
        return res
    ok = 0
    for c in cmds:
        try:
            if not isinstance(c, dict):
                raise ValueError("command is not an object")
            if c.get("kind") == "tune":
                if not str(c.get("why") or "").strip():
                    raise ValueError("tune: every command needs 'why'")
                tuning.check(c.get("args") or {})
            else:
                directives.parse_command(dict(c))
            ok += 1
            res["kinds"].append(c["kind"])
            if c["kind"] == "say" and len(latin(c["args"]["text"])) > 100:
                res["say_over_100"] += 1
        except Exception as exc:  # noqa: BLE001
            res["errors"].append(str(exc)[:160])
            if isinstance(c, dict):
                res["kinds"].append(f"!{c.get('kind')}")
    res["n"] = len(cmds)
    res["valid"] = ok == len(cmds)
    # the same commands with a missing "why" filled in: is a missing reason the only fault?
    fixed = 0
    for c in cmds:
        try:
            c = dict(c, why=c.get("why") or "-")
            if c.get("kind") == "tune":
                tuning.check(c.get("args") or {})
            else:
                directives.parse_command(dict(c))
            fixed += 1
        except Exception:  # noqa: BLE001
            pass
    res["valid_if_why"] = fixed == len(cmds)
    res["fits"] = res["valid"] and bool(set(res["kinds"]) & accept)
    return res


def timings(out: dict) -> dict:
    ns = 1e9
    t = {k: out.get(k) for k in ("prompt_eval_count", "eval_count")}
    for k in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
        t[k.replace("_duration", "_s")] = round(out.get(k, 0) / ns, 3)
    t["wall_s"] = round(out.get("wall_s", 0), 3)
    t["gen_tps"] = round(out["eval_count"] / (out["eval_duration"] / ns), 1) if out.get("eval_duration") else None
    t["prefill_tps"] = (round(out["prompt_eval_count"] / (out["prompt_eval_duration"] / ns), 1)
                        if out.get("prompt_eval_duration") and out.get("prompt_eval_count") else None)
    return t


def nvidia(ssh: str | None) -> str | None:
    if not ssh:
        return None
    try:
        return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", *ssh.split(),
                               "nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu,power.draw "
                               "--format=csv,noheader"], capture_output=True, text=True, timeout=15).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return repr(exc)


NUM_CTX = 8192
CONC_FORMAT = "json"  # format of the plans sent at once: json or schema
CONC_CHAT = False  # also send the same number of chat lines at once
SUFFIX = ""  # added to the raw file names, e.g. "__par8" for a run on a server with OLLAMA_NUM_PARALLEL=8
RUNNER_LOG = None  # a log file of a hand-started `ollama serve` instead of the systemd journal


def runner_log(ssh: str | None) -> str | None:
    """The runner's own view of the load (parallel slots, context, KV cache) from the server log."""
    if not ssh:
        return None
    try:
        return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", *ssh.split(),
                               (f"tail -n 600 {RUNNER_LOG} | " if RUNNER_LOG else
                                "journalctl -u ollama --since -3min --no-pager -o cat | ") +
                               "grep -iE 'parallel|n_seq|kv_size|n_ctx|KV buffer|offloaded|model weights|kv cache|compute graph' "
                               "| tail -12"], capture_output=True, text=True, timeout=15).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return repr(exc)


def unload_all(api: Ollama) -> None:
    for m in [p["name"] for p in api.call("/api/ps").get("models", [])]:
        api.call("/api/generate", {"model": m, "keep_alive": 0})
    for _ in range(30):
        if not api.call("/api/ps").get("models"):
            break
        time.sleep(1)


def run_model(api: Ollama, model: str, directives, tuning, ssh: str | None, reps: int, conc: list[int],
              thinks: list[bool]) -> None:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", model) + SUFFIX
    sch = schema(directives)
    raw = None
    think = False

    def record(kind, sid, rep, out, check, variant="", extra=None):
        msg = out.get("message") or {}
        rec = {"time": time.time(), "model": model, "think": think, "type": kind, "scenario": sid, "rep": rep,
               "variant": variant, **({} if "error" in out else timings(out)), "error": out.get("error"),
               "done_reason": out.get("done_reason"), "content": msg.get("content"), "thinking": msg.get("thinking"),
               "thinking_chars": len(msg.get("thinking") or ""), "content_chars": len(msg.get("content") or ""),
               "check": check, **(extra or {})}
        raw.write(json.dumps(rec, ensure_ascii=False) + "\n")
        raw.flush()
        print(f"  {kind:6} {sid:22} {variant:6} t{int(think)} r{rep} {rec.get('wall_s')}s n{rec.get('eval_count')} "
              f"think{rec['thinking_chars']}c {'OK' if check.get('valid', check.get('fits_100')) else 'BAD'} "
              f"{str(rec['content'])[:80]!r}", flush=True)
        return rec

    def ps_snapshot(label):
        ps = api.call("/api/ps")
        rec = {"model": model, "think": think, "type": "ps", "label": label, "ps": ps, "nvidia_smi": nvidia(ssh),
               "runner_log": runner_log(ssh)}
        raw.write(json.dumps(rec) + "\n")
        raw.flush()
        print(f"  ps[{label}]:", [(p["name"], p.get("size"), p.get("size_vram"), p.get("context_length"))
                                  for p in ps.get("models", [])], "smi:", rec["nvidia_smi"], flush=True)

    def plan_chk(out, accept):
        return plan_check((out.get("message") or {}).get("content") or "", directives, tuning, accept) \
            if "error" not in out else {}

    for think in thinks:
        raw = open(RESULTS / f"raw_{safe}__think-{'on' if think else 'off'}.jsonl", "a", encoding="utf-8")
        if think == thinks[0]:  # cold start: nothing loaded
            unload_all(api)
            sid, prompt, accept = S.PLAN[0]
            out = api.chat(model, S.SYSTEM, prompt, think=think)
            record("plan", sid, 0, out, plan_chk(out, accept), "cold")
            ps_snapshot("after cold start")
        for rep in range(1, reps + 1):
            for variant, fmt in (("free", None), ("json", "json"), ("schema", sch)):
                for sid, prompt, accept in S.PLAN:
                    out = api.chat(model, S.SYSTEM, prompt, fmt=fmt, think=think)
                    record("plan", sid, rep, out, plan_chk(out, accept), variant)
            for sid, prompt, accept in S.EVENT:
                out = api.chat(model, S.SYSTEM, prompt, think=think)
                record("event", sid, rep, out, plan_chk(out, accept), "free")
            for sid, prompt in S.CHAT:
                out = api.chat(model, S.CHAT_SYSTEM, prompt, num_predict=80, think=think)
                record("chat", sid, rep, out, chat_check((out.get("message") or {}).get("content") or ""))

        for n in conc:
            jobs = [S.PLAN[i % len(S.PLAN)] for i in range(n)]
            t0 = time.time()
            with cf.ThreadPoolExecutor(n) as ex:
                outs = list(ex.map(lambda j: api.chat(model, S.SYSTEM, j[1], fmt=sch if CONC_FORMAT == "schema" else "json",
                                                      think=think), jobs))
            wall = time.time() - t0
            smi = nvidia(ssh)
            toks = sum(o.get("eval_count", 0) for o in outs if "error" not in o)
            summary = {"model": model, "think": think, "type": "concurrency", "n": n, "wall_s": round(wall, 2),
                       "gen_tokens": toks, "agg_gen_tps": round(toks / wall, 1),
                       "latencies": [round(o.get("wall_s", 0), 2) for o in outs],
                       "errors": sum("error" in o for o in outs), "nvidia_smi": smi}
            for (sid, _, accept), o in zip(jobs, outs):
                record("conc", sid, n, o, plan_chk(o, accept), CONC_FORMAT)
            raw.write(json.dumps(summary) + "\n")
            print("  concurrency", summary, flush=True)
            ps_snapshot(f"after parallel {n}")
            if CONC_CHAT:
                cj = [S.CHAT[i % len(S.CHAT)] for i in range(n)]
                t0 = time.time()
                with cf.ThreadPoolExecutor(n) as ex:
                    couts = list(ex.map(lambda j: api.chat(model, S.CHAT_SYSTEM, j[1], num_predict=80, think=think), cj))
                wall = time.time() - t0
                toks = sum(o.get("eval_count", 0) for o in couts if "error" not in o)
                csum = {"model": model, "think": think, "type": "concurrency_chat", "n": n, "wall_s": round(wall, 2),
                        "gen_tokens": toks, "agg_gen_tps": round(toks / wall, 1),
                        "latencies": [round(o.get("wall_s", 0), 2) for o in couts],
                        "errors": sum("error" in o for o in couts), "nvidia_smi": nvidia(ssh)}
                for (sid, _), o in zip(cj, couts):
                    record("cchat", sid, n, o, chat_check((o.get("message") or {}).get("content") or ""))
                raw.write(json.dumps(csum) + "\n")
                print("  concurrency chat", csum, flush=True)
        raw.close()
    unload_all(api)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:11434")
    p.add_argument("--repo", type=Path, required=True, help="a checkout of claude/mind-port")
    p.add_argument("--model", action="append", required=True)
    p.add_argument("--ssh", default=None, help="ssh target for nvidia-smi, e.g. '-i key user@host'")
    p.add_argument("--reps", type=int, default=2)
    p.add_argument("--conc", default="4,8")
    p.add_argument("--think", default="off,on", help="thinking modes to run: off,on")
    p.add_argument("--num-ctx", type=int, default=8192)
    p.add_argument("--conc-format", default="json", choices=["json", "schema"])
    p.add_argument("--conc-chat", action="store_true", help="after each batch of plans send as many chat lines at once")
    p.add_argument("--suffix", default="", help="added to the raw file names, e.g. __par8")
    p.add_argument("--runner-log", default=None, help="server log file on the VM (when not the systemd service)")
    a = p.parse_args()
    global RUNNER_LOG, SUFFIX, NUM_CTX, CONC_FORMAT, CONC_CHAT
    RUNNER_LOG, SUFFIX = a.runner_log, a.suffix
    NUM_CTX, CONC_FORMAT, CONC_CHAT = a.num_ctx, a.conc_format, a.conc_chat
    RESULTS.mkdir(exist_ok=True)
    directives, tuning = load(a.repo, "directives"), load(a.repo, "tuning")
    api = Ollama(a.url)
    print("ollama", api.call("/api/version"))
    for m in a.model:
        print("==", m, flush=True)
        tags = {"version": api.call("/api/version"), **api.call("/api/tags")}
        (RESULTS / "tags.json").write_text(json.dumps(tags, indent=1))
        run_model(api, m, directives, tuning, a.ssh, a.reps, [int(x) for x in a.conc.split(",") if x],
                  [x.strip() == "on" for x in a.think.split(",") if x.strip()])
    return 0


if __name__ == "__main__":
    sys.exit(main())
