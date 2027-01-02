"""The settings: one TOML file. Passwords and tokens stand in files of their own, never in it."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Probe:
    """A port that must answer."""

    name: str
    host: str
    port: int


@dataclass(frozen=True)
class ServerConfig:
    """One game server with its database."""

    id: str
    name: str
    #: MariaDB option file (``[client]``: host, user, password) and the schema
    db_options: Path | None
    db_schema: str = "l2jdb"
    #: the exporter of the server (``MonitorServer``); empty: only the database is read
    feed_url: str = ""
    feed_token: str = field(default="", repr=False)
    probes: tuple[Probe, ...] = ()
    #: accounts of the RL training and of tests, shown apart from people
    rl_accounts: str = "rlactor.*"


@dataclass(frozen=True)
class Config:
    servers: tuple[ServerConfig, ...]
    login_probes: tuple[Probe, ...] = ()
    agents_options: Path | None = None
    agents_schema: str = "aden_agents"
    #: the server the agents play on
    agents_server: str = ""
    #: the reference and the icons (``build_reference``), the built pages, the history of the site's own
    data: Path = Path("data")
    web: Path = Path("web/dist")
    state: Path = Path("state")
    host: str = "0.0.0.0"
    port: int = 8080


def _secret(path: Path) -> str:
    if path.stat().st_mode & 0o077:
        raise PermissionError(f"{path} is readable by others: chmod 600 it")
    return path.read_text().strip()


def _probes(rows: list[dict]) -> tuple[Probe, ...]:
    return tuple(Probe(r["name"], r["host"], int(r["port"])) for r in rows)


def load(path: Path) -> Config:
    """Paths in the file are relative to it."""
    raw, base = tomllib.loads(path.read_text()), path.resolve().parent

    def at(value: str | None) -> Path | None:
        return base / Path(value).expanduser() if value else None

    servers = tuple(ServerConfig(
        id=s["id"], name=s.get("name", s["id"]), db_options=at(s.get("db_options")), db_schema=s.get("db_schema", "l2jdb"),
        feed_url=s.get("feed_url", ""), feed_token=_secret(at(s["feed_token_file"])) if s.get("feed_token_file") else "",
        probes=_probes(s.get("probe", [])), rl_accounts=s.get("rl_accounts", "rlactor.*"),
    ) for s in raw.get("server", []))
    if not servers:
        raise ValueError(f"{path}: no [[server]]")
    if len({s.id for s in servers}) != len(servers):
        raise ValueError(f"{path}: two servers with the same id")
    site, agents = raw.get("site", {}), raw.get("agents", {})
    more = {k: at(site[k]) for k in ("data", "web", "state") if k in site}
    return Config(servers, _probes(raw.get("login", {}).get("probe", [])), at(agents.get("db_options")),
                  agents.get("db_schema", "aden_agents"), agents.get("server", servers[0].id), host=site.get("host", "0.0.0.0"), port=int(site.get("port", 8080)), **more)
