"""
One call of the model (standard library only): Ollama's ``/api/chat`` or the OpenAI API of vLLM
(``/v1/chat/completions``). It never raises: a failure is a reply with ``error``. Both clients take the same
arguments and give the same :class:`LLMReply`; :func:`make_client` picks one by :attr:`.config.LLMConfig.engine`.

``urllib`` is imported by the calls: with ``ssl`` it takes 2 MB, and an agent whose talk goes through the society makes none.
"""

from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass, field

NS = 1e9


@dataclass
class LLMReply:
    """What came back, with the server's own timings (seconds) and token counts."""

    text: str = ""
    thinking: str = ""
    tool_calls: list = field(default_factory=list)
    done_reason: str = ""
    prompt_tokens: int = 0
    gen_tokens: int = 0
    load_s: float = 0.0
    prompt_s: float = 0.0
    gen_s: float = 0.0
    #: from sending the request to the last byte of the answer, as the caller saw it
    wall_s: float = 0.0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def cut(self) -> bool:
        """The answer ran into ``num_predict``."""
        return self.done_reason == "length"

    def brief(self) -> dict:
        return {"done_reason": self.done_reason, "prompt_tokens": self.prompt_tokens, "gen_tokens": self.gen_tokens,
                "load_s": round(self.load_s, 3), "prompt_s": round(self.prompt_s, 3), "gen_s": round(self.gen_s, 3),
                "wall_s": round(self.wall_s, 3), "error": self.error}


class OllamaClient:
    """The server at ``url``."""

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def chat(self, model: str, messages: list[dict], fmt: dict | str | None = None, options: dict | None = None,
             think: bool | None = False, keep_alive: int | str | None = None, tools: list | None = None,
             timeout: float = 30.0) -> LLMReply:
        payload: dict = {"model": model, "messages": messages, "stream": False, "options": options or {}}
        if think is not None:
            payload["think"] = think
        if fmt is not None:
            payload["format"] = fmt
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        if tools:
            payload["tools"] = tools
        import urllib.error  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415

        req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=max(timeout, 0.1)) as r:
                out = json.loads(r.read())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")[:300]
            return LLMReply(error=f"http {exc.code}: {body}", wall_s=time.time() - t0)
        except (socket.timeout, TimeoutError):
            return LLMReply(error="timeout", wall_s=time.time() - t0)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            text = "timeout" if isinstance(reason, (socket.timeout, TimeoutError)) else repr(reason)
            return LLMReply(error=text, wall_s=time.time() - t0)
        msg = out.get("message") or {}
        return LLMReply(text=msg.get("content") or "", thinking=msg.get("thinking") or "",
                        tool_calls=msg.get("tool_calls") or [], done_reason=out.get("done_reason") or "",
                        prompt_tokens=int(out.get("prompt_eval_count") or 0), gen_tokens=int(out.get("eval_count") or 0),
                        load_s=(out.get("load_duration") or 0) / NS, prompt_s=(out.get("prompt_eval_duration") or 0) / NS,
                        gen_s=(out.get("eval_duration") or 0) / NS, wall_s=time.time() - t0,
                        error=out.get("error"))

    def version(self, timeout: float = 5.0) -> str | None:
        import urllib.error  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415

        try:
            with urllib.request.urlopen(self.url + "/api/version", timeout=timeout) as r:
                return json.loads(r.read()).get("version")
        except (urllib.error.URLError, OSError, ValueError):
            return None


def _post(url: str, payload: dict, timeout: float) -> tuple[dict | None, LLMReply | None, float]:
    """The JSON answer of a POST, or the failure as a reply; and when it was sent."""
    import urllib.error  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=max(timeout, 0.1)) as r:
            return json.loads(r.read()), None, t0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        return None, LLMReply(error=f"http {exc.code}: {body}", wall_s=time.time() - t0), t0
    except (socket.timeout, TimeoutError):
        return None, LLMReply(error="timeout", wall_s=time.time() - t0), t0
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        text = "timeout" if isinstance(reason, (socket.timeout, TimeoutError)) else repr(reason)
        return None, LLMReply(error=text, wall_s=time.time() - t0), t0


class OpenAIClient:
    """
    vLLM (or another server of the OpenAI chat API) at ``url``. Ollama's arguments are taken over: ``fmt`` (a schema)
    as ``response_format`` json_schema, ``think`` as the chat template's ``enable_thinking``, ``num_predict`` as
    ``max_tokens``; ``keep_alive`` and ``num_ctx`` are the server's own (its command line). Tool calls go out and come
    back as Ollama's (``function.arguments`` a dict, an ``id`` kept), the ``tool`` messages get the call's id.
    """

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    @staticmethod
    def _messages(messages: list[dict]) -> list[dict]:
        """Ollama's messages in OpenAI's form: the calls with ids and arguments as text, the tool answers by id."""
        out, waiting = [], []
        for n, m in enumerate(messages):
            m = dict(m)
            if m.get("role") == "assistant" and m.get("tool_calls"):
                calls = []
                for k, call in enumerate(m["tool_calls"]):
                    fn = dict(call.get("function") or {})
                    args = fn.get("arguments")
                    fn["arguments"] = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
                    cid = call.get("id") or f"call_{n}_{k}"
                    calls.append({"id": cid, "type": "function", "function": fn})
                    waiting.append(cid)
                m["tool_calls"] = calls
            elif m.get("role") == "tool":
                m.pop("tool_name", None)
                m["tool_call_id"] = m.get("tool_call_id") or (waiting.pop(0) if waiting else "call")
            out.append(m)
        return out

    def chat(self, model: str, messages: list[dict], fmt: dict | str | None = None, options: dict | None = None,
             think: bool | None = False, keep_alive: int | str | None = None, tools: list | None = None,
             timeout: float = 30.0) -> LLMReply:
        options = options or {}
        payload: dict = {"model": model, "messages": self._messages(messages), "stream": False}
        if "temperature" in options:
            payload["temperature"] = options["temperature"]
        if options.get("num_predict"):
            payload["max_tokens"] = int(options["num_predict"])
        if think is not None:
            payload["chat_template_kwargs"] = {"enable_thinking": bool(think)}
        if isinstance(fmt, dict):
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": fmt}}
        elif fmt == "json":
            payload["response_format"] = {"type": "json_object"}
        if tools:
            payload["tools"] = tools
        out, failed, t0 = _post(self.url + "/v1/chat/completions", payload, timeout)
        if failed is not None:
            return failed
        if out.get("error"):
            err = out["error"]
            return LLMReply(error=str(err.get("message") if isinstance(err, dict) else err), wall_s=time.time() - t0)
        choice = (out.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = []
        for call in msg.get("tool_calls") or []:
            fn = dict(call.get("function") or {})
            try:
                fn["arguments"] = json.loads(fn.get("arguments") or "{}")
            except (TypeError, ValueError):
                fn["arguments"] = {}
            calls.append({"id": call.get("id"), "function": fn})
        usage = out.get("usage") or {}
        return LLMReply(text=msg.get("content") or "", thinking=msg.get("reasoning_content") or msg.get("reasoning") or "",
                        tool_calls=calls, done_reason=choice.get("finish_reason") or "",
                        prompt_tokens=int(usage.get("prompt_tokens") or 0),
                        gen_tokens=int(usage.get("completion_tokens") or 0), wall_s=time.time() - t0)

    def version(self, timeout: float = 5.0) -> str | None:
        import urllib.error  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415

        for path, key in (("/version", "version"), ("/v1/models", None)):
            try:
                with urllib.request.urlopen(self.url + path, timeout=timeout) as r:
                    out = json.loads(r.read())
                return str(out.get(key)) if key else "openai " + ",".join(m.get("id", "?") for m in out.get("data", []))
            except (urllib.error.URLError, OSError, ValueError, AttributeError):
                continue
        return None


def make_client(config) -> OllamaClient | OpenAIClient:
    """The client of ``config.engine``: ``"vllm"`` (any OpenAI chat API) or ``"ollama"``."""
    return OpenAIClient(config.url) if config.engine == "vllm" else OllamaClient(config.url)
