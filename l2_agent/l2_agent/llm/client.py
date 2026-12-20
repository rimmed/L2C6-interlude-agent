"""One call of Ollama's ``/api/chat`` (standard library only); it never raises: a failure is a reply with ``error``."""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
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
        try:
            with urllib.request.urlopen(self.url + "/api/version", timeout=timeout) as r:
                return json.loads(r.read()).get("version")
        except (urllib.error.URLError, OSError, ValueError):
            return None
