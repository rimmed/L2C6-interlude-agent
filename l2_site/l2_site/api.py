"""The pages and what they ask for. Everything is a ``GET``: nothing in the game can be changed from here."""

from __future__ import annotations

import io
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .agentdb import AgentDb
from .card import CharacterCard
from .config import Config
from .db import DbAway, ReadDb
from .feed import ServerFeed
from .gamedb import GameDb
from .listing import Filter, page
from .names import Names
from .sampler import Sampler
from .search import Search
from .status import StatusBoard
from .world import World

ICON = re.compile(r"[a-z0-9_ .'()-]+\Z")
FOREVER = {"Cache-Control": "public, max-age=604800"}


def crest_png(raw: bytes) -> bytes | None:
    """The client keeps a crest as a small DDS picture."""
    try:
        from PIL import Image
        picture = Image.open(io.BytesIO(raw))
        out = io.BytesIO()
        picture.convert("RGBA").save(out, "PNG")
        return out.getvalue()
    except (ImportError, OSError, ValueError, NotImplementedError):
        return None


class Site:
    """All the parts, put together from the settings."""

    def __init__(self, config: Config, names: Names | None = None):
        names = names or Names.load(config.data)
        agents = AgentDb(ReadDb(config.agents_options, config.agents_schema)) if config.agents_options else None
        self.worlds = {s.id: World(s, names, ServerFeed(s.feed_url, s.feed_token), GameDb(ReadDb(s.db_options, s.db_schema)),
                                   agents if s.id == config.agents_server else None) for s in config.servers}
        self.config, self.names = config, names
        self.search = Search(self.worlds)
        self.board = StatusBoard(self.worlds, config.login_probes, agents)
        self.sampler = Sampler(self.board, config.state / "history.sqlite")

    def start(self) -> None:
        for part in (*(w.feed for w in self.worlds.values()), self.board, self.sampler):
            part.start()

    def stop(self) -> None:
        for part in (*(w.feed for w in self.worlds.values()), self.board, self.sampler):
            part.stop()
        for db in {id(d): d for w in self.worlds.values() for d in (w.game.db, w.agents and w.agents.db) if d}.values():
            db.close()

    def world(self, server: str) -> World:
        if server not in self.worlds:
            raise HTTPException(404, "no such server")
        return self.worlds[server]


def create_app(site: Site) -> FastAPI:
    @asynccontextmanager
    async def life(_app: FastAPI):
        site.start()
        yield
        site.stop()

    app = FastAPI(title="Aden Alive", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.middleware("http")
    async def guard(request, call_next):
        answer = await call_next(request)
        answer.headers["X-Content-Type-Options"] = "nosniff"
        answer.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
        answer.headers.setdefault("Cache-Control", "no-store" if request.url.path.startswith("/api/") else "no-cache")
        return answer

    @app.exception_handler(DbAway)
    async def away(_request, error: DbAway):
        return JSONResponse({"detail": f"База не відповідає: {error}"}, 503)

    @app.get("/api/status")
    def status():
        return site.board.board

    @app.get("/api/history/{server}")
    def history(server: str, hours: float = Query(24, ge=1, le=24 * 366)):
        site.world(server)
        return site.sampler.curve(server, hours)

    @app.get("/api/online/{server}")
    def online(server: str, q: str = Query("", max_length=64), group: str = "", store: str = "", clan: int | None = None, town: str = "",
               level_from: int = 0, level_to: int = 99, order: str = "level", down: bool = True, number: int = Query(1, ge=1, alias="page")):
        w = site.world(server)
        rows = w.online()
        towns = sorted({r["place"]["town"] for r in rows if r["place"]})
        return {**page(rows, Filter(q, group, store, clan, town, level_from, level_to), order, down, number), "all": len(rows), "towns": towns,
                "feed": w.feed.state, "age": w.age()}

    @app.get("/api/characters/{server}/{character}")
    def character(server: str, character: int):
        card = CharacterCard(site.world(server)).make(character)
        if card is None:
            raise HTTPException(404, "no such character")
        return card

    @app.get("/api/search")
    def search(q: str = Query(max_length=64)):
        return site.search.find(q)

    @app.get("/crests/{server}/{number}.png")
    def crest(server: str, number: int):
        w = site.world(server)
        raw = w.cache.get(("crest", number), 3600, lambda: w.game.crest(number))
        picture = crest_png(raw) if raw else None
        if picture is None:
            raise HTTPException(404)
        return Response(picture, media_type="image/png", headers=FOREVER)

    @app.get("/icons/{name}.png")
    def icon(name: str):
        path = site.config.data / "icons" / f"{name}.png"
        if not ICON.match(name) or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers=FOREVER)

    @app.get("/api/{_rest:path}")
    def nothing(_rest: str):
        raise HTTPException(404)

    _pages(app, site.config.web)
    return app


def _pages(app: FastAPI, web: Path) -> None:
    """The built pages; every other address is a page of theirs."""
    if (web / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=web / "assets"))

    @app.get("/{_rest:path}")
    def index(_rest: str):
        if not (web / "index.html").is_file():
            raise HTTPException(404, "the pages are not built: npm run build in web/")
        return FileResponse(web / "index.html")
