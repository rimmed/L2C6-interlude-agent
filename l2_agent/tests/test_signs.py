"""
The Seven Signs without a server: the forms of the priests' pages, what a priest's first page tells, who a gatekeeper
lets in, and the side the players take.

Run from ``l2_agent/``: ``python -m unittest tests.test_signs``.
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.persona import Persona
from l2_agent.session import parse_buttons, parse_fields, parse_links
from l2_agent.signs.catalog import AVARICE, COMPETITION, DAWN, DUSK, GNOSIS, NULL, RECRUITING, RESULTS, VALIDATION
from l2_agent.signs.cycle import SignsCycle
from l2_agent.signs.desk import SignsDesk
from l2_agent.store import file_record

HTML = Path(__file__).resolve().parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/html/seven_signs"


def page(name: str) -> str:
    return (HTML / name).read_text(encoding="utf-8", errors="replace")


def cycle(tmp: str) -> SignsCycle:
    return SignsCycle(SimpleNamespace(listeners=[]), file_record(Path(tmp) / "cycle.json"))


@unittest.skipUnless(HTML.exists(), "the datapack's html is not next to the agent")
class Forms(unittest.TestCase):
    def test_exchange_form(self):
        html = page("signs_17_dawn.htm")
        self.assertEqual([b.command for b in parse_buttons(html)], ["npc_%objectId%_SevenSigns 18 %stoneItemId% $Amount"])
        self.assertEqual(parse_fields(html), ["Amount"])

    def test_black_marketeer_form(self):
        buttons = parse_buttons(page("blkmrkt_2.htm"))
        self.assertTrue(any(b.command.endswith("SevenSigns 7 $amount") for b in buttons))

    def test_priest_links(self):
        commands = [lk.command for lk in parse_links(page("dawn_priest_1a.htm"))]
        self.assertIn("npc_%objectId%_SevenSigns 3 2", commands)
        self.assertIn("npc_%objectId%_SevenSigns 5 2", commands)


@unittest.skipUnless(HTML.exists(), "the datapack's html is not next to the agent")
class PriestPages(unittest.TestCase):
    def test_periods(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = cycle(tmp)
            for name, period in (("dawn_priest_6.htm", RECRUITING), ("dawn_priest_1a.htm", COMPETITION)):
                c.read_priest(page(name), DAWN)
                self.assertEqual(c.period, period, name)

    def test_validation_winner(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = cycle(tmp)
            c.read_priest(page("dawn_priest_2a.htm"), DAWN)
            self.assertEqual((c.period, c.winner), (VALIDATION, DAWN))
            c.read_priest(page("dawn_priest_2b.htm"), DAWN)
            self.assertEqual(c.winner, DUSK)
            c.read_priest(page("dawn_priest_2d.htm"), DAWN)
            self.assertEqual(c.winner, NULL)

    def test_the_login_tells_the_period(self):
        from unittest import mock
        from l2_client.packets import GameServerPacket
        with tempfile.TemporaryDirectory() as tmp:
            c = cycle(tmp)
            for mid, period in ((1261, COMPETITION), (1262, RESULTS), (1263, VALIDATION), (1260, RECRUITING)):
                with mock.patch("l2_agent.signs.cycle.packets.parse_system_message", return_value={"msg_id": mid}):
                    c._on_packet(bytes([GameServerPacket.SYSTEM_MESSAGE]), 1.0)
                self.assertEqual(c.period, period, mid)

    def test_new_cycle_forgets_the_side(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = cycle(tmp)
            c.read_priest(page("dusk_priest_1a.htm"), DUSK)
            c.joined_as(DUSK, GNOSIS)
            c.contributed = 300
            c.read_priest(page("dusk_priest_6.htm"), DUSK)
            self.assertEqual((c.cabal, c.seal, c.contributed), (NULL, 0, 0))
            self.assertEqual(cycle(tmp).period, RECRUITING)  # kept on disk


class Gates(unittest.TestCase):
    def test_who_gets_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = cycle(tmp)
            self.assertIsNone(c.opens("necro"))  # the period not known: try
            c.period = COMPETITION
            self.assertFalse(c.opens("necro"))  # not joined
            c.cabal = DUSK
            self.assertTrue(c.opens("cata"))
            c.period, c.winner = VALIDATION, DAWN
            self.assertFalse(c.opens("cata"))  # the losers stay out, the seals unknown or not
            c.cabal = DAWN
            self.assertIsNone(c.opens("cata"))  # a winner who has not heard of the seals: try
            c.seals = {AVARICE: DAWN, GNOSIS: DAWN}
            self.assertTrue(c.opens("necro") and c.opens("cata"))
            c.seals = {AVARICE: DAWN, GNOSIS: NULL}
            self.assertFalse(c.opens("cata"))
            c.winner = NULL
            self.assertTrue(c.opens("cata"))  # a tie: anyone who joined


class CalledAway(unittest.TestCase):
    def test_the_way_to_the_pool_ends_for_the_party(self):
        """2027-01-02: members of a new party went on to their dungeon for eleven minutes before they came."""
        from l2_agent.knowledge import Point
        from l2_agent.signs.desk import SignsDesk
        from l2_agent.signs.dungeon import Dungeons

        ways, walked = [], []
        d = SimpleNamespace(name="cata", entrance_keeper=1, pool=Point(0, 0, 0))
        dungeons = Dungeons.__new__(Dungeons)
        dungeons.session = SimpleNamespace(distance=lambda x, y: 90000.0, world=SimpleNamespace(dead=False), char=SimpleNamespace(level=42))
        dungeons.traveller = SimpleNamespace(reach=lambda goal, arrive, interrupt: bool(ways.append(interrupt)) or not interrupt(),
                                             walk=lambda *a, **kw: walked.append(a))
        dungeons._edge, dungeons.inside, dungeons.in_hall = lambda _d: Point(0, 0, 0), lambda: None, lambda: None
        dungeons.choose = lambda level: d
        desk = SignsDesk.__new__(SignsDesk)
        desk.session, desk.dungeons, desk.refusal = dungeons.session, dungeons, ""
        self.assertTrue(desk.do_hunt(lambda: True, 60.0), "no fault of the dungeon")
        self.assertEqual((len(ways), walked), (1, []))


class Sides(unittest.TestCase):
    def side(self, account: str):
        p = Persona.draw(account)
        desk = SimpleNamespace(traits=p.traits, motives=p.motives, session=SimpleNamespace(cfg=SimpleNamespace(account=account)))
        return SignsDesk.side(desk)

    def test_about_half_each(self):
        sides = [self.side(f"agent{i:04d}") for i in range(2000)]
        dawn = sum(c == DAWN for c, _ in sides) / len(sides)
        self.assertGreater(dawn, 0.42)
        self.assertLess(dawn, 0.58)
        seals = {s for _, s in sides}
        self.assertEqual(seals, {1, 2, 3})

    def test_stable_per_account(self):
        self.assertEqual(self.side("agent0007"), self.side("agent0007"))


if __name__ == "__main__":
    unittest.main()
