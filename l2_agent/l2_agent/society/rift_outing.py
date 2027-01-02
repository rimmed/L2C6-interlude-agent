"""
A party for the Dimensional Rift (:class:`RiftOuting`), gathered by the agents themselves. What the player thinks of it comes
with its status (``rift``, :class:`..rift.wish.RiftWish`), with how the trip goes; here it is agreed on with the others, in the
chat alone:

    a wish, the fragments -> "збираю паті в Dimensional Rift" -> "маєш 18 фрагментів?" -> all ready -> the waiting room
        -> the trip (:class:`..rift.play.RiftPlay`) -> "ще раз?" -> home -> goodbye

From five people on, with a tank and a healer; a spoiler is looked for first among who hits, and the drop and the spoil go to
everybody by chance (:attr:`~.outing.Outing.loot`). Without a spoiler they go as well.
"""

from __future__ import annotations

import logging
import random
import re
from dataclasses import replace

from .ads import GATHERS, Ad
from .outing import ALONE, GATHERING, PLAYING, SEEKING, Outing, Requirement
from .party_contract import ROLE_WORDS

log = logging.getLogger(__name__)

PLACE = "Dimensional Rift"
#: the parts of the Rift as the game names them, by number: in an ad they tell which one is meant
TIERS = ("recruit", "soldier", "officer", "captain", "commander", "hero")
#: a party of so many goes, at the most, and the sizes its leader has in mind
LEAST, MOST, SIZES = 5, 9, (6, 7, 8, 9)
#: a player goes along from this wish on, gathers a party itself the more its wish is over that
JOINS_FROM, GATHERS_FROM = 0.45, 0.5
#: who could gather thinks about it so often, who looks for company for it reads the ads so often
WEIGH_S, READS_S = 900.0, 45.0
#: who gathers and is still alone after so long asks another one who does
GIVES_WAY_S = 240.0
#: from a hunting party to the Rift: not before so long with it, and with this wish
TEMPTED_AFTER_S, TEMPTED_FROM = 1800.0, 0.55
#: ... a tank or healer that a party for the Rift calls for goes sooner, and leaves even a party of its own of so many.
#: 2027-01-02: of 18 players all the healers and one of two tanks hunted, and three parties for the Rift waited for them
NEEDED_AFTER_S, LEAVES_OWN = 600.0, 3
#: a party that is strong enough waits for more so long; one that is not, or lacks a tank or healer, gives up after so long
WAITS_S, GIVES_UP_S = 600.0, 1800.0
#: the spoiler is asked for so long, then whoever hits is as good
SPOILER_S = 900.0
#: "random with spoil" in the invitation (:data:`.party_contract.LOOT`)
LOOT = 2
#: the way to the waiting room is tried so often; a status younger than this after it may still show the town
WAYS, SETTLES_S = 3, 6.0
#: once more: so many trips at the most, the answers are waited for so long, the leader's word a little longer
TRIPS, ANSWERS_S, WORD_S = 4, 40.0, 100.0

RIFT = re.compile(r"\b(rift\w*|р[иі]фт\w*|фрагмент\w*)", re.I)
ASKS_FRAGMENTS = re.compile(r"фрагмент.*\?", re.I)
HAS = re.compile(r"\b(фрагменти|фраги) є\b", re.I)
NO = re.compile(r"\b(ні|нє|нема\w*|мало|бракує|не вистач\w*|закінчил\w*|сорі)\b", re.I)
YES = re.compile(r"^\s*\+|\b(так|да|є|маю|ага|угу|вистачить|вистачає)\b", re.I)
AGAIN = re.compile(r"\bще раз\b.*\?", re.I)
ENTERS = re.compile(r"\b(заходимо|ідемо|йдемо) ще раз\b", re.I)
HOME = re.compile(r"\b(додому|на сьогодні досить)\b", re.I)

WORDS: dict[str, tuple[str, ...]] = {
    "ad": ("збираю паті в {place} ({name}) {low}-{high}, треба {roles}, вхід {need} фрагментів",
           "LFM {roles} {low}-{high}, {place} ({name}), по {need} фрагментів",
           "набираю паті {low}-{high} в {place} ({name}), потрібен {roles}, фрагменти свої"),
    "ask": ("візьмеш у паті в рифт? {level} {role}, фрагменти є", "привіт, візьмеш? {role} {level}, хочу в паті в рифт, фрагменти є"),
    "offer": ("го в паті? я {level} {role}, збираю в {place} ({name}), треба {need} фрагментів",
              "привіт, ходи в паті, йдемо в {place} ({name}), по {need} фрагментів. я {role} {level}"),
    "question": ("маєш {need} фрагментів на рифт?", "в рифт треба {need} фрагментів, є стільки?", "а фрагменти є? в рифт по {need}"),
    "refusal": ("сорі, без фрагментів не пустять", "тоді ніяк, треба {need} фрагментів, сорі", "сорі, треба {need} на кожного"),
    "has": ("так, маю {have}", "є, в мене {have}", "+, {have} є"),
    "has_not": ("ні, маю лише {have}", "нема стільки, тільки {have}", "сорі, в мене {have}"),
    "goes_not": ("ні, я в рифт не ходжу", "сорі, не маю фрагментів"),
    "loot": ("лут і спойл рандомом на всіх", "все, що впаде, і спойл рандомом", "розподіл рандом зі спойлом, щоб чесно"),
    "again": ("ще раз? в кого є по {need} фрагментів?", "може ще раз? фрагменти в усіх є?"),
    "enters": ("всі мають, заходимо ще раз", "ок, заходимо ще раз"),
    "ends": ("все, на сьогодні досить, йдемо додому", "фрагментів не в усіх, тоді додому"),
    "farewell": ("піду в рифт, дяк за паті! бб", "мене в рифт кличуть, дяк всім, бб"),
    "done": ("гарно сходили, дяк всім! бб", "дякую за рифт, бб", "гг, дяк за паті, бб"),
    "failed": ("ну, не цього разу. дяк всім, бб", "не вийшло сьогодні, бб"),
}


def tier_in(text: str) -> int:
    """The part of the Rift a line names, 0: none."""
    return next((i for i, name in enumerate(TIERS, 1) if name in text.lower()), 0)


def number_before(text: str) -> int | None:
    """"треба 18 фрагментів", "по 18": how many are asked for."""
    found = re.search(r"(\d+)\s*(?:на рифт\s*)?фрагмент", text, re.I) or re.search(r"\bпо (\d+)", text, re.I)
    return int(found[1]) if found else None


class RiftOuting(Outing):
    """One tier of the Rift, once or a few times, and home."""

    kind = "rift"
    strangers, merges, roams, own_end = True, True, False, True
    way_s, most, united, waits_s, loot = 1800.0, MOST, MOST, 2100.0, LOOT

    def __init__(self, finder):
        super().__init__(finder)
        self.rng: random.Random = finder.rng
        #: leader -> until when its word that it gathers for the Rift counts
        self.goals: dict[str, float] = {}
        self._weigh_at = self._read_at = 0.0
        self._reset()
        #: whose party ours becomes a part of
        self.over_to = ""
        #: the trip (its beginning) whose end has been dealt with
        self.ended_trip = 0.0

    def _reset(self) -> None:
        #: why it is over, "": it is not
        self.over = ""
        #: ways tried, when the last one ended; trips made
        self.ways, self.arrived_at, self.trips = 0, 0.0, 0
        #: after a trip: until when the next one is talked about, who has said that it can, whether somebody cannot
        self.talks_until, self.ready, self.short = 0.0, set(), False
        self.told_loot = self.homeward = False

    # -- what the player thinks of it -----------------------------------------------------------------------------------------

    @property
    def rift(self) -> dict:
        return self.status.get("rift") or {}

    @property
    def wish(self) -> float:
        return float(self.rift.get("wish") or 0.0)

    @property
    def need(self) -> int:
        return int(self.rift.get("need") or 0)

    @property
    def can_pay(self) -> bool:
        return bool(self.need) and int(self.rift.get("have") or 0) >= self.need

    def _free(self) -> bool:
        """It has the price, the priests let it go, and nothing else calls: its class, its clan, the end of the evening."""
        f, s = self.finder, self.status
        return self.can_pay and bool(self.rift.get("open")) and not f.leaving and not f.clan_waits and not s.get("class_quest") \
            and not s.get("dead")

    def _say(self, key: str, **words) -> str:
        r = self.rift
        words = {"place": PLACE, "name": r.get("name") or "", "need": r.get("need") or 0, "have": r.get("have") or 0,
                 "level": self.finder._level, "role": ROLE_WORDS.get(self.finder._role, self.finder._role), **words}
        return self.rng.choice(WORDS[key]).format(**words)

    def _party(self, key: str) -> None:
        from .party_finder import Say  # noqa: PLC0415 (it imports this module)

        self.finder._out.append(Say("party", self._say(key), exact=True))

    # -- before it begins ---------------------------------------------------------------------------------------------------

    def begins(self, now: float) -> bool:
        f = self.finder
        if f.state not in (ALONE, SEEKING) or f.talk is not None or f.expected[0] or f.promised or f.trip is not None or not self._free():
            return False
        gathers = f.organizes and f.outing is self
        if f.organizes and not gathers:
            return False
        if now >= self._read_at and (not gathers or now - f.since > GIVES_WAY_S):  # two who gather alone: one comes over
            self._read_at = now + READS_S * self.rng.uniform(0.7, 1.3)
            if ads := self._ads(now):
                if not gathers:
                    f.state, f.since, f._waits_until = SEEKING, now, now + WEIGH_S
                f._ask_leader(now, ads)
                return True
        if gathers or now < self._weigh_at:
            return False
        first, self._weigh_at = not self._weigh_at, now + WEIGH_S * self.rng.uniform(0.7, 1.3)
        if first:
            self._weigh_at = now + WEIGH_S * self.rng.random()  # not all at once after a start
            return False
        if any(ad.goal == f"rift:{self.rift['tier']}" for ad in f.ads.recent(GATHERS, now)):
            return False  # somebody does already
        leads = 0.3 + 0.5 * f.trait("extraversion") + 0.3 * f.trait("teamplay")
        if self.rng.random() < max(self.wish - GATHERS_FROM, 0.0) * 1.5 * leads:
            self._sets_out(now)
        return False

    def _ads(self, now: float) -> list[Ad]:
        """Who gathers for its part of the Rift; an ad names two roles, the others are asked for as well."""
        f = self.finder
        ads = [ad for ad in f._gatherers(now) if ad.goal.startswith("rift:")]
        return [ad for ad in ads if f._role in ad.wanted] or ads

    def tempts(self, now: float) -> bool:
        f = self.finder
        if now < self._read_at or self.wish < TEMPTED_FROM or now - f.life.since < NEEDED_AFTER_S or not self._free():
            return False
        self._read_at = now + 2 * READS_S
        ads = self._ads(now)
        needed = f._role in ("tank", "healer") and any(f._role in ad.wanted for ad in ads)
        if self.leads and not (needed and len(self.status.get("party") or []) < LEAVES_OWN):
            return False
        if not ads or not needed and now - f.life.since < TEMPTED_AFTER_S or self.rng.random() > 0.5:
            return False
        self._read_at = 0.0  # it asks at once when it is out of this party
        f._goodbye_with(self._say("farewell"), "goes into the Rift", now)
        return True

    def _sets_out(self, now: float) -> None:
        """It gathers a party itself: from now on as for any."""
        f = self.finder
        self._reset()
        f.talk, f.outing, f.organizes, f.state, f.since = None, self, True, SEEKING, now
        f.size, f.place, f.place_level, f._ads, f._ad_at = self.rng.choice(SIZES), PLACE, f._level, 0, 0.0
        log.info("%s gathers for the Rift", self.status.get("name"))

    def is_ours(self) -> bool:
        f, leader = self.finder, self.status.get("party_leader")
        if leader == "me":
            return f.outing is self
        if self.goals.get(leader or "", 0.0) < float(self.status.get("time") or 0.0) or not self.need:
            return False
        self._reset()
        f.place = PLACE
        return True

    def reads(self, name: str, text: str, ad: Ad | None, now: float) -> Ad | None:
        if ad is None or ad.kind != GATHERS or not RIFT.search(text):
            return ad
        tier = tier_in(text)
        if not tier and ad.low is not None and self.rift.get("levels"):  # a player need not name it
            low, high = self.rift["levels"]
            tier = self.rift["tier"] if ad.low <= high and (ad.high or ad.low) >= low else 0
        return replace(ad, goal=f"rift:{tier}", place=PLACE)

    def joins(self, ad: Ad, now: float) -> bool:
        ok = ad.goal == f"rift:{self.rift.get('tier')}" and self._free() and self.wish >= JOINS_FROM
        if ok:
            self._knows(ad.author, now)
        return ok

    def _knows(self, leader: str, now: float) -> None:
        self.goals = {n: t for n, t in self.goals.items() if t > now} | {leader: now + 3600.0}

    def offered(self, name: str, text: str, now: float) -> bool | None:
        if not RIFT.search(text):
            return None
        tier = tier_in(text)
        ok = self._free() and tier in (0, self.rift.get("tier")) and self.wish + 0.3 * self.finder._attitude(name) >= JOINS_FROM
        if ok:
            self._knows(name, now)
        return ok

    def ask(self, ad: Ad) -> str:
        return self._say("ask")

    def offer(self) -> str:
        return self._say("offer")

    def heard(self, channel: str, name: str, text: str, now: float) -> bool:
        """Who asks to be taken and says that it has the fragments is not asked for them again."""
        need = self.asks() if channel == "whisper" and self.finder.outing is self and HAS.search(text) else None
        if need is not None:
            self.finder.has[(name, need.name)] = True
        return False

    def answer(self, name: str, text: str) -> str | None:
        """"маєш 18 фрагментів на рифт?\""""
        if not ASKS_FRAGMENTS.search(text):
            return None
        if not self.rift.get("open") or not self.need:
            return self._say("goes_not")
        if self.rift["have"] < (number_before(text) or self.need):
            return self._say("has_not")
        self._knows(name, self.finder.now)
        return self._say("has")

    # -- while it gathers ---------------------------------------------------------------------------------------------------

    @property
    def title(self) -> str:
        return PLACE

    def levels(self) -> tuple[int, int]:
        return tuple(self.rift.get("levels") or (1, 0))

    def seat(self, role: str) -> bool:
        f, have = self.finder, self._roles()
        kept = [r for r in ("healer", "tank") if r not in have]
        return role in kept or f._count() < f.size - len(kept)

    def unites(self, size: int) -> bool:
        """Small ones that wait for a tank or healer wait together."""
        return size <= MOST - 2 and not self.strong

    def goes_over(self, leader: str, now: float) -> None:
        f = self.finder
        self.over_to = leader
        if not self.leads and len(self.status.get("party") or []) > 1:  # its leader has asked for itself and one more
            from .party_finder import Say  # noqa: PLC0415 (it imports this module)

            f._out.append(Say("whisper", self._say("ask"), leader, exact=True))

    def recruits(self) -> bool:
        """Not once it sets out: the Rift lets nobody in while one of the party is somewhere else."""
        f = self.finder
        return not (f.state == PLAYING or f.state == GATHERING and (f._asked_ready or f._went))

    def asks(self) -> Requirement | None:
        need = self.need
        if not need:
            return None

        def reads(text: str) -> bool | None:
            if found := re.search(r"\d+", text):
                return int(found[0]) >= need
            return False if NO.search(text) else True if YES.search(text) else None

        return Requirement("fragments", tuple(w.format(need=need) for w in WORDS["question"]), reads,
                           tuple(w.format(need=need) for w in WORDS["refusal"]))

    def _roles(self) -> list[str]:
        f = self.finder
        return list(f.contract.roles.values()) if self.status.get("party") else [f._role]

    def wanted(self, now: float) -> list[str]:
        f, roles = self.finder, self._roles()
        want = [r for r in ("healer", "tank") if r not in roles]
        if "spoiler" not in roles and now - f.since < SPOILER_S:
            want.append("spoiler")
        if f.size >= 7 and roles.count("healer") == 1:
            want.append("healer")
        return [*want, *["dps"] * MOST][:max(f.size - f._count(), 0)]

    def line(self, wanted: list[str], now: float) -> str | None:
        if not self.finder.ad_due(now):
            return None
        low, high = self.levels()
        words = [ROLE_WORDS.get(r, r) for r in dict.fromkeys(wanted)][:2]
        if words == ["дд"]:
            words = ["дд", "спойлер"]  # who spoils hits as well
        return self._say("ad", low=low, high=high, roles=" і ".join(words))

    @property
    def strong(self) -> bool:
        """The party as it is gets through, as its leader sees it."""
        roles = self._roles()
        return "tank" in roles and "healer" in roles and self.rift.get("strong") is not False

    def gathers(self, members: set[str], now: float) -> bool:
        f, size = self.finder, len(members) + 1
        if not self.told_loot and size >= 2:
            self.told_loot = True
            self._party("loot")
        if not self.can_pay or not self.rift.get("open"):
            self.over = "no fragments" if not self.can_pay else "closed"
            return True
        if f._asked_ready:
            return False
        if size >= f.size and not self.strong and f.size < MOST:
            f.size += 1
        if now - f.since > GIVES_UP_S and not (size >= LEAST and self.strong):
            self.over = "too few"
            return True
        return False

    def full(self, size: int, waited: float) -> bool:
        return self.strong and (size >= self.finder.size or size >= LEAST and waited > WAITS_S)

    # -- on the way and there -----------------------------------------------------------------------------------------------

    def way(self) -> dict:
        return {"rift": True}

    def arrived(self, ok: bool, note: str, now: float) -> bool:
        self.ways, self.arrived_at = 0 if ok else self.ways + 1, now
        if self.ways >= WAYS:
            self.over = "no way"
        return True

    def plays(self, members: set[str], now: float) -> bool:
        f, trip = self.finder, self.rift.get("trip") or {}
        if float(self.status.get("time") or now) < self.arrived_at + SETTLES_S:
            return True  # the status is of before
        if trip.get("phase") == "over" and trip.get("began") != self.ended_trip and trip.get("tier") == self.rift.get("tier"):
            self.ended_trip = trip["began"]
            self._after(str(trip.get("why") or ""), now)
            return True
        if self.talks_until:
            self._again(members, now)
            return True
        if not self.rift.get("where"):  # not there yet, or it came to life in a town
            f._travel(now)
            return True
        self._mode(now)
        return True

    def _mode(self, now: float, anew: bool = False) -> None:
        """The leader leads and talks to the guardians, the others follow it. ``anew``: the same once more."""
        f, me = self.finder, self.status.get("name")
        healers = sorted(n for n, r in f.contract.roles.items() if r == "healer" and n != me)
        args = {"rift": int(self.rift["tier"]), **({"healer": healers[0]} if healers else {})}
        kind = "lead" if self.leads else "party_play"
        if not self.leads:
            args |= {"leader": str(self.status.get("party_leader") or ""), "role": "dps" if f._role == "support" else f._role}
        if anew:
            f._mode_at, f._mode_sent = now, (kind, args.get("leader"), args.get("healer"), args.get("raid"), args["rift"])
            f._out.append(f._command(kind, "once more through the Rift", **args))
        else:
            f._mode(kind, now, **args)

    def _after(self, why: str, now: float) -> None:
        """All are out again: once more, or home."""
        self.trips += 1
        if why != "done" or self.finder.leaving or self.trips >= TRIPS:
            self._ends(why, now)
            return
        self.talks_until, self.ready, self.short = now + WORD_S, set(), False
        if not self.leads:
            return
        if self.can_pay and self.rng.random() < 0.4 + 0.8 * self.wish:
            self.talks_until = now + ANSWERS_S
            self._party("again")
        else:
            self._ends("done", now)

    def _ends(self, why: str, now: float) -> None:
        if self.leads and why == "done":
            self._party("ends")
        self.over = why or "done"

    def _again(self, members: set[str], now: float) -> None:
        if self.leads and not self.short and self.ready >= members:
            self._party("enters")
            self.talks_until = 0.0
            self._mode(now, anew=True)
        elif self.short or now > self.talks_until:
            self._ends("done", now)

    def told(self, name: str, text: str, now: float) -> bool:
        leader = any(m.get("name") == name and m.get("leader") for m in self.status.get("party") or [])
        if self.leads and self.talks_until:
            if NO.search(text):
                self.short = True
            elif YES.search(text):
                self.ready.add(name)
            else:
                return False
            return True
        if not leader:
            return False
        if AGAIN.search(text):
            willing = self.can_pay and not self.finder.leaving
            self._party("has" if willing else "has_not")
            self.talks_until = now + WORD_S
            return True
        if ENTERS.search(text):
            self.talks_until = 0.0
            self.ended_trip = (self.rift.get("trip") or {}).get("began") or self.ended_trip
            self._mode(now, anew=True)
            return True
        if HOME.search(text):
            self.over = "done"
            return True
        return False

    def moves(self, why: str, now: float) -> bool:
        return True  # nothing but the Rift

    # -- its end --------------------------------------------------------------------------------------------------------------

    def still(self) -> bool:
        return not self.over

    def closes(self, now: float) -> bool:
        """Back to the town each came from, then the goodbye."""
        f = self.finder
        if f.trip is not None and f.trip.what == "home":
            return True
        if not self.homeward and self.rift.get("where"):
            self.homeward = True
            f._start("rift", now, "the trip into the Rift is over", "home", step="home")
            return True
        f._goodbye_with(self._say("done" if self.over == "done" else "failed"), f"the Rift: {self.over}", now)
        return True

    def ended(self, now: float) -> None:
        # the fragments are paid: who says that it has them is asked again the next time
        self.finder.has = {k: v for k, v in self.finder.has.items() if k[1] != "fragments"}
        self.goals.clear()
        if self.over_to:
            self._knows(self.over_to, now)
            self.over_to = ""
        self._reset()


__all__ = ["RiftOuting"]
