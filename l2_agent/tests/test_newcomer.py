"""An agent makes its account and its character by itself (l2_agent.newcomer)."""

import json
import random
import stat
import struct
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from l2_agent import session as session_module
from l2_agent.character import Character
from l2_agent.config import CharacterConfig, State
from l2_agent.longrun.launcher import Player, _account
from l2_agent.longrun.report import character_name
from l2_agent.newcomer import AccountBook, Newcomer
from l2_agent.newcomer.account import LOGIN_MOST, PASSWORD_MOST, index_of
from l2_agent.newcomer.looks import FACES, HAIR_COLORS, HAIR_STYLES
from l2_agent.newcomer.names import NameMaker
from l2_agent.newcomer.newcomer import LOGINS, LOGINS_AS_HUMAN, NAME_BAD, NAME_TAKEN, NAMES
from l2_agent.newcomer.taste import APPEALS, CharacterTaste
from l2_agent.persona import MOTIVES, TRAITS, Persona
from l2_agent.profession import PROFESSIONS
from l2_agent.regions import RACES
from l2_agent.session import Session, SessionConfig
from l2_client import connection, packets
from l2_client.connection import ConnectionFailed, GameConnection, LoginRefused
from l2_client.packets import GameServerPacket as G

STARTS = [{"race": race, "class_id": class_id} for class_id, race in RACES.items()]


def persona(**values):
    return Persona({t: values.get(t, 0.5) for t in TRAITS}, {m: values.get(m, 0.5) for m in MOTIVES})


class Folder(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def newcomer(self, name="aden401", profession=0, **values):
        return Newcomer(name, persona(**values), self.dir, {profession: 1.0} if profession else None)


class AccountTest(Folder):
    def test_it_fits_the_login_packet_and_is_kept(self):
        for i in range(200):
            account = AccountBook(self.dir, f"a{i}").account
            self.assertTrue(4 <= len(account.login) <= LOGIN_MOST, account.login)
            self.assertRegex(account.login, rf"^a{i}_[a-z]+\d\d$")
            self.assertTrue(8 <= len(account.password) <= PASSWORD_MOST and account.password.isalnum())
            self.assertNotIn(account.password, repr(account))
        self.assertEqual(AccountBook(self.dir, "a0").account, AccountBook(self.dir, "a0").account)
        self.assertEqual(stat.S_IMODE((self.dir / "a0.json").stat().st_mode), 0o600)

    def test_the_login_says_whose_it_is(self):
        for name, index in (("aden401", "a401"), ("aden001_2", "a001_2"), ("aden2000_12", "a2000_12"), ("Morrigan", "morrig"),
                            ("one_2", "one2"), ("x12345678", "x12345"), ("Ґава", "agent")):
            self.assertEqual(index_of(name), index)
            login = AccountBook(self.dir, name).account.login
            self.assertTrue(login.startswith(index + "_") and len(login) <= LOGIN_MOST, login)

    def test_it_is_written_down_before_the_login(self):
        newcomer = self.newcomer()
        cfg = newcomer.join(SessionConfig(account="x", password="y"))
        self.assertEqual((cfg.account, cfg.password, cfg.newcomer), ("aden401", "", newcomer))
        self.assertTrue(Newcomer.known("aden401", self.dir))

    def test_a_login_that_is_taken(self):
        newcomer, tried = self.newcomer(), []

        def enter(login, password):
            tried.append(login)
            if len(tried) < 4:
                raise LoginRefused(login, 2)
            return "ticket"

        self.assertEqual(newcomer.log_in(enter), "ticket")
        self.assertEqual(len(set(tried)), 4)
        kept = json.loads((self.dir / "accounts" / "aden401.json").read_text())
        self.assertEqual((kept["login"], kept["confirmed"]), (tried[-1], True))

    def test_it_gives_up_sooner_among_people(self):
        for as_human, most in ((False, LOGINS), (True, LOGINS_AS_HUMAN)):
            enter = mock.Mock(side_effect=lambda login, _: (_ for _ in ()).throw(LoginRefused(login, 2)))
            with self.assertRaises(LoginRefused):
                self.newcomer().log_in(enter, as_human)
            self.assertEqual(enter.call_count, most)

    def test_its_own_account_is_never_given_up(self):
        self.newcomer().log_in(lambda *_: "ticket")
        login = self.newcomer().book.account.login
        for reason in (2, 7):
            with self.assertRaises(LoginRefused):
                self.newcomer().log_in(mock.Mock(side_effect=LoginRefused(login, reason)))
        self.assertEqual(self.newcomer().book.account.login, login)


class ChoiceTest(Folder):
    def test_everything_is_within_what_the_server_takes(self):
        for i in range(500):
            n = Newcomer(f"aden{i}", Persona.draw(f"aden{i}"), self.dir)
            look = n.look(STARTS)
            self.assertEqual(RACES[look["class_id"]], look["race"])
            self.assertEqual(PROFESSIONS[n.choice.profession].base, look["class_id"])
            self.assertTrue(1 <= len(look["name"]) <= 16 and look["name"].isalnum())
            self.assertIn(look["hair_style"], range(HAIR_STYLES[look["female"]]))
            self.assertIn(look["hair_color"], range(HAIR_COLORS))
            self.assertIn(look["face"], range(FACES))
            packets.build_character_create(**look)

    def test_every_first_class_has_its_appeal(self):
        self.assertEqual(set(APPEALS), set(PROFESSIONS))

    def test_the_persona_moves_the_odds(self):
        def share(classes, **values):
            odds = CharacterTaste(persona(**values)).odds()
            return sum(odds[c] for c in classes)

        for classes, values in (((54, 56), {"economy": 0.9}), ((15, 29, 42), {"agreeableness": 0.9, "teamplay": 0.8}),
                                ((7, 35), {"pvp": 0.9, "risk": 0.8}), ((4, 19, 32), {"teamplay": 0.9})):
            self.assertGreater(share(classes, **values), 1.5 * share(classes))
            self.assertLess(share(classes, **values), 0.95)

    def test_only_what_the_server_offers(self):
        offered = [t for t in STARTS if t["race"] == 3]
        self.assertEqual({self.newcomer(f"a{i}").look(offered)["race"] for i in range(30)}, {3})
        with self.assertRaises(ValueError):
            self.newcomer().look([])

    def test_a_crash_before_the_end_changes_no_choice(self):
        self.assertEqual(self.newcomer().look(STARTS), self.newcomer().look(STARTS))

    def test_players_differ(self):
        races = Counter()
        for i in range(400):
            races[Newcomer(f"n{i}", Persona.draw(f"n{i}"), self.dir).look(STARTS)["race"]] += 1
        self.assertEqual(set(races), {0, 1, 2, 3, 4})

    def test_the_choice_is_kept(self):
        n = self.newcomer(economy=0.95)
        n.look(STARTS)
        self.assertEqual(self.newcomer().profession, 0)
        n.created()
        self.assertEqual(self.newcomer().profession, n.choice.profession)


    def test_the_character_goes_for_what_it_was_made_for(self):
        n = self.newcomer(profession=56)
        n.look([])
        n.created()
        c = Character.__new__(Character)
        c.cfg, c.state, c.state_path = CharacterConfig(state_dir=self.dir), State(), self.dir / "state_aden401.json"
        c.session = mock.Mock(**{"char.class_id": 53})
        c.trader = mock.Mock(no_warehouse=set())
        c.quests = c.hunter = c.traveller = c.talker = c.equipment = None
        c.login_cfg = n.join(SessionConfig())
        self.assertEqual(c._choose_career().profession.name, "Artisan")
        self.assertEqual(State.load(c.state_path).profession, 56)


class NameTest(Folder):
    def test_none_twice_and_all_fit(self):
        names = NameMaker("aden401", random.Random(1))
        tried = [names.first(), *(names.after_taken() for _ in range(40)), names.after_refused()]
        self.assertEqual(len(set(tried)), len(tried))
        self.assertTrue(all(1 <= len(n) <= 16 and n.isalnum() for n in tried))

    def test_the_wish_is_changed_first(self):
        names = NameMaker("aden401", random.Random(1))
        first = names.first()
        self.assertIn(first.rstrip("0123456789")[:4], names.after_taken())

    def test_when_it_gives_up(self):
        n = self.newcomer()
        n.look(STARTS)
        self.assertIsNone(n.refused(1))  # too many characters: no name helps
        self.assertEqual(sum(n.refused(NAME_TAKEN) is not None for _ in range(50)), NAMES - 1)

    def test_only_the_name_changes(self):
        n = self.newcomer()
        first = n.look(STARTS)
        second = n.refused(NAME_BAD)
        self.assertEqual({**first, "name": ""}, {**second, "name": ""})
        self.assertNotEqual(first["name"], second["name"])


def templates(*rows):
    body = bytes([G.CHAR_TEMPLATES]) + struct.pack("<i", len(rows))
    for race, class_id in rows:
        body += struct.pack("<2i", race, class_id)
        body += b"".join(struct.pack("<3i", 0x46, 20 + i, 0x0A) for i in range(6))
    return body


class CreationTest(Folder):
    """The packets of the creation screen."""

    def create(self, maker, *answers):
        conn = GameConnection.__new__(GameConnection)
        conn.create = maker
        sent = []
        with mock.patch.object(connection.crypto, "send_raw", lambda _s, data: sent.append(data)), \
                mock.patch.object(connection.crypto, "recv_packet", mock.Mock(side_effect=answers)):
            return conn._create_character(None), sent

    def test_the_templates(self):
        rows = packets.parse_char_templates(templates((4, 53), (3, 44)))
        self.assertEqual(rows[0], {"race": 4, "class_id": 53, "str": 20, "dex": 21, "con": 22, "int": 23, "wit": 24, "men": 25})
        self.assertEqual(rows[1]["class_id"], 44)

    def test_a_taken_name_then_another(self):
        n, info = self.newcomer(), bytes([G.CHAR_SELECT_INFO])
        fail = bytes([G.CHAR_CREATE_FAIL]) + struct.pack("<i", 2)
        got, sent = self.create(n, templates((4, 53)), fail, b"\x64", info)
        self.assertEqual((got, len(sent)), (info, 3))
        self.assertEqual(self.newcomer().book.account.character["name"], n.names.tried[-1])
        self.assertEqual(n.choice.class_id, 53)

    def test_a_fixed_look_is_not_tried_again(self):
        look = dict(name="Aria", race=0, female=True, class_id=0)
        self.create(look, templates((0, 0)), bytes([G.CHAR_SELECT_INFO]))
        with self.assertRaisesRegex(ConnectionFailed, "reason 2"):
            self.create(look, templates((0, 0)), bytes([G.CHAR_CREATE_FAIL]) + struct.pack("<i", 2))


class PortTest(Folder):
    def ports(self, cfg, open_ports):
        used = []

        def login(_ip, account, _password, port):
            used.append(port)
            if port not in open_ports:
                raise ConnectionRefusedError
            return account

        with mock.patch.object(session_module, "login", login):
            return Session(cfg, knowledge=mock.Mock())._log_in(), used

    def test_that_of_the_agents_first(self):
        cfg = SessionConfig(account="a", login_port=0)
        self.assertEqual(self.ports(cfg, (2106, 2107)), ("a", [2107]))
        self.assertEqual(self.ports(cfg, (2106,)), ("a", [2107, 2106]))
        with self.assertRaises(ConnectionRefusedError):
            self.ports(cfg, ())

    def test_a_port_given_is_the_only_one(self):
        with self.assertRaises(ConnectionRefusedError):
            self.ports(SessionConfig(login_port=2107), (2106,))

    def test_a_newcomer_logs_in_with_its_own(self):
        n = self.newcomer()
        self.assertEqual(self.ports(n.join(SessionConfig(login_port=0)), (2107,))[0], n.book.account.login)


class RunTest(Folder):
    def test_a_plan_of_both_kinds(self):
        old, new = Player.read([{"account": "aden001", "name": "Vika"}, {"account": "aden401"}])
        self.assertEqual(old.args(), ["--account", "aden001", "--password", "aden001pw", "--agent", "Vika"])
        self.assertEqual(new.args(), ["--agent", "aden401"])
        for player in (old, new):
            self.assertEqual(_account(["python", "-m", "l2_agent", *player.args(), "--mind"]), player.account)
        self.assertEqual(_account(["python", "-m", "other", "--agent", "aden401"]), "")

    def test_the_name_others_know(self):
        self.assertEqual(character_name("aden401", "aden401", self.dir), "aden401")
        (self.dir / "aden401").mkdir()
        (self.dir / "aden401" / "status.json").write_text(json.dumps({"name": "grimfox"}))
        self.assertEqual(character_name("aden401", "aden401", self.dir), "grimfox")


if __name__ == "__main__":
    unittest.main()
