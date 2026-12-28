"""
The player at the computer: one persona and one mood over all of its characters, each on an account of its own. The
agent decides which character it plays now, when it takes a break and when it changes to another one; what a character
does is :class:`character.Character`'s. One character is in the game at a time. A crafter's player may give a session to
the healer it raises for the crafter (:mod:`l2_agent.craft.healer_wish`).
"""

from __future__ import annotations

import json
import logging
import random
import time
from pathlib import Path

from .aims import PlayerPlan
from .character import Character
from .config import STATE_DIR, CharacterConfig
from .craft.handover import Handover
from .craft.healer_wish import HealerWish
from .craft.mana import ManaNeed, RechargePlay
from .craft.smith_wish import SmithWish
from .geomap import GeoMap
from .knowledge import DATA_DIR
from .persona import Mood, Persona
from .pilot import Pilot
from .session import SessionConfig
from .travel import Frozen
from .window import Window

log = logging.getLogger(__name__)

GEODATA = DATA_DIR / "l2jc6_geodata.parquet"
#: the wish for a break (0-1) from which on it is taken, and how much that varies
BREAK_AT, BREAK_NOISE = 0.6, 0.1
#: a character is played at least this long before the player thinks of another one
SWITCH_AFTER_S = 1200.0
#: boredom or tilt from which on the player would rather play another character, and how likely it then does per round
SWITCH_AT, SWITCH_CHANCE = 0.7, 0.5
#: the server keeps a character for a while after it left in a fight
LEAVE_S = 5.0
#: ... and before the same character enters again
AGAIN_S = 20.0


class Agent:
    """Plays its characters, one at a time."""

    def __init__(self, name: str, logins: list[SessionConfig], cfg: CharacterConfig | None = None,
                 state_dir: Path = STATE_DIR, pilot=None, geomap: GeoMap | None = None, healer: bool = False,
                 smith: bool = False):
        self.name = name
        #: the windows beside the main character (``l2_agent.pilot.Pilot``), served from its pump
        self.pilot = pilot
        self.persona = Persona.load(state_dir / "persona" / f"{name}.json", name)
        self.mood = Mood(self.persona)
        self.rng = random.Random(f"{name}/{time.time()}")
        #: a crafter's own healer (``healer``: it may raise one): the character of some sessions until it can recharge,
        #: a window beside the crafter from then on
        self.wish = HealerWish(logins[0], self.persona, state_dir, self.rng) if healer else None
        #: a second dwarf (``smith``: it may raise one), which has some of the sessions
        self.smith = SmithWish(logins[0], self.persona, state_dir, self.rng) if smith else None
        twink = next((w for w in (self.wish, self.smith) if w is not None and w.plays()), None)
        #: the player's dwarves, who work for one another
        self.dwarves = {}
        if self.smith is not None and self.smith.due():
            self.dwarves = {login.account: login for login in (logins[0], self.smith.login())}
        beside = twink is None and self.wish is not None and self.wish.grown()
        if self.pilot is None and (beside or self.dwarves):
            windows = [Window(self.wish.login(), pilot=logins[0].account, state_dir=state_dir)] if beside else []
            self.pilot = pilot = Pilot(windows, role=RechargePlay, geo=GeoMap() if GEODATA.exists() else None)
        if geomap is None:  # one map for the process: the pilot's windows search on it too (pilot.geo)
            geomap = pilot.geo if pilot is not None and pilot.geo is not None else (GeoMap() if GEODATA.exists() else None)
        self.plan = None
        if (cfg or CharacterConfig()).aims:
            self.plan = PlayerPlan.load(state_dir / "aims" / f"{name}.json", self.persona, name, self.rng)
            log.info("Aims of %s: %s", name, ", ".join(f"{w.aim} {w.weight:.2f}" for w in self.plan.aims.wanted))
        self.characters = [Character(login, self.persona, self.mood, geomap, cfg, agent=name, plan=self.plan)
                           for login in logins]
        if twink is not None:
            log.info("%s plays %s this time", name, twink.account)
            self.characters = [Character(twink.login(), self.persona, self.mood, geomap,
                                         twink.cfg(cfg or CharacterConfig()), agent=name, plan=self.plan)]
        self.playing: Character | None = None
        self._since = 0.0
        log.info("Persona of %s: %s", name, json.dumps({**self.persona.traits, **self.persona.motives}))

    def run(self, max_minutes: float = 0.0) -> None:
        """Play until every character has reached its goal or the time is over."""
        end = time.time() + max_minutes * 60 if max_minutes else float("inf")
        over = False  # the session ended as planned: the character may leave an offline store
        try:
            self._play(self.characters[0])
            while time.time() < end:
                try:
                    goes_on = self.playing.play_round()
                except Frozen as e:
                    log.warning("The server ignores the character (%s): a new login", e)
                    self._log_in_again()
                    continue
                if not goes_on:
                    left = self._others()
                    if not left:
                        over = True
                        self._to_the_crafter()
                        return
                    self._play(self.rng.choice(left))
                elif self.playing.traveller.frozen:
                    log.warning("Nothing moves %s: out of the game and in again", self.playing.account)
                    self._play(self.playing)
                elif self.characters[0].cfg.mind:
                    continue  # breaks and other characters are the mind's to decide
                elif self._wants_another():
                    self._play(self.rng.choice(self._others()))
                elif self._wants_break():
                    self._take_break()
            over = True
        finally:
            if self.playing is not None:
                self.playing.log_out(offline=over)
            if self.pilot is not None:
                self.pilot.leave_all()

    def _play(self, character: Character) -> None:
        """Leave the game with the character played so far and enter it with ``character``."""
        if self.playing is not None:
            log.info("%s changes from %s to %s", self.name, self.playing.account, character.account)
            self.playing.log_out(offline=character is not self.playing)
            self.mood.boredom *= 0.4  # something else to look at
            time.sleep(LEAVE_S)
        self.playing, self._since = character, time.time()
        character.log_in()
        if self.pilot is not None:
            from .buffrun import BuffRun  # noqa: PLC0415
            from .escort import Escort  # noqa: PLC0415

            self.pilot.attach(character.session)
            escort = Escort(character, self.pilot, self.rng)
            character.traveller.observer = escort
            character.equipment.scrolls_for_windows = escort.scrolls_wanted
            character.hunt_check.escort = escort
            buff_run = BuffRun(character, self.pilot, self.rng, escort)
            character.hunter.between = buff_run.between
            if character.cfg.market:
                character.workshop.tell_mana = self._mana_wanted
                if self.dwarves and character.market.craft is not None:
                    character.handover = Handover(character, character.market.craft.circle, self.pilot, self.dwarves)
            if character.clan_desk is not None:
                character.clan_desk.windows = self.pilot.clanless
            if character.mind is not None:
                character.mind.companions = self.pilot.companions
                character.mind.buff_run = buff_run  # in a party play as well

    def _log_in_again(self) -> None:
        character = self.playing
        character.log_out()
        time.sleep(AGAIN_S)
        character.log_in()

    def _mana_wanted(self, mp: float) -> None:
        self.pilot.mana = ManaNeed(mp) if mp > 0.0 else None

    def _to_the_crafter(self) -> None:
        """The healer is raised: it goes to the crafter, whose window beside it is from the next session on."""
        if self.wish is None or self.playing is None or self.playing.account != self.wish.account:
            return
        spot = self.wish.meeting()
        if spot is not None and not self.playing.traveller.reach(spot):
            log.warning("The healer did not get to the crafter at %s", spot)

    def _others(self) -> list[Character]:
        return [c for c in self.characters if c is not self.playing and not c.done]

    def _wants_another(self) -> bool:
        if not self._others() or time.time() - self._since < SWITCH_AFTER_S or self.playing.in_fight:
            return False
        return max(self.mood.boredom, self.mood.tilt) > SWITCH_AT and self.rng.random() < SWITCH_CHANCE

    def _wants_break(self) -> bool:
        mood = self.mood
        if mood.break_due <= 0.8 or self.playing.in_fight:
            return False
        wish = 0.5 * mood.break_due + 0.2 * mood.fatigue + 0.2 * mood.tilt
        return wish > self.rng.gauss(BREAK_AT, BREAK_NOISE)

    def _take_break(self) -> None:
        away = self.persona.break_min * 60.0 * self.rng.uniform(0.5, 1.6)
        log.info("A break of %.0f s", away)
        self.playing.pause(away)
        self.mood.break_at = time.time()
