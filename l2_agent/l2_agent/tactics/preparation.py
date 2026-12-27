"""
What a party does before a fight so that it need not do it in one: the dances and songs of who knows them, the cubics,
the servitor.

The dancer begins when the one in front is about to go for the next monster; that one waits a moment for the first round
(:meth:`Preparation.ready`), unless the dances are on already or the wait came to nothing before. An attack ends all of
it at once. In a fight a dance is only renewed, when the fight outlasts it and nobody is in danger.
"""

from __future__ import annotations

import logging

from l2_client import packets

from .. import buffsets
from ..roles import DANCE, SONG, heals, learns

log = logging.getLogger(__name__)

#: a dance is danced again this long before it ends, with a fighter of the party this close (they reach 1000, in a clear
#: line only); a cast not seen starting this long after it was asked for is asked for again
DANCE_AGAIN_S, DANCE_REACH, DANCE_START_S = 10.0, 600.0, 1.5
#: before a fight a dance with less than this left is danced again: a fight is about as long
FIGHT_LASTS_S = 25.0
#: a dance in a fight is worth it when the fight outlasts the old one by this
OUTLASTS_S = 8.0
#: a dance costs this much and half of it more for each one already on the dancer (CreatureStat.getMpConsume)
DANCE_MP, DANCE_MP_MORE = 60.0, 30.0
MANA_POTION, MANA_POTION_EVERY_S = 728, 15.0
#: the one in front waits this long for the first round; after so many waits for nothing not for this long
WAITS_S, IN_VAIN, NOT_AGAIN_S = 10.0, 2, 600.0


class Preparation:
    """The preparations of one character's party play."""

    def __init__(self, play, cubics, servitor=None):
        self.play = play
        self.servitor = servitor
        self.cubics = cubics
        #: dance -> when it was last seen to start, the one asked for and when, the last mana potion
        self.danced_at: dict[int, float] = {}
        self._asked: tuple[int, float] = (0, 0.0)
        self._mana_at = 0.0
        #: the one in front: since when it waits for the dancer; waits in a row that came to nothing; no more until then
        self._waits_since = 0.0
        self._in_vain = 0
        self._not_before = 0.0
        #: the list of effects as last seen and when it came
        self._buffs: tuple[list, float] = ([], 0.0)

    # -- the one in front -------------------------------------------------------------------------------------------

    def _dancer(self) -> dict | None:
        """A member beside us that dances or sings, with the MP for it, and is on its feet."""
        play, s = self.play, self.play.session
        for oid, m in play.members().items():
            at = play.where(oid)
            if (learns(m.get("class_id"), DANCE, m.get("level")) or learns(m.get("class_id"), SONG, m.get("level"))) \
                    and m.get("cur_hp", 1) > 0 and at is not None and s.distance(at[0], at[1]) <= DANCE_REACH \
                    and m.get("cur_mp", DANCE_MP) >= DANCE_MP and oid not in s.players_sitting:
                return m
        return None

    def _on(self, now: float) -> bool:
        """Whether a dance or a song is on us and will be for a fight."""
        buffs = getattr(self.play.session.char, "buffs", None) or []
        if buffs is not self._buffs[0]:
            self._buffs = (buffs, now)  # the seconds left are those of the packet the list came with
        passed = now - self._buffs[1]
        return any((b.get("duration") or buffsets.PARTY_LASTS_S) - passed > DANCE_AGAIN_S for b in buffs
                   if b.get("skill_id") in buffsets.DANCES | buffsets.SONGS)

    def ready(self, now: float) -> bool:
        """
        Whether the one in front may go for the next monster: not before it has called its own servitor, nor while the
        first round of dances is being danced.
        """
        if self.servitor is not None and not self.servitor.ready(now):
            return False
        if not self.play.tuning["dances"] or now < self._not_before or self._dancer() is None:
            self._waits_since = 0.0
            return True
        if self._on(now):
            self._waits_since, self._in_vain = 0.0, 0
            return True
        self._waits_since = self._waits_since or now
        if now - self._waits_since < WAITS_S:
            return False
        self._waits_since = 0.0
        self._in_vain += 1
        if self._in_vain >= IN_VAIN:  # it dances when it likes: do not stand before each pull
            self._in_vain, self._not_before = 0, now + NOT_AGAIN_S
        else:
            self._not_before = now + FIGHT_LASTS_S
        return True

    # -- the one who dances -----------------------------------------------------------------------------------------

    def soon(self, now: float) -> bool:
        """A pull is about to come: the one in front is up and well, and there is something to pull."""
        play, s = self.play, self.play.session
        front = play.member_id(play.leader) if play.way == "follow" else None
        m = play.members().get(front)
        at = play.where(front)
        if any(x.get("max_hp") and x.get("cur_hp", 1) <= 0 for x in play.members().values()):
            return False  # somebody is to be raised first
        if m is None or at is None or s.distance(at[0], at[1]) > DANCE_REACH or front in s.players_sitting \
                or m.get("max_hp") and m.get("cur_hp", 1) / m["max_hp"] < 0.75:
            return False
        rooms = play.rooms if play.in_rooms else None
        if rooms is None:
            return bool(play.room_monsters(now))
        room = rooms.map.room_of(*at[:2])
        return room is not None and any(rooms.map.room_of(e["x"], e["y"]) == room and s.noticed(o, now)
                                        for o, e in rooms.monsters().items())

    def tick(self, now: float, fighting: bool, calm: bool) -> str:
        """What the character is at now ("": nothing); a step of the play waits for it."""
        if self.servitor is not None:
            self.servitor.say = self.play.say if self.play.members() else None
            if self.servitor.tick(now, calm=calm):
                return "calls its servitor"
        if self.cubics.tick(now, calm=calm):
            return "summons a cubic"
        s = self.play.session
        if s.world.sitting or not (fighting or calm and self.soon(now)):
            return ""
        return "dances" if self.dance(now, fighting) else ""

    def dance(self, now: float, fighting: bool) -> bool:
        """
        Keep on the party near it those of :data:`buffsets.BATTLE` that serve its members, each again before it ends.
        ``True`` while this tick is the dance's.
        """
        play, s = self.play, self.play.session
        world, char = s.world, s.char
        if not play.tuning["dances"] or world.sitting:
            return False
        known = [b for b in buffsets.BATTLE if play._knows(b[0])]
        if not known or known[0][0] in buffsets.DANCES and not play._duals():
            return False
        asked, at = self._asked
        if asked:
            if world.cast_until > at:  # it started
                self.danced_at[asked] = at
                self._asked = (0, 0.0)
                log.info("Dances %d (%d MP left)", asked, char.cur_mp)
                s.journal.write({"kind": "dance", "status": "note", "skill": asked, "mp": char.cur_mp, "fight": fighting})
            elif now - at < DANCE_START_S:
                return True
            else:
                self._asked = (0, 0.0)
        if now < world.cast_until:
            return any(t > now - 5.0 for t in self.danced_at.values())
        lasts = play.fight.lasts(now) if fighting else FIGHT_LASTS_S
        if fighting and play.fight.in_danger():
            return False
        # with none of those who fight near (the tank went for the next one) a dance would be for itself alone
        mates = [(o, m) for o, m in play.members().items() if m.get("cur_hp", 1) > 0 and not heals(m)]
        audience = {"mystic" if m.get("class_id") in buffsets.MYSTIC_CLASSES else "fighter" for o, m in mates
                    if (p := play.where(o)) is not None and s.distance(p[0], p[1]) <= DANCE_REACH}
        if mates and not audience:
            return False
        audience.add("")
        if not mates:  # alone, or with a healer: for itself
            audience.add("fighter")
        on = {b.get("skill_id") for b in getattr(char, "buffs", None) or []}
        mp = char.cur_mp / char.max_mp if char.max_mp else 1.0
        cost = DANCE_MP + DANCE_MP_MORE * len(on & (buffsets.DANCES | buffsets.SONGS))
        for dance, share, whom in known:
            if whom not in audience:
                continue
            if dance == buffsets.DANCE_OF_LIGHT and fighting and not play._undead_target():
                continue
            left = self.danced_at.get(dance, 0.0) + buffsets.PARTY_LASTS_S - now if dance in on else 0.0
            if left > (DANCE_AGAIN_S if fighting else FIGHT_LASTS_S) or fighting and lasts < left + OUTLASTS_S \
                    or s.encoder._cooldown_until.get(dance, 0.0) > now:
                continue
            if dance == buffsets.DANCE_OF_LIGHT and not fighting:
                continue  # against the undead only: what comes next is not known yet
            if mp < share or char.cur_mp < cost:
                break  # the first ones matter most: the MP is saved for them
            s.send(packets.build_use_skill(dance))
            self._asked = (dance, now)
            return True
        if mp < play.tuning["dancer_mp_potion"] and now - self._mana_at > MANA_POTION_EVERY_S:
            self._mana_at = now
            play._use(MANA_POTION)
        return False
