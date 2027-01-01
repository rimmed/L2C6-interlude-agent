"""
The player at the computer: one persona and one mood over all of its characters, each on an account of its own. The
agent decides which character it plays now, when it takes a break and when it changes to another one; what a character
does is :class:`character.Character`'s. One character is in the game at a time. What it lacks may make the player raise
another character, which has some of the sessions (:mod:`l2_agent.roster`).
"""

from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import replace
from pathlib import Path

from .aims import PlayerPlan
from .character import Character
from .config import STATE_DIR, CharacterConfig
from .craft import CraftCircle
from .craft.mana import ManaNeed
from .craft.recipes import Recipe
from .geomap import GeoMap
from .knowledge import DATA_DIR, Point
from .persona import Mood, Persona
from .pilot import Pilot
from .roster import MEMBERS, NeedBook, RemedyChoice, Roster, SessionChoice
from .roster.helper import HelperPlay
from .roster.supply import Supply
from .session import SessionConfig
from .store import AgentStore, Record, open_store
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
                 state_dir: Path = STATE_DIR, pilot=None, geomap: GeoMap | None = None):
        self.name = name
        #: the windows beside the main character (``l2_agent.pilot.Pilot``), served from its pump
        self.pilot = pilot
        self.store = AgentStore(open_store(state_dir, name), name)
        self.persona = Persona.load(self.store.persona, name)
        self.mood = Mood(self.persona)
        self.rng = random.Random(f"{name}/{time.time()}")
        cfg = cfg or CharacterConfig()
        self.plan = None
        if cfg.aims:
            self.plan = PlayerPlan.load(self.store.aims, self.persona, name, self.rng)
            log.info("Aims of %s: %s", name, ", ".join(f"{w.aim} {w.weight:.2f}" for w in self.plan.aims.wanted))
        #: the account the mind and the supervisor know the player by
        self.home = logins[0].account
        #: what it lacks and the characters it has; ``None``: they are set from outside, or it goes for its second class
        self.needs: NeedBook | None = None
        self.roster: Roster | None = None
        plays, beside = logins[0].account, []
        if len(logins) == 1 and pilot is None and cfg.market and not cfg.second_class and not cfg.goal_level:
            plays, beside = self._who_plays(logins[0])
            logins = [self.roster.login(plays)]
            if beside or self.roster.others:
                self.pilot = pilot = Pilot([Window(self.roster.login(a), pilot=plays, state_dir=state_dir) for a in beside],
                                           role=HelperPlay, geo=GeoMap() if GEODATA.exists() else None)
        if geomap is None:  # one map for the process: the pilot's windows search on it too (pilot.geo)
            geomap = pilot.geo if pilot is not None and pilot.geo is not None else (GeoMap() if GEODATA.exists() else None)
        main = self.roster.main if self.roster is not None else ""
        self.characters = [Character(login, self.persona, self.mood, geomap, self._cfg_of(cfg, login.account), agent=name,
                                     plan=self.plan, needs=self.needs if login.account == main else None, home=self.home)
                           for login in logins]
        self.playing: Character | None = None
        self._since = 0.0
        self._played_h = 0.0
        log.info("Persona of %s: %s", name, json.dumps({**self.persona.traits, **self.persona.motives}))

    # -- which character -------------------------------------------------------------------------------------------------

    def _who_plays(self, first: SessionConfig) -> tuple[str, list[str]]:
        """
        The player sits down: what it lacks, what it does about it, whether that takes one more character. The account it
        plays this time, and those in a window beside it.
        """
        self.needs = NeedBook.load(self.store.needs)
        self.roster = Roster(self.name, self.persona, first, self.store.store)
        self.roster.look()
        choice, knows = RemedyChoice(self.persona, self.needs), _knows_any(self.store.crafters)
        leaning = self.plan.wants_twink() if self.plan is not None else ""
        self.roster.reconsider(lambda then: choice.character(then, leaning), knows)
        now = self.roster.situation(knows)
        remedies = choice.decide(now)
        # a new evening only: who comes back after a crash or a restart has thought about it already
        wanted = choice.makes(now, self.rng, leaning) \
            if self.roster.raising is None and not self.needs.session else None
        if wanted is not None:
            self.roster.add(wanted)
        self.needs.save()
        sessions = SessionChoice(self.roster, self.needs, self.rng)
        plays = sessions.plays()
        beside = sessions.beside(plays)
        log.info("%s lacks %s; does %s; plays %s%s", self.name,
                 ", ".join(f"{n.kind} {n.loss:.1f} h of 10 ({n.sessions})" for n in self.needs.needs()) or "nothing",
                 ", ".join(f"{k}: {r}" for k, r in remedies.items()) or "nothing about it", plays,
                 f", beside it {', '.join(beside)}" if beside else "")
        return plays, beside

    def _cfg_of(self, cfg: CharacterConfig, account: str) -> CharacterConfig:
        """Without a mind a character still being raised is over for today at its level."""
        member = self.roster.member(account) if self.roster is not None else None
        return replace(cfg, goal_level=member.goal) if member is not None and member.raising and not cfg.mind else cfg

    def _session_over(self) -> None:
        """What came of the session, for the next one."""
        if self.roster is None or not self._played_h:
            return
        self.needs.end_session()
        self.needs.save()
        self.roster.played(self.characters[0].account, self._played_h)

    def run(self, max_minutes: float = 0.0) -> None:
        """Play until every character has reached its goal or the time is over."""
        end = time.time() + max_minutes * 60 if max_minutes else float("inf")
        over = False  # the session ended as planned: the character may leave an offline store
        began = time.time()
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
            try:
                if over:
                    self._to_the_main_one()
                if self.playing is not None:
                    self.playing.log_out(offline=over)
            finally:  # whatever went wrong on the way out, the session counts
                self._played_h = (time.time() - began) / 3600.0
                self._session_over()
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
                if self.roster is not None and self.roster.others:
                    character.handover = self._supply(character)
            if character.clan_desk is not None:
                character.clan_desk.windows = self.pilot.clanless
            if character.mind is not None:
                character.mind.companions = self.pilot.companions
                character.mind.buff_run = buff_run  # in a party play as well

    def _log_in_again(self) -> None:
        character = self.playing
        if self.pilot is not None:  # its windows have to get to know the new session
            self._play(character)
            return
        character.log_out()
        time.sleep(AGAIN_S)
        character.log_in()

    def _mana_wanted(self, mp: float) -> None:
        self.pilot.mana = ManaNeed(mp) if mp > 0.0 else None

    def _supply(self, character: Character) -> Supply:
        """What it has for the player's other characters."""
        craft, s = character.market.craft, character.session
        circle = craft.circle if craft is not None else CraftCircle(
            character.account, self.store.circle,
            lambda ids: [Recipe.of(r) for r in s.knowledge.recipes(ids=ids)])
        accounts = [self.roster.main, *self.roster.others]
        # who has not been in the game yet has told the circle nothing: nothing is brought there
        return Supply(character, circle, self.pilot, {a: self.roster.login(a) for a in accounts})

    def _to_the_main_one(self) -> None:
        """A helper that is raised goes to where the main character left the game: from now on it is a window beside it."""
        if self.roster is None or self.playing is None or self.playing.session is None or self.playing.left_offline:
            return
        member = self.roster.member(self.playing.account)
        if member is None or not MEMBERS[member.kind].window or self.playing.session.char.level < member.goal:
            return
        spot = self.roster.status(self.roster.main).get("position")
        if spot and not self.playing.traveller.reach(Point(*(int(v) for v in spot))):
            log.warning("%s did not get to the main character at %s", member.account, spot)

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


def _knows_any(crafters: Record) -> bool:
    """The player knows a crafter (``market.crafters``)."""
    try:
        return bool(crafters.load())
    except (OSError, ValueError):
        return False
