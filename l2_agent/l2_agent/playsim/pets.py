"""
Who of the simulated players gets a pet, which, and when: the wish, the taste, the choice and the odds of the eggs are the agent's
own (:mod:`l2_agent.pets`). Each player grows from level to level; at each it goes for the pet it wants if it may have it.
Guessed: that the quest succeeds once it is begun, and who has the adena for the food (everybody).
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, replace
from types import SimpleNamespace

from ..persona import MOTIVES, TRAITS, Mood, Persona
from ..pets.choice import PetChoice
from ..pets.quests import FLUTES, LITTLE_WING, WOLF_COLLAR
from ..pets.taste import HATCHLINGS, WOLF, PetTaste
from ..pets.wish import PetWish

#: the flute by the kind of hatchling
FLUTE = {sort: item for item, sort in FLUTES.items()}


@dataclass
class PetPlayer:
    """One player: what it got at which level, and the egg of its hatchling."""

    persona: Persona
    got: dict[str, int]
    egg: str = ""


class PetWorld:
    """``count`` players from ``levels[0]`` to ``levels[1]``. ``traits``: the same for all."""

    def __init__(self, count: int, seed: int = 1, traits: dict[str, float] | None = None, levels: tuple[int, int] = (15, 45)):
        self.levels = levels
        self.players = [self._live(f"{seed}/{n}", traits or {}) for n in range(count)]

    def _live(self, name: str, traits: dict[str, float]) -> PetPlayer:
        rng, drawn = random.Random(f"pets/{name}"), Persona.draw(name)
        persona = replace(drawn, traits={k: traits.get(k, v) for k, v in drawn.traits.items()},
                          motives={k: traits.get(k, v) for k, v in drawn.motives.items()})
        collars = SimpleNamespace(called_by=lambda item: SimpleNamespace(item=item))
        session = SimpleNamespace(char=SimpleNamespace(level=1, items=[]), party=None)
        player, taste = PetPlayer(persona, {}), PetTaste(persona)
        wish = PetWish(session, taste, Mood(persona), PetChoice(session, taste, collars))
        for level in range(self.levels[0], self.levels[1] + 1):
            session.char.level = level
            pick = wish.wants()
            if pick is None or not wish.grown(pick):
                continue
            sort = WOLF
            if pick.quest == LITTLE_WING:
                egg = wish.choice.egg()
                sort, player.egg = rng.choices(HATCHLINGS, weights=egg.odds)[0], egg.name
            player.got[sort] = level
            session.char.items.append({"item_id": WOLF_COLLAR if sort == WOLF else FLUTE[sort]})
        return player

    def share(self, *sorts: str, until: int = 99) -> float:
        """The part of the players with one of ``sorts`` at level ``until``."""
        return sum(any(p.got.get(s, 100) <= until for s in sorts) for p in self.players) / len(self.players)

    def text(self) -> str:
        sorts = (WOLF, *HATCHLINGS)
        lines = [f"{len(self.players)} players, those who have a pet at each level, %:",
                 f"{'level':>7}" + "".join(f"{s:>10}" for s in (*sorts, "any", "both"))]
        for level in range(self.levels[0], self.levels[1] + 1, 5):
            dragons = [any(p.got.get(s, 100) <= level for s in HATCHLINGS) for p in self.players]
            both = sum(d and p.got.get(WOLF, 100) <= level for d, p in zip(dragons, self.players)) / len(self.players)
            shares = [*(self.share(s, until=level) for s in sorts), self.share(*sorts, until=level), both]
            lines.append(f"{level:>7}" + "".join(f"{100 * s:>10.1f}" for s in shares))
        eggs = Counter(p.egg for p in self.players if p.egg)
        lines += ["", "eggs: " + (", ".join(f"{e} {n}" for e, n in eggs.most_common()) or "none"),
                  "", "the usual player with each, less the usual one of all (traits and motives that differ most):"]
        for sort in sorts:
            group = [p.persona for p in self.players if sort in p.got]
            if group:
                off = {t: sum(getattr(p, t) for p in group) / len(group)
                       - sum(getattr(p.persona, t) for p in self.players) / len(self.players) for t in (*TRAITS, *MOTIVES)}
                most = sorted(off.items(), key=lambda o: -abs(o[1]))[:5]
                lines.append(f"{sort:>10} {len(group):4}: " + ", ".join(f"{t} {v:+.2f}" for t, v in most))
        return "\n".join(lines)


__all__ = ["PetWorld"]
