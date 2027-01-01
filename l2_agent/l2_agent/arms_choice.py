"""
Which weapon a character takes when it may have one of several for nothing: the shadow weapons of the class change
(:class:`~.shadow.ShadowArms`) and those of the Adventurers' Guild (:class:`~.guild_arms.GuildArms`).
"""

from __future__ import annotations

from l2_client.tools.data import skill_data

from .equipment import ARROWS_BUY, SOULSHOTS, SPIRITSHOTS, shots_left
from .gear import ARROWS, _strength, grade_of, plus_of
from .regions import BOW, ONE_HANDED, TWO_HANDED, weapon_kind

#: a blow or a spell with a shot does twice what it does without
SHOT = 2.0


class ArmsChoice:
    """Chooses among weapons for one character, by its class, its skills and what it has of its own."""

    def __init__(self, session, equipment):
        self.session = session
        self.equipment = equipment

    def best(self, item_ids, gain: float = 1.0) -> int | None:
        """
        The one of ``item_ids`` it takes, ``None``: none is for its class, or its own hits as hard. Its skills come first,
        then the strength, then the kind it is used to. ``gain``: how many times as hard as its own it has to hit.
        """
        k, mage = self.session.knowledge, self.equipment.gear.mage
        kinds, best = self._kinds(), None
        reserve = self.equipment.own.reserve()
        used_to = k.item(reserve["item_id"]) if reserve is not None else None
        for item_id in item_ids:
            row = k.item(item_id)
            if row is None or not self._for_class(row, kinds) or not self._may_shoot(row):
                continue
            same = used_to is not None and used_to["weapon_type"] == row["weapon_type"]
            rank = (self._skills(row), _strength(row, mage), same)
            if best is None or rank > best[0]:
                best = rank, item_id, row
        if best is None or self._hits(best[2]) <= gain * (self._hits(used_to, plus_of(reserve)) if used_to is not None else 0.0):
            return None
        return best[1]

    def usable(self, row) -> bool:
        """Whether its class and its level fight with the weapon."""
        return row["type"] == "Weapon" and self.equipment.gear.allowed(row) and self._for_class(row, self._kinds())

    def arrows(self, item_id: int) -> bool:
        """Buys the first arrows for the weapon if it is a bow; ``False``: there are none, it would be of no use."""
        row = self.session.knowledge.item(item_id)
        if weapon_kind(row) != BOW:
            return True
        arrows = ARROWS[grade_of(row)]
        if not self.session.item_count(arrows):
            self.equipment.stock({arrows: ARROWS_BUY})
        return bool(self.session.item_count(arrows))

    def _kinds(self) -> tuple[str, ...]:
        """The kinds of weapon its class fights with; who wears a shield keeps the hand for it."""
        own = self.equipment.own
        kinds = (own.favourite,) if own.favourite else own.own_weapons()
        k = self.session.knowledge
        shield = any(i.get("equipped") and (row := k.item(i["item_id"])) is not None and row["bodypart"] == "lhand" and row["type"] == "Armor"
                     for i in self.session.char.items)
        return tuple(kind for kind in kinds if kind != TWO_HANDED or not shield or ONE_HANDED not in kinds)

    def _for_class(self, row, kinds: tuple[str, ...]) -> bool:
        return bool(row["is_magic_weapon"]) if self.equipment.gear.mage else weapon_kind(row) in kinds

    def _may_shoot(self, row) -> bool:
        """Whether there are arrows for the bow: in the bag, or a merchant of the area has them."""
        arrows = ARROWS[grade_of(row)]
        return weapon_kind(row) != BOW or bool(self.session.item_count(arrows)) or self.equipment.has_merchant(arrows)

    def _skills(self, row) -> int:
        """How many of its skills work with the weapon."""
        shield = row["bodypart"] == "rhand"
        return sum(skill_data.usable_with(int(sk["id"]), row["weapon_type"], "", shield) for sk in self.session.char.skills)

    def _hits(self, row, plus: int = 0) -> float:
        """How hard it hits with the weapon and the shots it has for it."""
        mage = self.equipment.gear.mage
        shots = shots_left(self.session, (SPIRITSHOTS if mage else SOULSHOTS)[grade_of(row)])
        return self.equipment.gear.strength(row, plus) * (SHOT if shots >= 100 else 1.0)
