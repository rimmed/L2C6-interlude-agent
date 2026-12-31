"""
The rules of the party tactics (``l2_agent/tactics``): each of them alone, what they build together for some parties, the
forecast, the table of abilities against the datapack.

Run from ``l2_agent/``: ``python -m unittest tests.test_tactic_rules``.
"""

import json
import unittest
from dataclasses import replace
from pathlib import Path

from l2_agent.rooms.table import Mob
from l2_agent.tactics.builder import DRAFTS, TacticBuilder
from l2_agent.tactics.director import TacticDirector
from l2_agent.tactics.facts import abilities as facts
from l2_agent.tactics.facts.pack import PackProfile
from l2_agent.tactics.facts.party import PartyProfile, Seat
from l2_agent.tactics.facts.place import FieldPlace, Place, RoomPlace
from l2_agent.tactics.facts.situation import Situation
from l2_agent.tactics.forecast import TacticForecast
from l2_agent.tactics.rules import RULES, Ban, Offer, Rule, RuleBook, Weigh, rule
from l2_agent.tactics.tactic import Amount, Control, Hit, Pull, Step, Tactic
from l2_agent.testing.books import books_for_module
from l2_agent.testing.tactic_table import FIELD, SETS, places, seats

RULE_FILES = Path(__file__).parents[1] / "l2_agent/tactics/rules"
WILD = Mob(1, "wild", 46, 7772, 402, 246, 278, 1000, 300, 182)
CALM = Mob(2, "calm", 46, 7772, 402, 246, 278, 0, 300, 182)
WEAK = Mob(3, "weak", 40, 900, 150, 180, 278, 1000, 300, 150)

TANK, CASTERS = "Warcryer + Shillien Knight + Blade Dancer", "Elven Elder + Temple Knight + Spellsinger"
SWEEPER, ARCHER = "Bishop + Warlord", "Bishop + Hawkeye"
MASTER = "Prophet + Warlock"


def party(line: str) -> PartyProfile:
    return PartyProfile.of(seats(line))


def pack(wild: int = 2, calm: int = 2, kind: Mob | None = None, **more) -> PackProfile:
    return PackProfile(((kind or WILD, wild), (replace(kind, aggro=0) if kind else CALM, calm)), 140.0, **more)


def at(line: str = TANK, mobs: PackProfile | None = None, place=None, **more) -> Situation:
    return Situation(party(line), place or RoomPlace.plain(), mobs or pack(), **more)


INSIDE, CORRIDOR = Place("inside"), Place("corridor", 0.0, 700.0)


def setUpModule():
    books_for_module()


class RulesCase(unittest.TestCase):
    """Asks one rule at a time."""

    @classmethod
    def setUpClass(cls):
        cls.book = RuleBook()
        cls.by_name = {r.name: r for r in cls.book.rules}

    def effects(self, name: str, s: Situation, draft: Tactic | None = None) -> list:
        return self.by_name[name].effects(s, draft or Tactic())

    def offered(self, name: str, s: Situation, draft: Tactic | None = None) -> list:
        return [e.value for e in self.effects(name, s, draft) if isinstance(e, Offer)]

    def bans(self, name: str, s: Situation, draft: Tactic | None, value) -> bool:
        return any(isinstance(e, Ban) and e.what(value) for e in self.effects(name, s, draft))

    def weighs(self, name: str, s: Situation, draft: Tactic | None, value) -> float:
        return sum(e.by for e in self.effects(name, s, draft) if isinstance(e, Weigh) and e.what(value))


class GateTest(RulesCase):
    def test_we_begin(self):
        self.assertEqual(self.offered("починаємо", at()), [True])

    def test_a_place_others_hold(self):
        self.assertTrue(self.bans("місце чуже", at(taken=True), None, True))
        self.assertFalse(self.bans("місце чуже", at(), None, True))

    def test_without_shots(self):
        self.assertTrue(self.bans("немає запасів", at(supplies_s=60.0), None, True))
        self.assertFalse(self.bans("немає запасів", at(), None, True))

    def test_a_boss_far_below(self):
        low = PackProfile(((replace(WILD, level=35), 1),), boss=True)
        self.assertTrue(self.bans("бос надто низький", at(mobs=low), None, True))
        self.assertFalse(self.bans("бос надто низький", at(mobs=replace(low, boss=False)), None, True))

    def test_nobody_hits(self):
        self.assertTrue(self.bans("нікому бити", at("Bishop + Prophet"), None, True))
        self.assertFalse(self.bans("нікому бити", at(), None, True))


class AmountTest(RulesCase):
    def test_one(self):
        self.assertEqual(self.offered("по одному", at()), [Amount(1)])

    def test_as_many_as_we_bear(self):
        weak = self.offered("скількох витримаємо", at(mobs=pack(4, 4, WEAK)))
        strong = self.offered("скількох витримаємо", at(mobs=pack(4, 4, replace(WILD, patk=1500))))
        self.assertIn(Amount(4), weak)
        self.assertEqual(strong, [])

    def test_the_wild_first(self):
        self.assertEqual(self.offered("спершу агресивних", at(mobs=pack(3, 3, WEAK))), [Amount(3)])
        self.assertEqual(self.offered("спершу агресивних", at(mobs=pack(4, 0, WEAK))), [])

    def test_the_whole_pack(self):
        weak = pack(4, 4, WEAK)
        self.assertEqual(self.offered("взяти всіх", at(SWEEPER, weak)), [Amount(8)])
        self.assertEqual(self.offered("взяти всіх", at("Bishop + Paladin", weak)), [])

    def test_no_crowd_without_an_area_blow(self):
        name = "групу без удару по площі не беремо"
        self.assertTrue(self.bans(name, at("Bishop + Paladin"), None, Amount(4)))
        self.assertFalse(self.bans(name, at("Bishop + Paladin"), None, Amount(3)))
        self.assertFalse(self.bans(name, at(SWEEPER), None, Amount(8)))


class PlaceTest(RulesCase):
    def kinds(self, name, s, count):
        return [p.kind for p in self.offered(name, s, Tactic(Amount(count)))]

    def test_where_they_are(self):
        self.assertEqual(self.kinds("де вони стоять", at(), 1), ["inside"])

    def test_away_from_the_rest(self):
        self.assertEqual(self.kinds("подалі від решти", at(), 2), ["corridor"])
        self.assertEqual(self.kinds("подалі від решти", at(), 4), [])
        self.assertEqual(self.kinds("подалі від решти", at(place=FieldPlace()), 1), ["apart"])

    def test_back_to_the_wall(self):
        self.assertEqual(self.kinds("спиною до стіни", at(), 3), ["corner"])
        self.assertEqual(self.kinds("спиною до стіни", at(), 2), [])

    def test_out_of_sight_while_wild_ones_are_left(self):
        name = "не на очах в агресивних"
        self.assertTrue(self.bans(name, at(), Tactic(Amount(1)), INSIDE))
        self.assertFalse(self.bans(name, at(), Tactic(Amount(1)), CORRIDOR))
        self.assertFalse(self.bans(name, at(), Tactic(Amount(2)), INSIDE), "only calm ones are left")
        self.assertFalse(self.bans(name, at(place=RoomPlace.plain(None)), Tactic(Amount(1)), INSIDE), "nowhere else to go")

    def test_those_that_come_back_are_met_inside(self):
        weak = at(mobs=pack(2, 2, WEAK), entered=True)
        self.assertGreater(self.weighs("ми вже всередині", weak, Tactic(Amount(1)), INSIDE), 0)
        self.assertEqual(self.weighs("ми вже всередині", at(), Tactic(Amount(1)), INSIDE), 0)
        self.assertFalse(self.bans("не на очах в агресивних", weak, Tactic(Amount(1)), INSIDE))
        strong = at(mobs=pack(2, 2, replace(WILD, patk=1500)), entered=True)
        self.assertTrue(self.bans("не на очах в агресивних", strong, Tactic(Amount(1)), INSIDE), "too many of them")

    def test_we_go_in_to_the_calm(self):
        name = "до тих, хто не нападає, заходимо"
        self.assertGreater(self.weighs(name, at(mobs=pack(0, 4)), Tactic(Amount(1)), INSIDE), 0)
        self.assertEqual(self.weighs(name, at(), Tactic(Amount(1)), INSIDE), 0)


class PullTest(RulesCase):
    def hows(self, name, s, count=1, place=CORRIDOR):
        return [p.how for p in self.offered(name, s, Tactic(Amount(count), place))]

    def test_strike(self):
        s = at()
        self.assertEqual(self.offered("підійти й ударити", s, Tactic(Amount(1), INSIDE)), [Pull("strike", s.party.front.object_id)])

    def test_show(self):
        self.assertEqual(self.hows("показатися й відійти", at()), ["show"])
        self.assertEqual(self.hows("показатися й відійти", at(), place=INSIDE), [])
        self.assertEqual(self.hows("показатися й відійти", at(mobs=pack(0, 4))), [], "the calm do not come by themselves")

    def test_gather(self):
        self.assertEqual(self.hows("зібрати вмінням на групу", at("Bishop + Paladin"), 3), ["gather"])
        self.assertEqual(self.hows("зібрати вмінням на групу", at("Bishop + Paladin"), 2), [])
        self.assertEqual(self.hows("зібрати вмінням на групу", at("Prophet + Destroyer"), 3), [], "it has no such skill")

    def test_run_round(self):
        self.assertEqual(self.hows("оббігти й зібрати", at("Prophet + Destroyer"), 3), ["gather"])
        self.assertEqual(self.hows("оббігти й зібрати", at(ARCHER), 3), [])

    def test_the_servitor_brings(self):
        s = at(MASTER)
        self.assertEqual(self.hows("приводить пет", s), ["servitor"])
        self.assertEqual(self.hows("приводить пет", at()), [])

    def test_from_afar(self):
        self.assertEqual(self.hows("здалеку", at(ARCHER)), ["shoot"])
        self.assertEqual(self.hows("здалеку", at(ARCHER), 2), [])
        self.assertEqual(self.hows("здалеку", at()), [])

    def test_the_front_does_it(self):
        s = at("Bishop + Temple Knight + Hawkeye")
        name = "є кому стати попереду"
        self.assertLess(self.weighs(name, s, Tactic(Amount(1), CORRIDOR), Pull("shoot", 3)), 0)
        self.assertEqual(self.weighs(name, s, Tactic(Amount(1), CORRIDOR), Pull("show", s.party.front.object_id)), 0)

    def test_the_weak_stay(self):
        name = "слабкий не ходить по мобів"
        self.assertTrue(self.bans(name, at(ARCHER), Tactic(Amount(1), INSIDE), Pull("strike", 2)))
        self.assertFalse(self.bans(name, at(ARCHER), Tactic(Amount(1), INSIDE), Pull("shoot", 2)))
        self.assertFalse(self.bans(name, at(), Tactic(Amount(1), INSIDE), Pull("strike", 2)))


class HitTest(RulesCase):
    def test_one_by_one(self):
        self.assertEqual(self.offered("по черзі", at()), [Hit("one")])

    def test_together(self):
        self.assertEqual(self.offered("усіх разом", at(SWEEPER), Tactic(Amount(3))), [Hit("all")])
        self.assertEqual(self.offered("усіх разом", at(SWEEPER), Tactic(Amount(1))), [])
        self.assertEqual(self.offered("усіх разом", at("Bishop + Paladin"), Tactic(Amount(3))), [])

    def test_not_beside_the_rest(self):
        name = "по площі не там, де решта"
        self.assertTrue(self.bans(name, at(), Tactic(Amount(2), INSIDE), Hit("all")))
        self.assertFalse(self.bans(name, at(), Tactic(Amount(2), CORRIDOR), Hit("all")))
        self.assertFalse(self.bans(name, at(), Tactic(Amount(4), INSIDE), Hit("all")))

    def test_it_reaches_them_all(self):
        name = "удар дістає всю групу"
        self.assertGreater(self.weighs(name, at(SWEEPER), Tactic(Amount(4), CORRIDOR), Hit("all")), 0)
        self.assertEqual(self.weighs(name, at(SWEEPER), Tactic(Amount(2), CORRIDOR), Hit("all")), 0)


class ControlTest(RulesCase):
    def draft(self, count=2, place=CORRIDOR, hit="one"):
        return Tactic(Amount(count), place, Pull("strike", 1), Hit(hit))

    def hows(self, name, s, **draft):
        return [c.how for c in self.offered(name, s, self.draft(**draft))]

    def test_nothing(self):
        self.assertEqual(self.hows("нічого", at()), ["none"])

    def test_hold(self):
        self.assertEqual(self.hows("решту тримає передній", at()), ["hold"])
        self.assertEqual(self.hows("решту тримає передній", at(), count=1), [])

    def test_sleep(self):
        self.assertEqual(self.hows("зайвих приспати", at(CASTERS)), ["sleep"])
        self.assertEqual(self.hows("зайвих приспати", at("Shillien Knight + Blade Dancer")), [])

    def test_root(self):
        self.assertEqual(self.hows("зайвих прикувати", at("Bishop + Paladin")), ["root"])
        self.assertEqual(self.hows("зайвих прикувати", at("Bishop + Paladin"), count=1), [])

    def test_stun(self):
        self.assertEqual(self.hows("оглушити групу", at(SWEEPER), count=3), ["stun"])
        self.assertEqual(self.hows("оглушити групу", at(ARCHER), count=3), [])

    def test_kite(self):
        apart = Place("apart", 0.2, 450.0)
        self.assertEqual(self.hows("відходити й стріляти", at(ARCHER), count=1, place=apart), ["kite"])
        self.assertEqual(self.hows("відходити й стріляти", at(ARCHER), count=1), [], "no room to run in a corridor")
        self.assertEqual(self.hows("відходити й стріляти", at("Bishop + Temple Knight + Hawkeye"), count=1, place=apart), [])

    def test_an_area_blow_would_wake_them(self):
        name = "приспаних не будимо"
        self.assertTrue(self.bans(name, at(), self.draft(hit="all"), Control("sleep")))
        self.assertFalse(self.bans(name, at(), self.draft(hit="all"), Control("hold")))
        self.assertFalse(self.bans(name, at(), self.draft(), Control("sleep")))

    def test_the_only_healer_heals(self):
        name = "хілер спершу лікує"
        self.assertLess(self.weighs(name, at(CASTERS), self.draft(), Control("sleep", 1)), 0)
        self.assertEqual(self.weighs(name, at(CASTERS), self.draft(), Control("sleep", 3)), 0)


class LimitsTest(RulesCase):
    def ask(self, line, count=1, **more):
        return self.offered("відпочинок і відхід", at(line, **more), Tactic(Amount(count)))[0]

    def test_what_the_party_lives_on(self):
        healed, alone = self.ask("Bishop + Paladin"), self.ask("Shillien Knight + Blade Dancer")
        self.assertLess(healed.begin_hp, alone.begin_hp)
        self.assertGreater(healed.begin_mp, 0)
        self.assertEqual(alone.begin_mp, 0)

    def test_who_likes_risk_begins_earlier_and_leaves_later(self):
        bold, shy = self.ask(TANK, risk=1.0), self.ask(TANK, risk=0.0)
        self.assertLess(bold.begin_hp, shy.begin_hp)
        self.assertLess(bold.leave_hp, shy.leave_hp)


class BookTest(RulesCase):
    def test_every_rule_has_its_test(self):
        text = Path(__file__).read_text()
        self.assertEqual([r.name for r in self.book.rules if f'"{r.name}"' not in text], [])

    def test_no_rule_names_a_class(self):
        names = {c["name"].lower() for c in json.loads(facts.FILE.read_text())["classes"].values()}
        for path in RULE_FILES.glob("*.py"):
            text = path.read_text().lower()
            self.assertEqual([n for n in names if n in text], [], path.name)
            self.assertNotIn("class_id", text, path.name)

    def test_a_ban_beats_any_offer(self):
        book = RuleBook([Rule("a", Step.HIT, lambda s, d: Offer(Hit("all"), 9.0)), Rule("b", Step.HIT, lambda s, d: Offer(Hit("one"))),
                         Rule("c", Step.HIT, lambda s, d: Ban(lambda h: h.how == "all")),
                         Rule("d", Step.HIT, lambda s, d: Weigh(lambda h: h.how == "one", 0.5))])
        said = book.ask(Step.HIT, at(), Tactic())
        self.assertEqual([(o.value, o.weight, o.why) for o in said.options], [(Hit("one"), 0.5, ("b", "d"))])
        self.assertEqual(said.banned, [(Hit("all"), "c")])

    def test_a_name_is_used_once(self):
        with self.assertRaises(ValueError):
            rule(Step.GATE, "починаємо")(lambda s, d: None)
        self.assertEqual(len({r.name for r in RULES}), len(RULES))


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.director = TacticDirector()

    def test_a_tank_party_leads_the_wild_ones_out(self):
        for mobs in (pack(2, 2), pack(4, 4)):
            t = self.director.choose(at(TANK, mobs)).tactic
            self.assertEqual(t.place.kind, "corridor")
            self.assertLessEqual(t.amount.count, 2)

    def test_who_sweeps_takes_the_weak_together(self):
        t = self.director.choose(at(SWEEPER, pack(4, 4, WEAK))).tactic
        self.assertEqual((t.amount.count, t.pull.how, t.hit.how), (8, "gather", "all"))

    def test_a_master_sends_the_servitor(self):
        t = self.director.choose(at(MASTER)).tactic
        self.assertEqual((t.pull.how, t.place.kind), ("servitor", "corridor"))
        self.assertLessEqual(t.amount.count, 2)

    def test_an_archer_shoots_one_and_keeps_away(self):
        t = self.director.choose(at("Shillien Elder + Phantom Ranger", PackProfile(FIELD), FieldPlace())).tactic
        self.assertEqual((t.amount.count, t.pull.how, t.control.how), (1, "shoot", "kite"))

    def test_too_strong_for_us(self):
        choice = self.director.choose(at(TANK, pack(2, 2, replace(WILD, patk=4000))))
        self.assertIsNone(choice.tactic)
        self.assertTrue(choice.refused)

    def test_a_refusal_names_its_rule(self):
        self.assertEqual(self.director.choose(at(taken=True)).refused, "місце чуже")

    def test_the_journal_names_the_rules(self):
        text = "\n".join(self.director.choose(at()).journal())
        self.assertIn("подалі від решти", text)
        self.assertIn("заборонили: не на очах в агресивних", text)

    def test_every_set_has_a_safe_tactic_everywhere(self):
        where = places()
        for name, line in SETS.items():
            for title, (mobs, place) in where.items():
                choice = self.director.choose(Situation(party(line), place, mobs))
                self.assertIsNotNone(choice.tactic, f"{name} {title}")
                self.assertTrue(choice.rating.safe)

    def test_drafts_of_every_amount_are_kept(self):
        built = TacticBuilder().build(at("Bishop + Prophet + Dark Avenger + Warlord", pack(4, 4, WEAK)))
        self.assertLessEqual(len(built.tactics), DRAFTS)
        self.assertEqual({t.amount.count for t in built.tactics}, set(range(1, 9)))


class ForecastTest(unittest.TestCase):
    def rate(self, s, count=1, place=CORRIDOR, hit="one", control=None):
        front = s.party.front.object_id
        return TacticForecast().rate(s, Tactic(Amount(count), place, Pull("strike", front), Hit(hit), control or Control("none")))

    def test_more_at_once_is_worse(self):
        lows = [self.rate(at(), n).low for n in (1, 2, 3)]
        self.assertEqual(lows, sorted(lows, reverse=True))

    def test_in_the_room_the_others_join(self):
        self.assertGreater(self.rate(at(), place=INSIDE).together, self.rate(at()).together)

    def test_a_sleeping_one_does_not_hit(self):
        s = at("Prophet + Shillien Knight + Blade Dancer + Sorcerer")
        asleep = Control("sleep", 4, next(a.skill for a in s.party.fighters[3].abilities if a.kind == "sleep" and not a.area))
        self.assertGreater(self.rate(s, 3, control=asleep).low, self.rate(s, 3, control=Control("hold", 2)).low)

    def test_an_area_blow_is_faster_against_many(self):
        s = at(SWEEPER, pack(4, 0, WEAK))
        self.assertLess(self.rate(s, 4, hit="all").fight_s, self.rate(s, 4).fight_s)

    def test_a_healer_keeps_the_front_up(self):
        self.assertGreater(self.rate(at("Bishop + Shillien Knight"), 2).low, self.rate(at("Shillien Knight"), 2).low)

    def test_no_more_kills_than_are_born_again(self):
        s = at("Bishop + Warlord", PackProfile(((WEAK, 1),), 600.0))
        self.assertAlmostEqual(self.rate(s).kills_min, 0.1)

    def test_a_heal_ends_with_the_mp(self):
        few = [replace(x, max_mp=50.0) if i == 0 else x for i, x in enumerate(seats("Bishop + Paladin"))]
        s = at("Bishop + Paladin")
        self.assertLess(self.rate(replace(s, party=PartyProfile.of(few)), 2).low, self.rate(s, 2).low)


class PartyTest(unittest.TestCase):
    def test_who_is_in_front(self):
        front = {TANK: "Shillien Knight", "Prophet + Destroyer": "Destroyer", MASTER: "servitor", ARCHER: "Hawkeye"}
        for line, name in front.items():
            self.assertEqual(party(line).front.name, name)

    def test_the_buffs_of_the_party_count(self):
        alone, helped = party("Destroyer").fighters[0], party("Prophet + Destroyer").fighters[1]
        self.assertGreater(helped.member.patk, alone.member.patk)

    def test_what_is_known_wins_over_the_estimate(self):
        known = Seat(33, 50, 7, patk=295.0, pdef=526.0, max_hp=2217.0)
        f = PartyProfile.of([known]).fighters[0]
        self.assertEqual((f.object_id, f.member.patk, f.member.pdef, f.member.max_hp), (7, 295.0, 526.0, 2217.0))

    def test_only_healers_heal_and_only_casters_cast(self):
        who = {f.name: f for f in party("Bishop + Warcryer + Sorcerer + Paladin").fighters}
        self.assertEqual([n for n, f in who.items() if f.heal[0]], ["Bishop"])
        self.assertEqual([n for n, f in who.items() if f.casts], ["Sorcerer"])


class AbilitiesTest(unittest.TestCase):
    def test_the_table_is_the_datapack(self):
        from geo.abilities import table

        self.assertEqual(json.loads(facts.FILE.read_text()), json.loads(json.dumps(table())))

    def test_nothing_before_its_level(self):
        early, late = ({a.skill for a in facts.abilities(5, n)} for n in (20, 60))
        self.assertLess(len(early), len(late))
        self.assertEqual(facts.abilities(9999, 40), ())


if __name__ == "__main__":
    unittest.main()
