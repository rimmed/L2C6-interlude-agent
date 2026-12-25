#!/usr/bin/env python3
"""results/prompt_examples.md: a few of the bench's prompts word for word, with the answers of Ollama and vLLM AWQ."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path.home() / "workspace/llmtest/l2_agent"))
from l2_agent.mind.backend import parse_answer  # noqa: E402
from l2_agent.society.chat_filter import ChatFilter  # noqa: E402

FLT = ChatFilter(name="x")
ROWS = [json.loads(x) for x in (HERE / "data/prompts.jsonl").read_text(encoding="utf-8").splitlines()]
SHARED = [json.loads(x) for x in (HERE / "data/prompts_shared.jsonl").read_text(encoding="utf-8").splitlines()]
PICK = [("schema", 5, "Плановий огляд (plan), раз на 15 хв"),
        ("schema", 12, "Подія: загинув член паті (event: member_died)"),
        ("schema", 17, "Подія: закінчуються soulshot (event: low_supplies shots)"),
        ("chat", None, "Чат: репліка гравця в паті (chat)")]


def answer(label, kind, i):
    best = None
    for raw in (HERE / f"results/engines/raw_{label}.jsonl").open(encoding="utf-8"):
        r = json.loads(raw)
        if r["type"] == "req" and r["kind"] == kind and r["i"] == i and not r["error"]:
            if r["level"] == 1:
                return r
            best = best or r
    return best


def check(kind, text):
    if kind == "schema":
        p = parse_answer(text)
        says = [str((c.get("args") or {}).get("text") or "") for c in p.commands if c.get("kind") == "say"]
        bad = [f"say «{s}»: {FLT.check(s).problem}" for s in says if s and not FLT.check(s).ok]
        return ("команди валідні" if not p.errors else "помилки: " + "; ".join(p.errors)) + (
            "; фільтр: " + "; ".join(bad) if bad else ("; фільтр пропустив усі say" if says else ""))
    t = text.strip()
    if t == "-":
        return "мовчання (-)"
    c = FLT.check(t)
    return "фільтр пропустив" if c.ok else f"фільтр відкинув: {c.problem}"


def chat_pick():
    def level1(label):
        return {json.loads(x)["i"] for x in (HERE / f"results/engines/raw_{label}.jsonl").open() if
                json.loads(x)["type"] == "req" and json.loads(x)["kind"] == "chat" and json.loads(x)["level"] == 1}

    have = level1("vllm_awq") & level1("ollama_q4km")
    for r in ROWS[1:]:
        if r["kind"] == "chat" and r["i"] in have and "?" in r["messages"][-1]["content"]:
            return r["i"]


out = ["# Приклади промптів до LLM і відповідей", "",
       "Справжні промпти агентів із навантажувального тесту 20.12 (з набору бенчу `data/prompts.jsonl`), дослівно. "
       "Відповіді — з бенчу 25.12, тієї ж моделі Qwen3.5-9B: Ollama (Q4_K_M) і vLLM (AWQ), по одному запиту за раз, "
       "якщо такий є, інакше з найменшої паралельності. Час — від запиту до останнього токена. Перевірка — кодом агента "
       "(`parse_answer` для команд, `ChatFilter` для реплік).", "",
       "Плани й події йдуть зі схемою JSON (`format` в Ollama, `response_format: json_schema` у vLLM): "
       "`{\"commands\": [0..3 × oneOf {kind: const, args: {...}, why: string}]}`, по гілці на кожен вид команди "
       "(hold, party_play, lead, free, prefer, avoid, go_to, town, say, invite, ..., tune) з обов'язковими аргументами. "
       "Чат — звичайний текст, до 60 токенів. Мислення вимкнене.", ""]
n = 0
for kind, i, title in PICK:
    i = i if i is not None else chat_pick()
    row = next(r for r in ROWS[1:] if r["kind"] == kind and r["i"] == i)
    n += 1
    out += [f"## {n}. {title}", "", f"Роль: `{row['role']}`, промпт №{i} ({kind}).", ""]
    for m in row["messages"]:
        out += [f"**{m['role']}:**", "", "```text", m["content"], "```", ""]
    for label, name in (("ollama_q4km", "Ollama Q4_K_M"), ("vllm_awq", "vLLM AWQ")):
        a = answer(label, kind, i)
        out += [f"**Відповідь {name}** ({a['wall_s']:.2f} с, одночасно {a['level']}, {a['gen_tokens']} токенів; "
                f"{check(kind, a['text'])}):", "", "```text", a["text"], "```", ""]
row = next(r for r in SHARED[1:] if r["kind"] == "schema" and r["i"] == 5)
orig = next(r for r in ROWS[1:] if r["kind"] == "schema" and r["i"] == 5)
o, s = orig["messages"][0]["content"].split("\n"), row["messages"][0]["content"].split("\n")
k = s.index("About you:")
out += ["## 5. Той самий план (№5) у варіанті «спільне спершу»", "",
        "Слова ті самі, змінено лише порядок рядків системного промпту: спільні для більшості промптів рядки — на початку, "
        "рядки агента — після «About you:». User-промпт (стан і події) не змінювався.", "",
        "Було (перші 6 рядків):", "", "```text", *o[:6], "```", "",
        "Стало (перші 6 рядків і кінець):", "", "```text", *s[:6], "...", *s[k - 2:], "```", ""]
(HERE / "results/prompt_examples.md").write_text("\n".join(out), encoding="utf-8")
print("ok", n)
