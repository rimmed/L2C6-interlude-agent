"""
The page's server: which agents run, the pictures of the one watched, the ground around it. It only reads what the
agents write; the one thing it writes is the mark that somebody watches.
"""

from __future__ import annotations

import gzip
import json
import logging
import re
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .files import TOUCH_S, sight_file, watch_file

log = logging.getLogger(__name__)

PAGE = Path(__file__).with_name("page.html")
ACCOUNT = re.compile(r"^[A-Za-z0-9_]{1,45}$")
#: the pictures of an agent are kept so long, also after the page is closed; it is told of a watcher for so long after
#: the last question about it
KEPT_S, ASKED_S = 600.0, 4.0
#: how often the file is looked at
POLL_S = 0.2
#: an agent whose status is older is not listed (the status is written every minute)
STATUS_S = 180.0


def events_between(before: dict | None, now: dict) -> list[dict]:
    """What happened between two pictures: another target, another thing it does, a reason to pull nothing."""
    out = []
    was = before or {}
    target, last = now["me"]["target"], (was.get("me") or {}).get("target", 0)
    if target != last:
        choice = now.get("pull") or now.get("choice") or {}
        mob = next((m for m in now["mobs"] if m["id"] == target), None)
        if target and mob is not None:
            why = choice.get("why") if choice.get("target") == target else None
            out.append({"at": now["time"], "kind": "target", "name": mob["name"], "level": mob["level"], "why": why, "by": choice.get("by")})
        elif last and not target:
            out.append({"at": now["time"], "kind": "no_target"})
    note, noted = ((p.get("play") or {}).get("note") for p in (now, was))
    if note and note != noted:
        out.append({"at": now["time"], "kind": "note", "note": note})
    return out


class Watched:
    """One agent somebody watches: marks it, keeps its last pictures."""

    def __init__(self, state_dir: Path, account: str):
        self.mark, self.file = watch_file(state_dir, account), sight_file(state_dir, account)
        self._lock = threading.Lock()
        #: (when, the picture packed)
        self.pictures: deque[tuple[float, bytes]] = deque()
        self.events: deque[dict] = deque()
        self.asked_at = time.time()
        #: when this watch began: an older picture is not what goes on now
        self._since = self.asked_at - 1.0
        self._touched_at, self._seen, self._last = 0.0, 0, None

    def ask(self, now: float) -> None:
        """Somebody looks at it."""
        if now - self.asked_at > ASKED_S:
            self._since = now - 1.0
        self.asked_at = now

    def look(self, now: float) -> None:
        """Touch the mark when it is time and somebody looks, take a new picture when there is one."""
        if now - self.asked_at < ASKED_S and now - self._touched_at >= TOUCH_S:
            self._touched_at = now
            self.mark.parent.mkdir(parents=True, exist_ok=True)
            self.mark.touch()
        try:
            stamp = self.file.stat().st_mtime_ns
            if stamp == self._seen:
                return
            raw = self.file.read_bytes()
            picture = json.loads(raw)
        except (OSError, ValueError):
            return
        self._seen = stamp
        if now - picture["time"] > KEPT_S or self._last is not None and picture["time"] <= self._last["time"]:
            return  # what an earlier watch left behind
        with self._lock:
            self.events.extend(events_between(self._last, picture))
            self.pictures.append((picture["time"], gzip.compress(raw, 4)))
            self._last = picture
            while self.pictures and self.pictures[0][0] < now - KEPT_S:
                self.pictures.popleft()
            while self.events and self.events[0]["at"] < now - KEPT_S:
                self.events.popleft()

    def picture(self, at: float | None = None) -> bytes | None:
        """The last picture, or the one of a moment (the last before it, else the first), packed."""
        with self._lock:
            if not self.pictures:
                return None
            if at is None:
                return self.pictures[-1][1] if self.pictures[-1][0] >= self._since else None
            found = self.pictures[0][1]
            for when, packed in self.pictures:
                if when > at:
                    break
                found = packed
            return found

    def brief(self) -> dict:
        """The span of the pictures and what happened in it."""
        with self._lock:
            return {"now": time.time(), "first": self.pictures[0][0] if self.pictures else None,
                    "last": self.pictures[-1][0] if self.pictures else None, "events": list(self.events)}


def _status_files(state_dir: Path) -> dict[str, Path]:
    """Account -> where its state is told; whose memory is in the database tells it only to its mind."""
    out: dict[str, tuple[int, Path]] = {}
    for account, path in (*((p.stem, p) for p in (state_dir / "status").glob("*.json")),
                          *((p.parent.name, p) for p in (state_dir / "mind").glob("*/status.json"))):
        try:
            out[account] = max(out.get(account, (0, path)), (path.stat().st_mtime_ns, path))
        except OSError:
            continue
    return {account: path for account, (_, path) in out.items()}


class SightServer:
    """The agents of one or several state directories."""

    def __init__(self, state_dirs: list[Path], ground=None):
        self.state_dirs = state_dirs
        self.ground = ground
        self._watched: dict[tuple[int, str], Watched] = {}
        #: accounts seen playing: the mind's file goes by the player's first one, whichever it plays
        self._known: set[tuple[int, str]] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        threading.Thread(target=self._run, name="sight", daemon=True).start()

    def close(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(POLL_S):
            now = time.time()
            with self._lock:
                self._watched = {k: w for k, w in self._watched.items() if now - w.asked_at < KEPT_S}
                watched = list(self._watched.values())
            for w in watched:
                try:
                    w.look(now)
                except Exception:  # noqa: BLE001 - one agent's file must not end the others'
                    log.exception("Watching %s", w.file)

    def agents(self) -> list[dict]:
        """Who plays now, by the status files."""
        now, out = time.time(), []
        for n, state_dir in enumerate(self.state_dirs):
            for account, path in _status_files(state_dir).items():
                try:
                    if now - path.stat().st_mtime > STATUS_S:
                        continue
                    st = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                account = st.get("account") or account
                if not ACCOUNT.match(account):
                    continue
                self._known.add((n, account))
                out.append({"dir": n, "account": account, "name": st.get("name"), "level": st.get("level"), "class_id": st.get("class_id"),
                            "area": st.get("area"), "step": st.get("step")})
        return sorted(out, key=lambda a: (a["name"] or a["account"]).lower())

    def watch(self, n: int, account: str) -> Watched | None:
        """The agent somebody asks about; it is watched from now on."""
        if not ACCOUNT.match(account) or not 0 <= n < len(self.state_dirs):
            return None
        if (n, account) not in self._known and account not in _status_files(self.state_dirs[n]):
            return None
        with self._lock:
            w = self._watched.get((n, account))
            if w is None:
                w = self._watched[n, account] = Watched(self.state_dirs[n], account)
            w.ask(time.time())
            return w

    def serve(self, host: str, port: int) -> ThreadingHTTPServer:
        """The HTTP server, not started yet."""
        return ThreadingHTTPServer((host, port), _handler(self))


def _handler(sight: SightServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                self._answer(url.path, query)
            except (ValueError, KeyError):
                self.reply(400, "text/plain", b"bad request")
            except ConnectionError:
                pass

        def _answer(self, path: str, query: dict[str, str]) -> None:
            if path == "/":
                self.reply(200, "text/html; charset=utf-8", PAGE.read_bytes())
            elif path == "/api/agents":
                self.json(sight.agents())
            elif path == "/api/ground":
                tile = sight.ground.tile(int(query["x"]), int(query["y"]), int(query["z"])) if sight.ground is not None else None
                self.packed("application/octet-stream", tile, cache=True)
            elif path in ("/api/sight", "/api/brief"):
                w = sight.watch(int(query.get("dir", 0)), query.get("account", ""))
                if w is None:
                    self.reply(404, "text/plain", b"no such agent")
                elif path == "/api/brief":
                    self.json(w.brief())
                else:
                    self.packed("application/json", w.picture(float(query["at"]) if "at" in query else None))
            else:
                self.reply(404, "text/plain", b"not found")

        def json(self, body) -> None:
            self.reply(200, "application/json", json.dumps(body, ensure_ascii=False).encode())

        def packed(self, kind: str, body: bytes | None, cache: bool = False) -> None:
            """A gzipped answer, nothing to show is 204."""
            if body is None:
                self.reply(204, kind, b"", cache)
            elif "gzip" in self.headers.get("Accept-Encoding", ""):
                self.reply(200, kind, body, cache, "gzip")
            else:
                self.reply(200, kind, gzip.decompress(body), cache)

        def reply(self, code: int, kind: str, body: bytes, cache: bool = False, encoding: str = "") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "max-age=3600" if cache else "no-store")
            if encoding:
                self.send_header("Content-Encoding", encoding)
            if code != 204:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:  # quiet: several requests a second
            pass

    return Handler
