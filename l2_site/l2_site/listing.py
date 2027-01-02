"""The list of who is online: filters, order and pages, all on the server, so a browser gets one page of it."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

PAGE = 100
#: x, y and how far from there
NEAR = re.compile(r"(-?\d{1,6}),(-?\d{1,6}),(\d{1,6})\Z")
ORDER: dict[str, Callable[[dict], object]] = {
    "name": lambda r: r["name"].lower(),
    "level": lambda r: r["level"] or 0,
    "class": lambda r: r["class"],
    "clan": lambda r: (r["clan"] or {}).get("name", "").lower(),
    "place": lambda r: (r["place"] or {}).get("name", ""),
    "group": lambda r: r["group"],
    "agent": lambda r: r["agent"] or "",
    "doing": lambda r: (r["store"] or "", str((r["step"] or [""])[0])),
}


@dataclass(frozen=True)
class Filter:
    text: str = ""
    group: str = ""
    store: str = ""
    clan: int | None = None
    town: str = ""
    level_from: int = 0
    level_to: int = 99
    near: str = ""

    def fits(self, r: dict) -> bool:
        text = self.text.strip().lower()
        if text and not any(text in (v or "").lower() for v in (r["name"], r["title"], r["agent"], r["class"], (r["clan"] or {}).get("name"),
                                                                 (r["place"] or {}).get("name"))) and text != str(r["id"]):
            return False
        if self.group == "offline_shop":
            if not r["offline_shop"]:
                return False
        elif self.group and (r["group"] != self.group or r["offline_shop"]):
            return False
        if self.store and (not r["store"] or self.store not in ("any", r["store"])):
            return False
        if self.clan is not None and (r["clan"] or {}).get("id", 0) != self.clan:
            return False
        if self.town and (r["place"] or {}).get("town") != self.town:
            return False
        if self.near and (m := NEAR.match(self.near)):
            x, y, far = map(int, m.groups())
            if (r["x"] - x) ** 2 + (r["y"] - y) ** 2 > far ** 2:
                return False
        return self.level_from <= (r["level"] or 0) <= self.level_to


def page(rows: Iterable[dict], wanted: Filter, order: str = "level", down: bool = True, number: int = 1, size: int = PAGE) -> dict:
    found = [r for r in rows if wanted.fits(r)]
    found.sort(key=lambda r: r["name"].lower())
    if order != "name" or down:
        found.sort(key=ORDER.get(order, ORDER["level"]), reverse=down)
    return {"total": len(found), "page": number, "pages": max(1, -(-len(found) // size)), "rows": found[(number - 1) * size:number * size]}
