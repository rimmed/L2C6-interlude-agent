"""
The clan's business of one character: the village master's pages (the server's own files), the clan warehouse, the
hall auction, and what the desk offers a founder, a member and a leader. No server: the session, the walk and the
clicks are stand-ins; the pages are the datapack's.

    python -m unittest tests.test_clan_desk
"""

import random
import re
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.clan.bank import DEPOSIT_FEE, ClanBank
from l2_agent.clan.desk import ERRAND_CLOSED_S, ERRAND_DEATHS, ERRAND_TRIES, AGAIN_S, NO_MASTER_AGAIN_S, UNDER_WAY, ClanDesk
from l2_agent.clan.growth import BLOOD_MARK, ClanGrowth
from l2_agent.clan.hall import Auction, HallDesk, parse_auctions
from l2_agent.clan.memory import ClanMemory
from l2_agent.clan.leader import RANK_PRIVILEGES
from l2_agent.clan.office import CLAN_MASTERS, LEVELS, NO_MASTER, SKILLS, ClanOffice, item_count_of
from l2_agent.clan.proof import AllianceProof
from l2_agent.clan.state import ClanMember, ClanState, Privilege
from l2_agent.dialog import Talker
from l2_agent.mind import directives
from l2_agent.persona import MOTIVES, TRAITS, Persona
from l2_agent.session import Dialog, parse_buttons, parse_fields, parse_links
from l2_agent.store import file_record
from l2_client import packets

DATA = Path(__file__).resolve().parents[2] / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game" / "data"
PAGES = DATA / "scripts" / "village_master"
NPC = 268500123
ADENA = 57


def persona(**values) -> Persona:
    return Persona({t: values.get(t, 0.5) for t in TRAITS}, {m: values.get(m, 0.5) for m in MOTIVES})


BOSS = persona(status=0.95, extraversion=0.9, conscientiousness=0.8, teamplay=0.8, social=0.7)


def dialog(html: str) -> Dialog:
    html = html.replace("%objectId%", str(NPC))
    return Dialog(NPC, html, time.time(), parse_links(html), parse_buttons(html), parse_fields(html))


def page(name: str) -> Dialog:
    folder = "AllianceMaster" if name.startswith("9001") else "ClanMaster"
    return dialog((PAGES / folder / name).read_text(encoding="utf-8"))


class FakeSession:
    """What the clan code uses of a Session."""

    def __init__(self, name="Aldric", level=40, adena=0, sp=0, items=None):
        self.char = SimpleNamespace(name=name, level=level, sp=sp, object_id=1001, clan_privileges=0, ally_id=0,
                                    items=[{"item_id": ADENA, "count": adena, "object_id": 5001}])
        for item_id, count in (items or {}).items():
            self.char.items.append({"item_id": item_id, "count": count, "object_id": 6000 + item_id})
        self.clan = ClanState()
        self.sent: list[bytes] = []
        self.system_messages: list[tuple[float, int]] = []
        self.dialog = None
        self.skill_list = None
        self.warehouse = None
        self.players = {}
        self.knowledge = SimpleNamespace(npc_name=lambda npc_id: f"npc {npc_id}")
        self.journal = SimpleNamespace(hint=lambda *a, **k: None)
        #: what the server does with a packet the character sends
        self.on_send = lambda packet: None

    def item_count(self, item_id: int) -> int:
        return sum(i["count"] for i in self.char.items if i["item_id"] == item_id)

    @property
    def adena(self) -> int:
        return self.item_count(ADENA)

    def pay(self, amount: int) -> None:
        self.char.items[0]["count"] -= amount

    def send(self, packet: bytes) -> None:
        self.sent.append(packet)
        self.on_send(packet)

    transact = send

    def idle(self, seconds: float) -> None:
        pass

    def wait_until(self, predicate, timeout: float, step: float = 0.1) -> bool:
        return bool(predicate())


class Master(Talker):
    """A village master: the pages of the datapack, and the server's part behind the ``npc_..._`` commands."""

    def __init__(self, session: FakeSession, server=None):
        self.session = session
        self.rng = random.Random(1)
        self.clicked: list[str] = []
        self.server = server or (lambda command: None)

    def follow(self, link, timeout: float = 4.0, expect=None):
        self.clicked.append(link.command)
        script = re.match(r"Script (ClanMaster|AllianceMaster)(?: (\S+))?$", link.command)
        if script:
            first = "9000-01.htm" if script.group(1) == "ClanMaster" else "9001-01.htm"
            self.session.dialog = page(script.group(2) or first)
        else:
            self.session.dialog = self.server(link.command.split("_", 2)[-1])
        return self.session.dialog


class Walk:
    """The traveller: every NPC is at hand and shows its first page."""

    def __init__(self, first: Dialog, npc_id: int = 30026):
        self.first, self.npc_id, self.visited = first, npc_id, []

    def nearest(self, npc_ids):
        return self.npc_id if self.npc_id in npc_ids else None

    nearest_anywhere = nearest

    def nearest_type(self, npc_type: str, exclude=frozenset()):
        return self.npc_id

    def visit(self, npc_id: int, **_):
        self.visited.append(npc_id)
        return self.first


def village_master() -> Dialog:
    return dialog((DATA / "html" / "villagemaster" / "30026.htm").read_text(encoding="utf-8"))


def in_clan(s: FakeSession, level=0, reputation=0, leader="Aldric", members=()) -> None:
    s.clan.clan_id, s.clan.name, s.clan.leader, s.clan.level = 7, "Wolves", leader, level
    s.clan.reputation, s.clan.listed_at = reputation, time.time()
    for name, grade, online in ((s.char.name, 0, True), *members):
        s.clan.members[name.lower()] = ClanMember(name, 40, 0, packets.PLEDGE_MAIN, online, grade=grade)


class OfficeTest(unittest.TestCase):
    """The village master: found a clan, raise it, its skills and units."""

    def test_the_first_page_of_a_village_master_leads_to_the_clan_page(self):
        self.assertIn(30026, CLAN_MASTERS)
        self.assertTrue(any(link.command == "Script ClanMaster" for link in village_master().links))

    def test_create(self):
        s = FakeSession(level=20)

        def server(command: str):
            self.assertEqual(command, "create_clan IronGuard")
            in_clan(s)
            s.clan.name = "IronGuard"

        master = Master(s, server)
        office = ClanOffice(s, Walk(village_master()), master)
        self.assertTrue(office.create("IronGuard"))
        self.assertEqual(master.clicked, ["Script ClanMaster", "Script ClanMaster 9000-02.htm",
                                          f"npc_{NPC}_create_clan IronGuard"])

    def test_create_refused(self):
        low = FakeSession(level=9)
        self.assertFalse(ClanOffice(low, Walk(village_master()), Master(low)).create("IronGuard"))
        s = FakeSession(level=20)
        office = ClanOffice(s, Walk(village_master()), Master(s))  # the server keeps silent: the name is taken
        self.assertFalse(office.create("IronGuard"))
        self.assertIn("did not found", office.refusal)

    def test_level_costs(self):
        s = FakeSession(adena=100000, sp=30000)
        in_clan(s, level=0)
        office = ClanOffice(s, Walk(village_master()), Master(s))
        self.assertEqual(office.missing(s.clan), {"adena": 550000})
        self.assertEqual(office.missing(s.clan, bank_adena=600000), {})
        s.clan.level = 2
        self.assertEqual(office.missing(s.clan), {"sp": 320000, "item": 1419})
        s.clan.level = 3
        self.assertEqual(office.missing(s.clan)["quest"], 501)
        s.clan.level, s.clan.reputation = 5, 4000
        self.assertEqual(office.missing(s.clan), {"reputation": 6000, "members": 29})
        s.clan.level = 8
        self.assertEqual(office.missing(s.clan), {"level": 8})
        self.assertEqual([LEVELS[n].reputation for n in (6, 7, 8)], [10000, 20000, 40000])

    def test_level_up(self):
        s = FakeSession(adena=700000, sp=30000)
        in_clan(s, level=0)

        def server(command: str):
            self.assertEqual(command, "increase_clan_level")
            s.clan.level += 1

        office = ClanOffice(s, Walk(village_master()), Master(s, server))
        self.assertTrue(office.level_up())
        self.assertEqual(s.clan.level, 1)

    def test_academy_guard_alliance(self):
        s = FakeSession()
        in_clan(s, level=6)
        asked = []

        def server(command: str):
            asked.append(command)
            what, _, rest = command.partition(" ")
            if what == "create_academy":
                s.clan.units[packets.PLEDGE_ACADEMY] = {"name": rest, "leader": ""}
            elif what == "create_royal":
                s.clan.units[packets.PLEDGE_ROYAL_GUARDS[0]] = {"name": rest.split()[0], "leader": rest.split()[1]}
            elif what == "create_ally":
                s.char.ally_id = 3  # the UserInfo: the server sends nothing else

        def member_list(packet: bytes):
            if s.char.ally_id:
                s.clan.ally_id, s.clan.ally_name = 3, "Dawn"

        s.on_send = member_list
        office = ClanOffice(s, Walk(village_master()), Master(s, server))
        self.assertTrue(office.found_academy("WolvesAcad"))
        self.assertTrue(office.found_unit("WolvesGd1", "Mira"))
        self.assertTrue(office.found_alliance("Dawn"))
        self.assertEqual((s.clan.ally_id, s.clan.ally_name), (3, "Dawn"))
        self.assertEqual(asked, ["create_academy WolvesAcad", "create_royal WolvesGd1 Mira", "create_ally Dawn"])

    def test_clan_skills_follow_the_servers_tree(self):
        """The table of the office is the server's pledgeSkillTree.xml."""
        xml = (DATA / "stats" / "players" / "skillTrees" / "pledgeSkillTree.xml").read_text(encoding="utf-8")
        seen: dict[int, list] = {}
        for attrs, body in re.findall(r"<skill ([^>]*)>(.*?)</skill>", xml, re.S):
            a = dict(re.findall(r'(\w+)="([^"]*)"', attrs))
            item = re.search(r'<item id="(\d+)" count="(\d+)"', body)
            seen.setdefault(int(a["skillId"]), []).append(
                (int(a["skillLevel"]), int(a["getLevel"]), int(a.get("levelUpSp", 0)), int(item.group(1)), int(item.group(2))))
        self.assertEqual(set(seen), set(SKILLS))
        for skill_id, (item, levels) in SKILLS.items():
            rows = sorted(seen[skill_id])
            self.assertEqual([(clan_level, reputation) for _, clan_level, reputation, _, _ in rows], levels, skill_id)
            self.assertEqual({(i, n) for *_, i, n in rows}, {(item, item_count_of(item))}, skill_id)

    def test_learnable(self):
        s = FakeSession(items={8166: 10})
        in_clan(s, level=5, reputation=2000)
        office = ClanOffice(s, Walk(village_master()), Master(s))
        self.assertEqual(office.learnable(s.clan), [(373, 1, 1500), (370, 1, 1500)])
        self.assertEqual(office.learnable(s.clan, keep=1000), [])  # the reputation is kept for the next level
        s.clan.skills = {373: 1}
        self.assertEqual(office.learnable(s.clan), [(370, 1, 1500)])  # level 2 of 373 needs a clan of level 7

    def test_learn(self):
        s = FakeSession(items={8166: 10})
        in_clan(s, level=5, reputation=2000)

        def server(command: str):
            self.assertEqual(command, "learn_clan_skills")
            s.skill_list = {"skill_type": 2, "skills": [{"id": 370, "level": 1}], "received": time.time() + 1}

        def on_send(packet: bytes):
            self.assertEqual(packet, packets.build_request_acquire_skill(370, 1, 2))
            s.clan.skills[370] = 1

        s.on_send = on_send
        office = ClanOffice(s, Walk(village_master()), Master(s, server))
        self.assertTrue(office.learn(370, 1))
        self.assertFalse(office.learn(373, 1))  # not on the master's list


class FakeTrader:
    """The clan warehouse behind ``Trader._warehouse``: adena and things."""

    def __init__(self, session: FakeSession, stored: int = 0, leader: bool = True, things: dict | None = None):
        self.session, self.stored, self.leader, self.opened = session, stored, leader, []
        self.things: dict[int, int] = dict(things or {})
        self.no_clan_warehouse: set[int] = set()
        self.warehouse_asked = True

    def _warehouse(self, npc_id: int, kind: str, clan: bool = False):
        self.opened.append((kind, clan))
        s = self.session
        if kind == "deposit":
            items = [dict(i) for i in s.char.items]
        elif not self.stored and not self.things:
            return None
        else:
            items = [{"item_id": ADENA, "count": self.stored, "object_id": 9001}] if self.stored else []
            items += [{"item_id": i, "count": n, "object_id": 9100 + i} for i, n in self.things.items() if n]
        by_object = {i["object_id"]: i["item_id"] for i in items}

        def carried(item_id: int) -> dict:
            found = next((i for i in s.char.items if i["item_id"] == item_id), None)
            if found is None:
                found = {"item_id": item_id, "count": 0, "object_id": 6000 + item_id}
                s.char.items.append(found)
            return found

        def on_send(packet: bytes):
            _count, object_id, amount = struct.unpack_from("<iii", packet, 3)
            item_id = by_object[object_id]
            if kind == "deposit" and item_id == ADENA:
                s.pay(amount + DEPOSIT_FEE)
                self.stored += amount
            elif kind == "deposit":
                carried(item_id)["count"] -= amount
                s.pay(DEPOSIT_FEE)
                self.things[item_id] = self.things.get(item_id, 0) + amount
            elif self.leader and item_id == ADENA:
                s.pay(-amount)
                self.stored -= amount
            elif self.leader:
                carried(item_id)["count"] += amount
                self.things[item_id] -= amount

        s.on_send = on_send
        return {"items": items, "kind": kind, "received": time.time()}


class BankTest(unittest.TestCase):
    """The clan warehouse: members give, the leader takes."""

    def bank(self, adena: int, stored: int = 0, leader: bool = True) -> tuple[ClanBank, FakeSession, FakeTrader]:
        s = FakeSession(adena=adena)
        trader = FakeTrader(s, stored, leader)
        return ClanBank(s, Walk(None), trader), s, trader

    def test_give(self):
        bank, s, trader = self.bank(100000)
        self.assertEqual(bank.give(40000), 40000)
        self.assertEqual((s.adena, trader.stored, trader.opened), (100000 - 40000 - DEPOSIT_FEE, 40000,
                                                                    [("deposit", True)]))
        left = s.adena
        self.assertEqual(bank.give(10 ** 9), left - DEPOSIT_FEE)  # never more than it has
        self.assertEqual(s.adena, 0)

    def test_leader_looks_and_takes(self):
        bank, s, trader = self.bank(1000, stored=700000)
        self.assertEqual(bank.look(), 700000)
        self.assertEqual(bank.take(650000), 650000)
        self.assertEqual((s.adena, bank.adena), (651000, 50000))

    def test_things_and_adena_in_one_go(self):
        s = FakeSession(adena=50000, items={8175: 10, 1870: 5})
        trader = FakeTrader(s, 0, True)

        def warehouse(_npc, _kind, clan=False):
            def on_send(packet: bytes):
                for n in range(struct.unpack_from("<i", packet, 3)[0]):
                    oid, count = struct.unpack_from("<ii", packet, 7 + 8 * n)
                    item = next(i for i in s.char.items if i["object_id"] == oid)
                    item["count"] -= count
                s.pay(2 * DEPOSIT_FEE)

            s.on_send = on_send
            return {"items": [dict(i) for i in s.char.items], "kind": "deposit", "received": time.time()}

        trader._warehouse = warehouse
        bank = ClanBank(s, Walk(None), trader)
        self.assertEqual(bank.put({ADENA: 30000, 8175: 4, 999: 1}), {ADENA: 30000, 8175: 4})
        self.assertEqual((s.adena, s.item_count(8175), s.item_count(1870)), (20000 - 2 * DEPOSIT_FEE, 6, 5))
        self.assertEqual(bank.put({999: 1}), {})
        self.assertIn("nothing of it", bank.refusal)

    def test_what_lies_there(self):
        bank, _, _ = self.bank(1000, stored=5000)
        self.assertEqual((bank.stock(), bank.adena), ({ADENA: 5000}, 5000))
        self.assertEqual(self.bank(1000)[0].stock(), {})

    def test_things_for_the_clans_level(self):
        """A member puts a Blood Mark in; the leader sees it and takes it out."""
        s = FakeSession(adena=1000, items={BLOOD_MARK: 1})
        trader = FakeTrader(s)
        member = ClanBank(s, Walk(None), trader)
        self.assertEqual(member.give_item(BLOOD_MARK), 1)
        self.assertEqual((s.item_count(BLOOD_MARK), trader.things, s.adena), (0, {BLOOD_MARK: 1}, 1000 - DEPOSIT_FEE))
        self.assertEqual(member.give_item(BLOOD_MARK), 0)
        boss = FakeSession(adena=0)
        trader.session = boss
        bank = ClanBank(boss, Walk(None), trader)
        self.assertEqual(bank.look(), 0)
        self.assertEqual(bank.items, {BLOOD_MARK: 1})
        self.assertEqual(bank.take_item(BLOOD_MARK), 1)
        self.assertEqual((boss.item_count(BLOOD_MARK), bank.items[BLOOD_MARK]), (1, 0))
        self.assertEqual(bank.take_item(BLOOD_MARK), 0)

    def test_a_freightman_keeps_nothing_for_a_clan(self):
        """2026-12-27: gifts in Dion and Gludio failed at Aldo and Ballin, freightmen; the next keeper has the warehouse."""
        aldo, keeper = 30057, 30058
        bank, s, trader = self.bank(1000, stored=5000)
        real, asked = trader._warehouse, []

        def warehouse(npc_id, kind, clan=False):
            asked.append(npc_id)
            trader.warehouse_asked = npc_id != aldo
            if npc_id == aldo:
                trader.no_clan_warehouse.add(aldo)
                return None
            return real(npc_id, kind, clan)

        trader._warehouse = warehouse
        town = [aldo, keeper]
        bank.traveller.nearest_type = lambda _type, exclude=frozenset(): next((n for n in town if n not in exclude), None)
        self.assertEqual((bank.look(), asked), (5000, [aldo, keeper]))
        self.assertEqual((bank.give(500), asked[2:]), (500, [keeper]))
        town.remove(keeper)  # a town with a freightman only: not an empty warehouse
        self.assertIsNone(bank.look())
        self.assertIsNone(bank.stock())
        self.assertEqual(bank.adena, 5500)

    def test_a_keeper_that_was_not_reached_is_no_empty_warehouse(self):
        """2026-12-27: the leader looked from the Dragon Valley, did not get to Valkon and took 1.1M adena for none."""
        bank, _, trader = self.bank(1000, stored=5000)
        self.assertEqual(bank.look(), 5000)
        trader._warehouse, trader.warehouse_asked = lambda *a, **k: None, False
        self.assertIsNone(bank.look())
        self.assertEqual(bank.give(500), 0)
        self.assertEqual(bank.adena, 5000)

    def test_empty_warehouse_and_a_member_that_may_not_take(self):
        bank, _, _ = self.bank(1000)
        self.assertEqual(bank.look(), 0)
        self.assertEqual(bank.take(100), 0)
        bank, s, _ = self.bank(1000, stored=5000, leader=False)
        self.assertEqual(bank.take(100), 0)
        self.assertIn("only the leader", bank.refusal)


AUCTION_ROWS = "".join(
    f'<tr><td>{place}</td><td><a action="bypass -h npc_{NPC}_bidding {i}">{name}</a></td><td>27/12/2026 20:00</td>'
    f"<td>{bid}</td></tr>" for i, name, place, bid in (
        (22, "Moonstone Hall", "Gludio", 20000000), (31, "The Golden Chamber", "Dion", 8000000)))


def auction_page(name: str, **values) -> Dialog:
    html = (DATA / "html" / "auction" / name).read_text(encoding="utf-8")
    for key, value in values.items():
        html = html.replace(f"%{key}%", str(value))
    return dialog(html)


class HallTest(unittest.TestCase):
    """The hall auction: the list, a bid, a refusal."""

    def test_list(self):
        halls = parse_auctions(f"<table>{AUCTION_ROWS}</table>")
        self.assertEqual([(h.id, h.name, h.min_bid, h.place) for h in halls],
                         [(22, "Moonstone Hall", 20000000, "Gludio"), (31, "The Golden Chamber", 8000000, "Dion")])

    def hall(self, bank: int, takes: bool = True) -> tuple[HallDesk, Master]:
        s = FakeSession()
        state = {"bid": 0}

        def server(command: str):
            what, _, rest = command.partition(" ")
            if f"_{what}" not in s.dialog.html:
                return None  # the server drops a link that the page it showed last does not have
            if what == "list":
                return auction_page("AgitAuctionList.htm", itemsField=AUCTION_ROWS, AGIT_LINK_BACK="bypass -h x")
            if what == "bidding":
                return auction_page("AgitAuctionInfo.htm", AGIT_LEASE=500000,
                                    AGIT_LINK_RE=f"bypass -h npc_{NPC}_bid1 {rest}", AGIT_LINK_BACK="bypass -h x",
                                    AGIT_LINK_BIDLIST="bypass -h y")
            if what == "bid1":
                html = (DATA / "html" / "auction" / "AgitBid1.htm").read_text(encoding="utf-8")
                html = html.replace("npc_%objectId%_bid", f"npc_{NPC}_bid {rest}")
                return dialog(html.replace("%PLEDGE_ADENA%", str(bank)).replace("%AGIT_AUCTION_MINBID%", "8000000"))
            if what == "bid":
                state["bid"] = int(rest.split()[1]) if takes else 0
                return s.dialog
            if what == "selectedItems":
                return auction_page("AgitBidInfo.htm", AGIT_NAME="The Golden Chamber",
                                    AGIT_AUCTION_MYBID=state["bid"]) if state["bid"] else None
            return None

        master = Master(s, server)
        first = dialog((DATA / "html" / "auction" / "auction.htm").read_text(encoding="utf-8"))
        walk = Walk(first)

        def visit(npc_id: int, **_):
            s.dialog = first
            return first

        walk.visit = visit
        return HallDesk(s, walk, master), master

    def test_look_and_afford(self):
        hall, _ = self.hall(bank=12000000)
        self.assertEqual([a.id for a in hall.look()], [31, 22])
        self.assertFalse(hall.stale())
        self.assertEqual(hall.affordable(12000000).id, 31)
        self.assertIsNone(hall.affordable(8100000))  # the bid alone leaves nothing for the lease

    def test_bid(self):
        hall, master = self.hall(bank=12000000)
        auction = Auction(31, "The Golden Chamber", 8000000)
        self.assertTrue(hall.bid(auction, 8000000))
        self.assertIn(f"npc_{NPC}_bid 31 8000000", master.clicked)
        self.assertEqual((hall.bid_on["auction"], hall.bid_on["amount"], auction.lease), (31, 8000000, 500000))
        self.assertEqual(hall.own_bid(), {"name": "The Golden Chamber", "amount": 8000000})
        hall.bid_on = {}  # started again: the auctioneer tells it
        hall.look()
        self.assertEqual((hall.bid_on["name"], hall.bid_on["amount"]), ("The Golden Chamber", 8000000))

    def test_bid_refused(self):
        hall, master = self.hall(bank=5000000)
        self.assertFalse(hall.bid(Auction(31, "The Golden Chamber", 8000000), 8000000))
        self.assertIn("the clan has 5000000", hall.refusal)
        self.assertFalse(any("_bid 31 " in c for c in master.clicked))  # no bid the server would only refuse
        hall, _ = self.hall(bank=12000000, takes=False)
        self.assertFalse(hall.bid(Auction(31, "The Golden Chamber", 8000000), 8000000))
        self.assertEqual(hall.bid_on, {})


class DeskTest(unittest.TestCase):
    """What the desk offers a founder, a member and a leader, and its steps."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def desk(self, s: FakeSession, who: Persona = BOSS, server=None, stored: int = 0, things=None) -> ClanDesk:
        master = Master(s, server)
        self.trader = FakeTrader(s, stored, things=things)
        desk = ClanDesk(s, "agent1", who, Walk(village_master()), master, self.trader,
                        file_record(Path(self.folder.name) / "agent1.json"), reserve=50000, rng=random.Random(2))
        desk.master = master
        return desk

    @staticmethod
    def steps(desk: ClanDesk) -> dict[str, float]:
        return {step[1]: score for step, score in desk.options()}

    def test_a_founder_founds_and_a_follower_does_not(self):
        self.assertIn("create", self.steps(self.desk(FakeSession(level=30))))
        self.assertEqual(self.steps(self.desk(FakeSession(level=12))), {})  # not yet
        self.assertEqual(self.steps(self.desk(FakeSession(level=30), persona())), {})
        invited = FakeSession(level=30)
        invited.clan.invite = {"clan": "Hawks", "requester_id": 5, "pledge_type": 0}
        self.assertEqual(self.steps(self.desk(invited)), {})  # first the invitation it has

    def test_no_master_found_is_tried_again_soon(self):
        """A village master not found (a late answer of the knowledge service) closes the step for minutes, not an hour."""
        desk = self.desk(FakeSession(level=30))
        desk.office.master = lambda: None
        self.assertFalse(desk.run("create"))
        self.assertEqual(desk.refusal, NO_MASTER)
        now = time.time()
        self.assertFalse(desk._open("create", now + NO_MASTER_AGAIN_S - 5))
        self.assertTrue(desk._open("create", now + NO_MASTER_AGAIN_S + 5))
        self.assertLess(NO_MASTER_AGAIN_S, AGAIN_S)

    def test_founding_writes_the_charter(self):
        s = FakeSession(level=30)
        named = []

        def server(command: str):
            named.append(command.split()[1])
            in_clan(s)
            s.clan.name = named[-1]

        desk = self.desk(s, server=server)
        self.assertTrue(desk.run("create"))
        self.assertTrue(named[0].isalnum())
        self.assertEqual(desk.memory.current["clan"], named[0])
        self.assertTrue(desk.memory.charter["kind"])
        self.assertTrue(desk.brief()["leader"])
        # the new leader sets what the ranks may do, each rank its own
        self.assertEqual(max(self.steps(desk).items(), key=lambda kv: kv[1])[0], "ranks")
        s.sent.clear()
        self.assertTrue(desk.run("ranks"))
        self.assertEqual(s.sent, [packets.build_pledge_power(grade, int(mask)) for grade, mask in RANK_PRIVILEGES.items()])
        self.assertNotIn("ranks", self.steps(desk))

    def test_leader_raises_the_level_with_the_clans_adena(self):
        s = FakeSession(level=40, adena=100000, sp=150000)
        in_clan(s)
        s.clan.level = 1
        desk = self.desk(s, server=lambda command: setattr(s.clan, "level", s.clan.level + 1), stored=2450000)
        desk.memory.joined("Wolves")
        desk.memory.current["ranks_set"] = True
        self.assertEqual(set(self.steps(desk)), {"bank"})  # it does not know yet what the clan has
        self.assertTrue(desk.run("bank"))
        self.assertIn("level_up", self.steps(desk))
        self.assertTrue(desk.run("level_up"))
        self.assertEqual((s.clan.level, s.adena), (2, 2500000))  # 2400000 taken out; the server takes the price itself

    def test_the_leader_calls_for_adena_and_a_member_gives_more(self):
        s = FakeSession(level=40, adena=100000, sp=150000)
        in_clan(s)
        s.clan.level = 1
        boss = self.desk(s, stored=400000)
        boss.memory.joined("Wolves")
        boss.run("bank")
        call = boss.brief()["call"]
        self.assertEqual(call, {"kind": "adena", "amount": 2000000, "level": 2, "item": 0})
        self.assertEqual(boss.brief()["next"], "adena")
        # a member that gave an hour ago gives again when the leader calls, and more than by itself
        m = FakeSession(name="Mira", level=30, adena=900000)
        in_clan(m, leader="Aldric")
        m.clan.level = 1
        member = self.desk(m, persona(agreeableness=0.8, conscientiousness=0.8, social=0.8, teamplay=0.8))
        member.watch()
        usual = member.choice.gift(m.adena, member.reserve, time.time())
        member.memory.gave(1000, time.time() - 3600)
        self.assertNotIn("give", self.steps(member))
        self.assertFalse(boss.called(call))  # the leader takes no call
        self.assertTrue(member.called(call))
        self.assertEqual(member.brief()["call"], call)
        self.assertIn("give", self.steps(member))
        self.assertTrue(member.run("give"))
        self.assertGreater(self.trader.stored, usual)
        member.kept = lambda: 900_000  # it saves for its work
        self.assertEqual(member.choice.gift(900000, member.reserve, time.time()), 0)
        member.kept = lambda: 0
        self.assertLess(m.adena, 900000 - usual)
        self.assertGreaterEqual(m.adena, member.reserve)
        self.assertNotIn("give", self.steps(member))  # not again at once
        # the clan has the level: the call is over
        m.clan.level = 2
        self.assertNotIn("call", member.brief())

    def test_the_clans_data_are_asked_for_when_the_alliance_changes(self):
        """A clan taken into an alliance: the members see its id on themselves only."""
        s = FakeSession(name="Mira")
        in_clan(s, leader="Aldric")
        member = self.desk(s)
        now = time.time()
        member.watch(now)
        self.assertEqual(s.sent, [])
        s.char.ally_id = 3
        member.watch(now + 10)
        member.watch(now + 20)
        self.assertEqual(s.sent, [packets.build_request_pledge_member_list()])
        s.clan.ally_id = 3
        member.watch(now + 200)
        self.assertEqual(len(s.sent), 1)

    def test_a_graduate_of_the_academy_is_not_expelled(self):
        for circlet, why, opinion in ((1, "graduated", 1), (0, "expelled", -1)):
            s = FakeSession(name="Mira", level=40, items={8181: 1} if circlet else None)
            in_clan(s, leader="Aldric")
            s.clan.members["mira"] = ClanMember("Mira", 40, 0, packets.PLEDGE_ACADEMY, True)
            member = self.desk(s)
            member.memory = ClanMemory("Mira", file_record(Path(self.folder.name) / f"{why}.json"))
            member.watch()
            name = s.clan.name
            s.clan = ClanState()
            member.watch()
            self.assertEqual(member.memory.history[-1]["why"], why)
            self.assertGreater(member.memory.opinion(name) * opinion, 0)
            self.assertEqual(member.memory.can_join(), bool(circlet))

    def test_nobody_is_called_for_a_day_after_an_expulsion(self):
        s = FakeSession(name="Aldric", level=45)
        in_clan(s, leader="Aldric")
        boss = self.desk(s)
        now = time.time()
        boss.watch(now)
        self.assertTrue(boss.brief()["recruits"])
        s.system_messages = [(now, 231)]
        boss.watch(now + 1)
        self.assertFalse(boss.brief()["recruits"])
        s.system_messages.append((now + 3600.0, 231))  # a refused invitation doesn't start the day again
        boss.watch(now + 3601)
        self.assertFalse(boss.memory.takes_new(now + 86399.0))
        self.assertTrue(boss.memory.takes_new(now + 86401.0))
        self.assertFalse(ClanMemory(boss.memory.agent, boss.memory.record).takes_new(now + 2))  # kept over a restart

    def test_a_call_heard_before_the_member_list(self):
        """The leader calls the moment somebody joins: the list of members comes later, and nobody was thrown out."""
        m = FakeSession(name="Mira", level=30, adena=900000)
        in_clan(m, leader="Aldric")
        m.clan.level = 1
        member = self.desk(m)
        listed, m.clan.listed_at = m.clan.listed_at, 0.0
        call = {"kind": "adena", "amount": 2000000, "level": 2, "item": 0}
        self.assertTrue(member.called(call))
        m.clan.listed_at = listed
        member.watch()
        self.assertEqual(member.memory.current["clan"], m.clan.name)
        self.assertEqual(member.brief()["call"], call)
        self.assertEqual(member.memory.history, [])
        member.memory.current = {"call": call}  # as an older version saved it
        member.memory.left("expelled")
        self.assertEqual((member.memory.current, member.memory.history), ({}, []))

    def test_leader_looks_into_the_warehouse_when_told(self):
        s = FakeSession(level=45, adena=5000)
        in_clan(s)
        s.clan.level = 1
        boss = self.desk(s, stored=1000)
        boss.memory.joined("Wolves")
        boss.memory.current["ranks_set"] = True
        self.assertGreater(self.steps(boss)["bank"], 0.5)  # its call is out: sooner than usual
        boss.run("bank")
        self.assertNotIn("bank", self.steps(boss))
        self.assertTrue(boss.told_of_gift(time.time() + 1))
        self.assertGreater(self.steps(boss)["bank"], 0.6)

    def test_blood_mark_for_the_third_level(self):
        """The leader calls for the Blood Mark, a member that has one brings it, the leader takes it and levels."""
        s = FakeSession(level=45, adena=5000, sp=400000)
        in_clan(s)
        s.clan.level = 2
        boss = self.desk(s, server=lambda command: setattr(s.clan, "level", s.clan.level + 1), stored=1000)
        boss.memory.joined("Wolves")
        boss.memory.current["ranks_set"] = True
        boss.run("bank")
        call = boss.brief()["call"]
        self.assertEqual(call, {"kind": "item", "amount": 1, "level": 3, "item": BLOOD_MARK})
        self.assertEqual(boss.wanted(), {})  # level 45: the Blood Queens (60) are not for it
        s.char.level = 58
        self.assertIn(BLOOD_MARK, boss.wanted())
        warehouse = self.trader
        m = FakeSession(name="Mira", level=61, adena=50000)
        in_clan(m, leader="Aldric")
        m.clan.level = 2
        member = self.desk(m, persona(agreeableness=0.8, conscientiousness=0.8, social=0.8, teamplay=0.8))
        member.watch()
        self.assertEqual(member.wanted(), {})
        member.called(call)
        self.assertIn(BLOOD_MARK, member.wanted())  # it would hunt where the thing drops
        self.assertLess(member.wanted()[BLOOD_MARK], boss.wanted()[BLOOD_MARK])
        self.assertNotIn("bring", self.steps(member))
        m.char.items.append({"item_id": BLOOD_MARK, "count": 1, "object_id": 6000 + BLOOD_MARK})
        self.assertEqual(member.wanted(), {})  # it has one
        self.assertIn("bring", self.steps(member))
        self.assertTrue(member.run("bring"))
        self.assertEqual(self.trader.things, {BLOOD_MARK: 1})
        # the leader looks into the warehouse sooner than usual, sees the mark and raises the level
        warehouse.things, warehouse.session = self.trader.things, s
        boss.bank.trader = warehouse
        boss.bank.seen_at -= 3600
        self.assertIn("bank", self.steps(boss))
        self.assertTrue(boss.run("bank"))
        self.assertEqual(boss.missing(), {})
        self.assertIn("level_up", self.steps(boss))
        self.assertTrue(boss.run("level_up"))
        self.assertEqual((s.clan.level, s.item_count(BLOOD_MARK)), (3, 1))  # the server takes the mark itself

    def test_an_order_that_comes_during_a_part_is_kept(self):
        """2026-12-27: the way to the statue ended after the leader's order for the herb, and took the order away."""
        s = FakeSession(name="Mira", level=52)
        s.quests = {}
        in_clan(s, leader="Aldric")
        s.clan.level = 3
        member = self.desk(s)
        member.memory.joined("Wolves")
        herb = {"quest": 501, "part": "herb", "monster": 20685}

        def errand(part, monster=0):
            if part == "symbol":
                member.sent(herb)
            return ""

        member.proof = SimpleNamespace(errand=errand, refusal="", holds=lambda: 0)
        member.sent({"quest": 501, "part": "symbol"}, time.time() - 60)
        member.run("errand")
        self.assertEqual(member.memory.current["errand"]["part"], "herb")
        member.run("errand")
        self.assertNotIn("errand", member.memory.current)
        self.assertTrue(member.sent({"quest": 501, "part": "herb", "monster": 20644}))
        self.assertIsNotNone(member.errand())
        s.clan.level = 4  # the quest is over: nobody waits for the leader at its places
        self.assertIsNone(member.errand())

    def test_a_part_that_cannot_be_done_is_closed_for_long(self):
        """2026-12-28: a member tried 171 times in an hour, every 20 seconds, and did nothing else."""
        s = FakeSession(name="Mira", level=50)
        s.quests = {}
        in_clan(s, leader="Aldric")
        s.clan.level = 3
        member = self.desk(s)
        member.memory.joined("Wolves")
        herb = {"quest": 501, "part": "herb", "monster": 20685}
        member.proof = SimpleNamespace(errand=lambda part, monster=0: part, refusal="no herb yet", stuck=False,
                                       holds=lambda: 0, brief=lambda leader: {}, gave=lambda: True, herb=lambda: 0)
        self.assertTrue(member.sent(herb))
        for _ in range(5):  # not yet is not never
            member.run("errand")
        self.assertIsNotNone(member.errand())
        self.assertEqual(member.brief()["pressing"], "errand")
        member.proof.stuck = True
        for _ in range(ERRAND_TRIES):
            self.assertIsNotNone(member.errand())
            member.run("errand")
        self.assertIsNone(member.errand())
        self.assertEqual(member.brief()["errand_closed"]["monster"], 20685)
        self.assertNotIn("pressing", member.brief())
        self.assertFalse(member.sent(herb))
        self.assertTrue(member.sent({**herb, "monster": 20644}))
        self.assertTrue(member.sent(herb, time.time() + ERRAND_CLOSED_S + 1))

    def test_a_part_it_dies_at_is_left_alone(self):
        """2026-12-28: one died five times at the shamans in an hour, five others eight times each on their way to the giants."""
        for quest, level, part, again, other in ((501, 3, "herb", {"monster": 20685}, {"monster": 20644}),
                                                 (503, 4, "eggs", {"monster": 20243}, {"part": "muster", "monster": 20654})):
            s = FakeSession(name="Mira", level=60)
            s.quests = {}
            in_clan(s, leader="Aldric")
            s.clan.level = level
            member = self.desk(s)
            member.memory.joined("Wolves")
            member.fighter = SimpleNamespace(deaths=4)  # those of before are none of it
            went = []

            def errand(part, monster=0):
                went.append(part)
                member.fighter.deaths += 2
                self.assertEqual(step.called_off(), len(went) > 1)  # it ends a long hunt too
                return part

            step = SimpleNamespace(errand=errand, refusal="not found", stuck=False, holds=lambda: 0, brief=lambda leader: {},
                                   gave=lambda: False, herb=lambda: 0)
            setattr(member, "proof" if quest == 501 else "ambition", step)
            order = {"quest": quest, "part": part, "monster": 20685 if quest == 501 else 0}
            self.assertTrue(member.sent(order))
            for _ in range(2):
                self.assertIsNotNone(member.errand(), went)
                member.run("errand")
            self.assertIsNone(member.errand())
            closed = member.brief()["errand_closed"]
            self.assertEqual((closed["part"], closed["deaths"]), (part, 4))
            self.assertGreaterEqual(4, ERRAND_DEATHS)
            self.assertFalse(member.sent({**order, **again}))  # whichever of the dragons
            self.assertTrue(member.sent({**order, **other}))
            self.assertTrue(member.sent(order, time.time() + ERRAND_CLOSED_S + 1))

    def test_deaths_with_the_party_do_not_end_the_muster(self):
        s = FakeSession(name="Mira", level=60)
        s.quests = {}
        in_clan(s, leader="Aldric")
        s.clan.level = 4
        member = self.desk(s)
        member.memory.joined("Wolves")
        member.fighter = SimpleNamespace(deaths=0)

        def errand(part, monster=0):
            member.fighter.deaths += 9
            return part

        member.ambition = SimpleNamespace(errand=errand, refusal="", brief=lambda leader: {})
        self.assertTrue(member.sent({"quest": 503, "part": "muster", "monster": 20654}))
        member.run("errand")
        self.assertEqual(member.errand()["part"], "muster")
        self.assertIn("mates", member.brief()["errand"])
        self.assertTrue(member.sent({"quest": 503, "part": "later"}))
        self.assertIsNone(member.errand())

    def test_where_the_leader_hunts_is_no_new_order(self):
        s = FakeSession(name="Mira", level=60)
        s.quests = {}
        in_clan(s, leader="Aldric")
        s.clan.level = 4
        member = self.desk(s)
        member.memory.joined("Wolves")
        eggs, seen = {"quest": 503, "part": "eggs"}, []

        def errand(part, monster=0):
            quest = member.ambition
            seen.append((quest.place(), quest.called_off()))
            member.sent({**eggs, "x": 114554, "y": 109986})
            seen.append((quest.place(), quest.called_off()))
            return ""

        member.ambition = SimpleNamespace(errand=errand, refusal="", holds=lambda: 0)
        member.sent(eggs)
        member.run("errand")
        self.assertEqual(seen, [(None, False), ((114554, 109986), False)])

    def test_the_list_sent_anew_does_not_call_a_hunt_off(self):
        """2026-12-28: a rank given to somebody broke off the hunt for a herb, three times in 25 minutes."""
        s = FakeSession(name="Mira", level=50)
        s.quests = {}
        in_clan(s, leader="Aldric")
        s.clan.level = 3
        member = self.desk(s)
        member.memory.joined("Wolves")
        seen = []

        def errand(part, monster=0):
            seen.append(member.proof.called_off())
            s.clan._leave(time.time())  # "delete all", the list follows
            seen.append(member.proof.called_off())
            s.clan.left_at -= 60.0  # it did not: out of the clan
            seen.append(member.proof.called_off())
            return part

        member.proof = SimpleNamespace(errand=errand, refusal="", holds=lambda: 0)
        member.sent({"quest": 501, "part": "herb", "monster": 20685})
        member.run("errand")
        self.assertEqual(seen, [False, False, True])

    def test_the_clans_quest_is_a_step_of_the_leader_and_an_errand_of_a_member(self):
        s = FakeSession(level=52, adena=50000, sp=1500000)
        s.quests = {}
        in_clan(s, members=(("Mira", 5, True), ("Kael", 5, True)))
        s.clan.level = 3
        for member in s.clan.members.values():
            member.level = 50
        boss = self.desk(s)
        boss.memory.joined("Wolves")
        boss.memory.current["ranks_set"] = True
        boss.proof = AllianceProof(s, None, None, None)
        self.assertNotIn("quest", self.steps(boss))  # two members: the statue wants three
        s.clan.members["bran"] = ClanMember("Bran", 44, 0, packets.PLEDGE_MAIN, True, grade=5)
        self.assertNotIn("quest", self.steps(boss))  # no match for the shamans of 49 to 55
        s.clan.members["bran"].level = 49
        self.assertAlmostEqual(self.steps(boss)["quest"], 0.55)
        self.assertEqual(boss.brief()["quest"], {"id": 501, "stage": "start", "symbols": 0, "anew_at": 0.0})
        boss.proof.anew_at = time.time() - 60  # given up after a death, to be begun anew: the clan waits
        self.assertAlmostEqual(self.steps(boss)["quest"], UNDER_WAY)
        self.assertEqual(boss.pressing(), "quest")
        boss.proof.anew_at = 0.0
        self.assertEqual(boss.pressing(), "")
        s.quests[501] = 2  # under way: nothing else comes first
        self.assertAlmostEqual(self.steps(boss)["quest"], UNDER_WAY)
        self.assertEqual(boss.brief()["quest"]["stage"], "symbols")
        now = time.time()
        self.assertEqual(boss.pressing(now), "quest")
        self.assertEqual(boss.pressing(now + 7000), "")  # nobody came: it goes on with its life
        s.quests[501] = 3
        self.assertEqual(boss.pressing(now + 7001), "quest")
        s.quests = {}
        s.char.items.append({"item_id": 3874, "count": 1, "object_id": 9874})  # the proof: the level before the market
        self.assertEqual(boss.missing(), {})
        self.assertEqual(boss.pressing(), "level_up")
        boss._failed["level_up"] = time.time()
        self.assertEqual(boss.pressing(), "")
        s.clan.level = 4
        self.assertNotIn("quest", self.steps(boss))
        # a member takes the part it is sent on, and one that carries a symbol is on its way without being told
        m = FakeSession(name="Mira", level=45, adena=1000)
        m.quests = {}
        in_clan(m, leader="Aldric")
        m.clan.level = 3
        member = self.desk(m, persona())
        member.watch()
        member.proof = AllianceProof(m, None, None, None)
        self.assertNotIn("errand", self.steps(member))
        self.assertEqual(member.pressing(), "")
        self.assertFalse(boss.sent({"quest": 501, "part": "symbol"}))  # the leader takes no errand
        self.assertTrue(member.sent({"quest": 501, "part": "herb", "monster": 20644}))
        self.assertIn("errand", self.steps(member))
        self.assertEqual(member.pressing(), "errand")
        self.assertEqual(member.brief()["errand"]["monster"], 20644)
        member.memory.current.pop("errand")
        m.char.items.append({"item_id": 3837, "count": 1, "object_id": 9837})
        self.assertEqual((member.errand()["part"], member.brief()["errand"]["holds"]), ("deliver", 3837))
        self.assertNotIn("gave_symbol", member.brief())
        m.quests = {501: 1}
        self.assertTrue(member.brief()["gave_symbol"])

    def test_a_leader_saves_for_the_first_level_and_its_members_hand_it_adena(self):
        """A clan of level 0 has no warehouse: the price stays out of the leader's shops, the members give by trade."""
        s = FakeSession(level=30, adena=642000, sp=30000)
        in_clan(s)
        boss = self.desk(s)
        boss.memory.joined("Wolves")
        self.assertEqual(boss.saving(), (650000, 20000))  # gear and skills get what is above the price
        self.assertIsNone(boss.brief().get("call"))  # 8 000 is not worth a call
        s.char.items[0]["count"] = 300000
        self.assertEqual(boss.brief()["call"], {"kind": "adena", "amount": 350000, "level": 1, "item": 0})
        m = FakeSession(name="Mira", level=30, adena=900000)
        in_clan(m, leader="Aldric")
        member = self.desk(m, persona(agreeableness=0.8, conscientiousness=0.8, social=0.8, teamplay=0.8))
        member.memory.joined("Wolves")
        self.assertNotIn("hand", member.brief())  # nobody asked
        self.assertTrue(member.called(boss.brief()["call"]))
        hand = member.brief()["hand"]
        self.assertTrue(5000 <= hand <= 175000, hand)
        self.assertNotIn("give", self.steps(member))  # no warehouse to go to
        self.assertTrue(member.run("handed", adena=hand))
        self.assertEqual(member.memory.current["given"], hand)
        self.assertNotIn("hand", member.brief())  # not again at once
        self.assertFalse(member.run("handed"))
        # with the price in its purse the leader raises the clan, and from then on its purse is its own
        s.char.items[0]["count"] = 650000
        self.assertEqual(boss.saving(), (650000, 20000))
        self.assertIn("level_up", self.steps(boss))
        s.clan.level = 1
        self.assertEqual(boss.saving(), (0, 0))
        s.char.sp = 90000  # ... but for the SP when nothing else is missing
        boss.bank.adena = 2500000
        self.assertEqual(boss.saving(), (0, 100000))
        member_s = FakeSession(name="Mira", level=30, adena=900000)
        in_clan(member_s, leader="Aldric")
        self.assertEqual(self.desk(member_s).saving(), (0, 0))  # a member saves nothing for the clan

    def test_who_is_about_to_found_a_clan_saves_for_its_level(self):
        """2026-12-28: a founder bought gear for 121 000 of its 247 000 adena, and founded the clan three minutes later."""
        leads = persona(status=0.95, extraversion=0.9, conscientiousness=0.8, teamplay=0.8, social=0.8)
        self.assertEqual(self.desk(FakeSession(level=32, adena=247000), leads).saving(), (650000, 20000))
        self.assertEqual(self.desk(FakeSession(level=12, adena=247000), leads).saving(), (0, 0))
        self.assertEqual(self.desk(FakeSession(level=32, adena=247000), persona(status=0.2, extraversion=0.2)).saving(), (0, 0))

    def test_saved_adena_and_sp_are_not_spent_on_gear_and_skills(self):
        from l2_agent.skills import SkillTrainer
        s = FakeSession(level=30, sp=30000)
        trainer = SkillTrainer(s, None, None)
        self.assertEqual(trainer.spare_sp(), 30000)
        trainer.kept_sp = lambda: 20000
        self.assertEqual(trainer.spare_sp(), 10000)
        trainer.kept_sp = lambda: 50000
        self.assertEqual(trainer.spare_sp(), 0)
        self.assertEqual(ClanGrowth().saved(8, {"level": 8}, 0, 0), (0, 0))
        self.assertEqual(ClanGrowth().saved(2, {"item": BLOOD_MARK, "sp": 9}, 0, 350000), (0, 0))

    def test_no_call_for_little_and_for_a_quests_reward(self):
        growth = ClanGrowth()
        self.assertEqual(growth.need(0, {"adena": 600000}).level, 1)  # no warehouse yet: by hand
        self.assertIsNone(growth.need(1, {"adena": 5000}))  # not worth a call
        self.assertIsNone(growth.need(3, {"item": 3874, "quest": 501}))
        self.assertIsNone(growth.need(5, {"reputation": 100, "members": 3}))
        self.assertEqual(growth.need(1, {"adena": 600000, "sp": 5}).kind, "adena")
        self.assertEqual([growth.step(level, missing) for level, missing in (
            (1, {}), (1, {"adena": 5, "sp": 5}), (3, {"item": 3874, "quest": 501, "sp": 1}), (2, {"item": BLOOD_MARK}),
            (1, {"sp": 9}), (5, {"members": 2}), (8, {"level": 8}))],
            ["level_up", "adena", "quest", "item", "sp", "members", "top"])

    def test_a_clan_of_level_0_has_no_warehouse(self):
        """The server answers "only clans of level 1 or higher can use a clan warehouse" (seen live 2026-12-27)."""
        s = FakeSession(level=32, adena=900000, sp=1000)
        in_clan(s)
        s.clan.level = 0
        desk = self.desk(s, stored=600000)
        desk.memory.joined("Wolves")
        desk.memory.current["ranks_set"] = True
        self.assertEqual(self.steps(desk), {})
        for step in ("give", "bank"):
            self.assertFalse(desk.run(step))
            self.assertIn("level 1", desk.refusal)
        s = FakeSession(level=32, adena=100, sp=30000)
        in_clan(s)
        desk = self.desk(s, stored=600000)
        self.assertFalse(desk.run("level_up"))
        self.assertIn("level 1", desk.refusal)

    def test_member_gives_and_cannot_lead(self):
        s = FakeSession(name="Mira", level=30, adena=900000)
        in_clan(s, leader="Aldric")
        s.clan.level = 1
        desk = self.desk(s, persona(agreeableness=0.8, conscientiousness=0.8, social=0.8, teamplay=0.8))
        self.assertEqual(set(self.steps(desk)), {"give"})
        self.assertTrue(desk.run("give"))
        self.assertGreater(desk.memory.current["given"], 0)
        self.assertNotIn("give", self.steps(desk))  # not again at once
        self.assertFalse(desk.run("ranks"))
        self.assertFalse(desk.may(Privilege.INVITE_MEMBER))
        s.char.clan_privileges = int(Privilege.INVITE_MEMBER)
        self.assertTrue(desk.may(Privilege.INVITE_MEMBER))

    def test_the_leader_asks_for_the_ranks_it_does_not_know(self):
        s = FakeSession()
        in_clan(s, members=(("Mira", 0, True), ("Kael", 3, True)))
        desk = self.desk(s)
        s.sent.clear()
        desk.watch()
        desk.watch()
        self.assertEqual(s.sent, [packets.build_request_pledge_member_power_info("Mira")])  # once, not Kael's

    def test_own_windows_are_taken_into_the_clan(self):
        s = FakeSession()
        in_clan(s)
        desk = self.desk(s)
        desk.windows = lambda: [("Morkessa", 2001)]
        self.assertIn("own", self.steps(desk))
        s.sent.clear()
        self.assertTrue(desk.run("own"))
        self.assertEqual(s.sent, [packets.build_request_join_pledge(2001, packets.PLEDGE_MAIN)])
        self.assertNotIn("own", self.steps(desk))  # asked a moment ago

    def test_leaving_and_being_expelled_are_remembered(self):
        s = FakeSession(name="Mira", level=30)
        in_clan(s, leader="Aldric")
        desk = self.desk(s, persona())
        desk.watch()
        s.on_send = lambda packet: s.clan._leave(time.time())
        self.assertTrue(desk.run("leave", why="quiet"))
        self.assertEqual((desk.memory.history[-1]["why"], desk.memory.current), ("quiet", {}))
        self.assertFalse(desk.brief()["can_join"])
        in_clan(s, leader="Aldric")
        desk.watch()
        s.clan._leave(time.time())
        desk.watch()
        self.assertTrue(desk.memory.current)  # the list may be sent anew at once
        desk.watch(time.time() + 3.0)
        self.assertEqual(desk.memory.history[-1]["why"], "expelled")

    def test_leader_cannot_leave(self):
        s = FakeSession()
        in_clan(s)
        desk = self.desk(s)
        self.assertFalse(desk.run("leave"))
        self.assertEqual(s.sent, [])

    def test_big_clan_steps(self):
        s = FakeSession(level=70, items={8166: 10})
        in_clan(s, level=6, reputation=30000,
                members=[(f"m{i}", 2 if i == 0 else 5, True) for i in range(39)])
        desk = self.desk(s)
        desk.memory.joined("Wolves")
        desk.memory.current["ranks_set"] = True
        desk.memory.charter = {"kind": "friends", "min_level": 20, "academy": True, "wants_hall": False}
        desk.leader.charter.academy = True
        desk.bank.adena, desk.bank.seen_at = 0, time.time()
        steps = self.steps(desk)
        self.assertLessEqual({"academy", "guard", "skills"}, set(steps))
        self.assertNotIn("level_up", steps)  # 80 members are far
        self.assertEqual(desk._captain(), "m0")


class CommandTest(unittest.TestCase):
    """The mind takes the clan's commands; a planner is offered them only for a clan's leader."""

    def test_commands_parse(self):
        for command in ({"kind": "clan_invite", "args": {"player": "Mira"}}, {"kind": "clan_answer", "args": {"accept": True}},
                        {"kind": "clan_rank", "args": {"player": "Mira", "grade": 2}},
                        {"kind": "clan", "args": {"step": "give", "adena": 5000}},
                        {"kind": "clan_steer", "args": {"recruit": False, "min_level": 30}},
                        {"kind": "say", "args": {"channel": "clan", "text": "привіт"}}):
            parsed = directives.parse_command({**command, "why": "test"})
            self.assertEqual(parsed.kind, command["kind"])
        with self.assertRaises(directives.CommandError):
            directives.parse_command({"kind": "clan_rank", "args": {"player": "Mira"}, "why": "test"})

    def test_planner_kinds(self):
        from l2_agent.llm import schema

        self.assertFalse(set(schema.CLAN_KINDS) & set(schema.PLAY_KINDS))
        self.assertLessEqual(set(schema.LEADER_KINDS), set(schema.CLAN_KINDS))
        self.assertIn("clan_steer {recruit?: boolean", schema.describe(schema.LEADER_KINDS))

    def test_packets(self):
        self.assertEqual(packets.build_pledge_power(3, 0x12), struct.pack("<HBiii", 15, 0xC0, 3, 2, 0x12))
        self.assertEqual(packets.build_request_join_ally(77), struct.pack("<HBi", 7, 0x82, 77))
        self.assertEqual(packets.build_answer_join_ally(False), struct.pack("<HBi", 7, 0x83, 0))
        body = bytes([packets.GameServerPacket.ASK_JOIN_ALLIANCE]) + struct.pack("<i", 77) + "Dawn".encode("utf-16-le") + b"\0\0"
        self.assertEqual(packets.parse_ask_join_ally(body), {"requester_id": 77, "ally": "Dawn"})
        clan = ClanState()
        clan.handle(packets.GameServerPacket.ASK_JOIN_ALLIANCE, body, 5.0)
        self.assertEqual(clan.ally_invite["ally"], "Dawn")


class MindTest(unittest.TestCase):
    """The clan commands of one packet, as the mind does them at once."""

    def mind(self, s: FakeSession, leader: bool = True, privileges: int = 0):
        from l2_agent.mind.mind import Mind

        in_clan(s, leader="Aldric" if leader else "Rhea", members=[("Mira", 5, True)])
        s.char.clan_privileges = privileges
        s.player_info = {2002: {"name": "Pip"}}
        s.players = {2002: (0, 0)}
        s.party = None
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        mind = Mind.__new__(Mind)
        mind.session = s
        mind.character = SimpleNamespace(clan_desk=ClanDesk(s, "agent1", BOSS, Walk(None), Master(s), FakeTrader(s),
                                                            file_record(Path(folder.name) / "agent1.json")))
        return mind

    def test_invite_needs_the_player_in_sight_the_right_and_room(self):
        s = FakeSession()
        mind = self.mind(s)
        self.assertEqual(mind._clan_fast("clan_invite", {"player": "Pip"}), (True, "asked"))
        self.assertEqual(s.sent, [packets.build_request_join_pledge(2002, packets.PLEDGE_MAIN)])
        self.assertEqual(mind._clan_fast("clan_invite", {"player": "Nobody"})[1], "player not in sight")
        self.assertEqual(mind._clan_fast("clan_invite", {"player": "Pip", "unit": -1})[1], "no room in the unit")
        member = self.mind(FakeSession(name="Mira"), leader=False)
        self.assertEqual(member._clan_fast("clan_invite", {"player": "Pip"})[1], "no right to invite")
        officer = self.mind(FakeSession(name="Mira"), leader=False, privileges=int(Privilege.INVITE_MEMBER))
        self.assertTrue(officer._clan_fast("clan_invite", {"player": "Pip"})[0])

    def test_answer(self):
        s = FakeSession()
        mind = self.mind(s)
        self.assertFalse(mind._clan_fast("clan_answer", {"accept": True})[0])
        s.clan.invite = {"clan": "Hawks", "requester_id": 5, "pledge_type": 0}
        self.assertTrue(mind._clan_fast("clan_answer", {"accept": False})[0])
        self.assertEqual((s.sent, s.clan.invite), ([packets.build_answer_join_pledge(False)], None))

    def test_the_status_keeps_the_clan_while_its_list_is_sent_anew(self):
        """Without it a member shouted that it looks for a clan after every rank given (seen live 2026-12-27)."""
        s = FakeSession()
        mind = self.mind(s)
        self.assertEqual(mind._clan_status()["clan"]["name"], "Wolves")
        s.clan._leave(time.time())
        self.assertEqual(mind._clan_status()["clan"]["name"], "Wolves")
        s.clan.left_at -= 3.0
        self.assertIsNone(mind._clan_status()["clan"])

    def test_rank_expel_steer(self):
        s = FakeSession()
        mind = self.mind(s)
        self.assertTrue(mind._clan_fast("clan_rank", {"player": "mira", "grade": 2})[0])
        self.assertTrue(mind._clan_fast("clan_expel", {"player": "Mira"})[0])
        self.assertEqual(s.sent, [packets.build_pledge_set_member_power_grade("Mira", 2),
                                  packets.build_pledge_power(2, int(RANK_PRIVILEGES[2])),  # its rights at once
                                  packets.build_oust_pledge_member("Mira")])
        self.assertFalse(mind._clan_fast("clan_expel", {"player": "Stranger"})[0])
        self.assertTrue(mind._clan_fast("clan_steer", {"recruit": False, "min_level": 35})[0])
        desk = mind.character.clan_desk
        self.assertEqual((desk.leader.recruits, desk.leader.charter.min_level), (False, 35))
        member = self.mind(FakeSession(name="Mira"), leader=False)
        self.assertFalse(member._clan_fast("clan_rank", {"player": "Aldric", "grade": 9})[0])
        self.assertFalse(member._clan_fast("clan_steer", {"recruit": False})[0])


class WindowsTest(unittest.TestCase):
    """The player's other characters take the main one's invitation and no stranger's."""

    def test_windows_say_yes_to_their_main_character(self):
        from l2_agent.pilot import UP, Pilot

        def window(object_id: int, inviter: int | None, in_clan_: bool = False):
            s = FakeSession(name=f"w{object_id}")
            s.char.object_id = object_id
            s.conn = SimpleNamespace(character_name=s.char.name)
            if in_clan_:
                in_clan(s)
            if inviter:
                s.clan.invite = {"clan": "Wolves", "requester_id": inviter, "pledge_type": 0}
            return SimpleNamespace(state=UP, session=s)

        main = FakeSession()
        main.players = {2001: (0, 0), 2002: (0, 0), 2003: (0, 0)}
        own, strangers, member = window(2001, main.char.object_id), window(2002, 4242), window(2003, None, True)
        pilot = Pilot.__new__(Pilot)
        pilot.main, pilot.windows = main, [own, strangers, member, window(2004, None)]
        self.assertEqual(pilot.clanless(), [("w2001", 2001), ("w2002", 2002)])  # 2003 has a clan, 2004 is not in sight
        pilot._clan_invites()
        self.assertEqual(own.session.sent, [packets.build_answer_join_pledge(True)])
        self.assertIsNone(own.session.clan.invite)
        self.assertEqual(strangers.session.sent, [])


if __name__ == "__main__":
    unittest.main()
