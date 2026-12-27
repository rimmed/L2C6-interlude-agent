#!/usr/bin/env python3
"""
Ollama against vLLM on the agents' own prompts (the load test of 2026-12-20): plans and events with the commands'
JSON schema, chat lines as plain text, at 1, 8, 16, 32 and 64 requests at once.

    engines.py prompts  --dataset ~/workspace/llmtest/l2_agent/dataset/llm      # -> data/prompts.jsonl
    engines.py run --engine ollama --url http://192.168.1.131:11434 --label ollama_q4km
    engines.py run --engine vllm   --url http://192.168.1.131:8000  --label vllm_awq --model models/awq
    engines.py run --engine llamacpp --url http://192.168.1.131:8080 --label loyal_6gb --model loyal --levels 1,4,8,16

Every request is streamed: the time to the first token, the whole time, the tokens. A record per request and one
per batch go to ``results/engines/raw_<label>.jsonl``; the checks (valid commands, Cyrillic, the chat filter) are
done afterwards by ``engines_report.py`` with the agent's own code. The client is light (threads and urllib) so it
can run from .133 next to other work.
"""
from __future__ import annotations

import argparse
import json
import random
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "prompts.jsonl"
OUT = HERE / "results" / "engines"
LEVELS = (1, 8, 16, 32, 64)
#: the engines with the OpenAI API (llama.cpp's llama-server too: response_format json_schema becomes a grammar)
OPENAI = ("vllm", "llamacpp")
#: the tokens of an answer, as the agents ask (llm/config.py num_predict)
PREDICT = {"schema": 320, "chat": 60}


def prompts(dataset: Path, n: int = 200, seed: int = 7) -> None:
    """The first ask of every logged request (no retries, no tool lookups), ``n`` of each kind, with its schema."""
    import sys  # noqa: PLC0415

    sys.path.insert(0, str(dataset.parent.parent))
    from l2_agent.llm import schema  # noqa: PLC0415

    fmt = schema.commands_schema(min_items=0)
    kinds: dict[str, list] = {"schema": [], "chat": []}
    for path in sorted(dataset.rglob("*.jsonl")):
        for raw in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(raw)
            msgs = r.get("messages") or []
            if r.get("retry_of") or not msgs or msgs[0]["role"] != "system" or "lookup" in (r.get("check") or {}):
                continue
            first = []
            for m in msgs:
                if m["role"] == "assistant":
                    break
                first.append({"role": m["role"], "content": m["content"]})
            if r["role"] in ("plan", "event") and r.get("format") == "schema":
                kinds["schema"].append({"kind": "schema", "role": r["role"], "messages": first})
            elif r["role"] == "chat" and r.get("format") is None:
                kinds["chat"].append({"kind": "chat", "role": "chat", "messages": first})
    rng = random.Random(seed)
    DATA.parent.mkdir(parents=True, exist_ok=True)
    with DATA.open("w", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "format", "format": fmt}) + "\n")
        for kind, rows in kinds.items():
            rng.shuffle(rows)
            for i, row in enumerate(rows[:n]):
                f.write(json.dumps({**row, "i": i}, ensure_ascii=False) + "\n")
            print(kind, min(n, len(rows)), "of", len(rows))


def shared_first(src: Path = DATA, dst: Path | None = None, share: float = 0.5) -> Path:
    """
    The same prompts with the lines of the system prompt that most prompts of a kind share (rules, commands, the
    language) first and the agent's own lines (who it is, its persona, where it is now) after them: a prefix cache
    can then keep the shared part. The words are the same, only their order changes.
    """
    from collections import Counter  # noqa: PLC0415

    dst = dst or src.with_name("prompts_shared.jsonl")
    lines = [json.loads(x) for x in src.read_text(encoding="utf-8").splitlines()]
    head, rows = lines[0], lines[1:]
    out = [head]
    for kind in ("schema", "chat"):
        group = [r for r in rows if r["kind"] == kind]
        seen = Counter(line for r in group for line in set(r["messages"][0]["content"].split("\n")))
        common = {line for line, n in seen.items() if n >= share * len(group) and line.strip()}
        for r in group:
            system = r["messages"][0]["content"].split("\n")
            shared = [x for x in system if x in common]
            own = [x for x in system if x not in common and x.strip()]
            text = "\n".join(shared) + "\n\nAbout you:\n" + "\n".join(own)
            out.append({**r, "messages": [{"role": "system", "content": text}, *r["messages"][1:]]})
        print(kind, len(common), "shared lines")
    dst.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in out), encoding="utf-8")
    return dst


def _stream(req: urllib.request.Request, engine: str, timeout: float) -> dict:
    """Reads a streamed answer: the text, the time to the first token, the tokens (as the server counts them)."""
    t0 = time.perf_counter()
    first, text, prompt_tokens, gen_tokens, err = None, [], None, None, ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8").strip()
                if not line:
                    continue
                if engine in OPENAI:
                    if not line.startswith("data:"):
                        continue
                    line = line[5:].strip()
                    if line == "[DONE]":
                        break
                    d = json.loads(line)
                    if d.get("usage"):
                        prompt_tokens = d["usage"].get("prompt_tokens")
                        gen_tokens = d["usage"].get("completion_tokens")
                    for ch in d.get("choices") or []:
                        piece = (ch.get("delta") or {}).get("content") or ""
                        if piece:
                            first = first or time.perf_counter()
                            text.append(piece)
                else:
                    d = json.loads(line)
                    piece = (d.get("message") or {}).get("content") or ""
                    if piece:
                        first = first or time.perf_counter()
                        text.append(piece)
                    if d.get("done"):
                        prompt_tokens, gen_tokens = d.get("prompt_eval_count"), d.get("eval_count")
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"[:200]
    end = time.perf_counter()
    return {"text": "".join(text), "ttft_s": None if first is None else round(first - t0, 3),
            "wall_s": round(end - t0, 3), "prompt_tokens": prompt_tokens, "gen_tokens": gen_tokens, "error": err}


def request(engine: str, url: str, model: str, row: dict, fmt: dict, timeout: float = 180.0) -> dict:
    schema_on = row["kind"] == "schema"
    if engine in OPENAI:
        body = {"model": model, "messages": row["messages"], "stream": True, "max_tokens": PREDICT[row["kind"]],
                "temperature": 0.7, "stream_options": {"include_usage": True},
                "chat_template_kwargs": {"enable_thinking": False}}
        if schema_on:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "commands", "schema": fmt}}
        target = f"{url}/v1/chat/completions"
    else:
        body = {"model": model, "messages": row["messages"], "stream": True, "think": False, "keep_alive": -1,
                "options": {"temperature": 0.7, "num_ctx": 8192, "num_predict": PREDICT[row["kind"]]}}
        if schema_on:
            body["format"] = fmt
        target = f"{url}/api/chat"
    req = urllib.request.Request(target, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return _stream(req, engine, timeout)


def run(engine: str, url: str, model: str, label: str, levels=LEVELS, repeat: int = 2, data: Path = DATA) -> None:
    """Every level: ``repeat`` batches of ``level`` requests (at least 8 requests), plans then chat; one warm-up."""
    lines = [json.loads(x) for x in data.read_text(encoding="utf-8").splitlines()]
    fmt = lines[0]["format"]
    pool = {k: [r for r in lines[1:] if r["kind"] == k] for k in ("schema", "chat")}
    OUT.mkdir(parents=True, exist_ok=True)
    out = (OUT / f"raw_{label}.jsonl").open("a", encoding="utf-8")
    cursor = {"schema": 0, "chat": 0}

    def take(kind: str, n: int) -> list[dict]:
        rows = [pool[kind][(cursor[kind] + j) % len(pool[kind])] for j in range(n)]
        cursor[kind] += n
        return rows

    with ThreadPoolExecutor(max(levels)) as ex:
        for kind in ("schema", "chat"):  # warm-up: the model loaded, the schema compiled
            list(ex.map(lambda r: request(engine, url, model, r, fmt), take(kind, 2)))
        for level in levels:
            for kind in ("schema", "chat"):
                for b in range(repeat):
                    rows = take(kind, max(level, 8) if level > 1 else 8)
                    t0 = time.time()
                    if level == 1:
                        results = [request(engine, url, model, r, fmt) for r in rows]
                    else:
                        results = list(ex.map(lambda r: request(engine, url, model, r, fmt), rows))
                    wall = time.time() - t0
                    for r, res in zip(rows, results):
                        out.write(json.dumps({"type": "req", "engine": engine, "label": label, "level": level,
                                              "kind": kind, "batch": b, "i": r["i"], "role": r["role"], **res},
                                             ensure_ascii=False) + "\n")
                    gen = sum(x["gen_tokens"] or 0 for x in results)
                    out.write(json.dumps({"type": "batch", "engine": engine, "label": label, "level": level,
                                          "kind": kind, "batch": b, "n": len(rows), "start": t0, "wall_s": round(wall, 2),
                                          "gen_tokens": gen, "errors": sum(1 for x in results if x["error"])}) + "\n")
                    out.flush()
                    print(f"{label} {kind:6} level {level:2} batch {b}: {len(rows)} in {wall:5.1f} s, "
                          f"{len(rows) / wall:5.2f} req/s, {gen / wall:6.0f} gen tok/s, "
                          f"errors {sum(1 for x in results if x['error'])}", flush=True)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=("prompts", "shared", "run"))
    p.add_argument("--data", type=Path, default=DATA)
    p.add_argument("--dataset", type=Path, default=Path.home() / "workspace/llmtest/l2_agent/dataset/llm")
    p.add_argument("--engine", choices=("ollama", *OPENAI), default="ollama")
    p.add_argument("--url", default="http://192.168.1.131:11434")
    p.add_argument("--model", default="qwen3.5:9b")
    p.add_argument("--label", default="")
    p.add_argument("--levels", default=",".join(map(str, LEVELS)))
    p.add_argument("--repeat", type=int, default=2)
    a = p.parse_args()
    if a.cmd == "prompts":
        prompts(a.dataset)
    elif a.cmd == "shared":
        print(shared_first())
    else:
        run(a.engine, a.url, a.model, a.label or a.engine, tuple(int(x) for x in a.levels.split(",")), a.repeat,
            a.data)


if __name__ == "__main__":
    main()
