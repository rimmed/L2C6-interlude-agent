"""How content a player is with each of its aims, and what it learned of the ways."""

from __future__ import annotations

from dataclasses import dataclass, field

from .aim import AIMS

#: contentment halves in so many hours of play in which nothing comes of the aim
FADES_H = 3.0
#: a player knows nothing of a way it never tried: it hopes for this much contentment an hour
HOPE = 0.25
#: how much one hour on a way changes what the player thinks of it
LEARNS = 0.3


@dataclass
class Contentment:
    """The contentment with each aim (0-1) and what an hour on each way has brought."""

    level: dict[str, float] = field(default_factory=dict)
    #: "way/aim" -> contentment an hour it brought
    worth: dict[str, float] = field(default_factory=dict)
    #: what the hour under way has brought so far, by aim
    brought: dict[str, float] = field(default_factory=dict)

    def of(self, aim: str) -> float:
        return self.level.get(aim, 0.5)

    def note(self, event: str, amount: float, aims: list[str]) -> None:
        for name in aims:
            fed = AIMS[name].feeds.get(event, 0.0) * amount
            if fed:
                now = self.of(name)
                self.level[name] = min(max(now + (fed * (1.0 - now) if fed > 0 else fed * now), 0.0), 1.0)
                self.brought[name] = self.brought.get(name, 0.0) + fed

    def pass_time(self, hours: float, ways: list[str], aims: list[str]) -> None:
        """``hours`` were played on ``ways``: what they brought is learned, and contentment fades."""
        if hours <= 0.0:
            return
        rate = 1.0 - (1.0 - LEARNS) ** hours
        for aim in aims:
            self.level[aim] = self.of(aim) * 0.5 ** (hours / FADES_H)
            got = min(max(self.brought.get(aim, 0.0) / hours, 0.0), 1.5)
            for way in ways:
                key = f"{way}/{aim}"
                was = self.worth.get(key, HOPE)
                self.worth[key] = round(was + (got - was) * rate, 4)
        self.brought = {}

    def expected(self, way: str, aim: str) -> float:
        return self.worth.get(f"{way}/{aim}", HOPE)
