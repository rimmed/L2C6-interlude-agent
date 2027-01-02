"""
Long party sessions: a raise is taken, the dead wait for the party's cleric, the mode survives a new login.

Run from ``l2_agent/``: ``python -m unittest tests.test_party_life``.
"""

import math
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent import combat
from l2_agent.mind.directives import DirectiveBook, parse_command
from l2_agent.mind.mind import Mind
from l2_agent.session import RESURRECTION_ASKED, Session
from l2_agent.store import CharacterStore, FileStore
from l2_client import packets
from l2_client.packets import GameServerPacket as G


def confirm_dlg(message: int, requester: int) -> bytes:
    """ConfirmDlg with one player-name parameter, then time and requester."""
    name = "Mirena".encode("utf-16-le") + b"\x00\x00"
    return bytes([G.CONFIRM_DLG]) + struct.pack("<ii", message, 1) + struct.pack("<i", 0) + name \
        + struct.pack("<ii", 0, requester)


class RaiseTest(unittest.TestCase):
    def _session(self, dead: bool):
        s = Session.__new__(Session)
        s.world = SimpleNamespace(char=SimpleNamespace(object_id=1), dead=dead)
        s.sent, s.notes = [], []
        s.send = s.sent.append
        s.journal = SimpleNamespace(write=s.notes.append)
        return s

    def test_a_raise_is_taken_when_dead(self):
        s = self._session(dead=True)
        now, s.answers_in = time.time(), lambda: 2.0
        s._handle(confirm_dlg(RESURRECTION_ASKED, 77), now)
        self.assertEqual((s.sent, s.raise_due), ([], now + 2.0), "it reads it first")
        s._take_raise(now + 2.1)
        self.assertEqual((s.sent, s.raise_due), ([packets.build_dlg_answer(RESURRECTION_ASKED, 1, 77)], 0.0))
        self.assertEqual((s.confirm["requester"], s.confirm["name"]), (77, "Mirena"))

    def test_other_dialogs_and_the_living_are_left_alone(self):
        s = self._session(dead=False)
        s._handle(confirm_dlg(RESURRECTION_ASKED, 77), time.time())
        s._handle(confirm_dlg(1842, 5), time.time())
        self.assertEqual(s.sent, [])

    def test_the_dead_wait_for_a_living_cleric_of_the_party(self):
        members = {2: {"class_id": 15, "cur_hp": 300, "pos": (100, 0, 0)}}
        session = SimpleNamespace(party=SimpleNamespace(members=members), distance=lambda x, y: (x * x + y * y) ** 0.5,
                                  char=SimpleNamespace(skills=[], level=40))
        cfg = combat.CombatConfig()
        fighter = combat.Fighter.__new__(combat.Fighter)
        fighter.session, fighter.cfg = session, cfg
        self.assertEqual(combat.Fighter._raise_wait(fighter), cfg.wait_for_raise)
        members[2]["cur_hp"] = 0
        self.assertEqual(combat.Fighter._raise_wait(fighter), cfg.respawn_after)
        members[2].update(cur_hp=300, class_id=4)  # a knight cannot raise, but it may have a scroll
        self.assertEqual(combat.Fighter._raise_wait(fighter), cfg.wait_for_scroll)
        session.char.level = 70  # hours of hunting are lost with a death there
        self.assertEqual(combat.Fighter._raise_wait(fighter), cfg.wait_for_scroll * combat.HIGH_WAITS)

    def test_the_dead_wait_for_a_healer_that_ran_off(self):
        """2026-12-28 13:32: the healer ran 5900 off from eight monsters, the tank asked for the town after 26 s."""
        healer = {"name": "Aldwena", "class_id": 16, "cur_hp": 2000, "pos": (65131, 166754, -3148)}
        members, chat = {2: healer}, []
        session = SimpleNamespace(party=SimpleNamespace(members=members), chat=chat, world=SimpleNamespace(dead_since=100.0),
                                  distance=lambda x, y: math.dist((63817, 161048), (x, y)),
                                  char=SimpleNamespace(skills=[], level=49))
        cfg = combat.CombatConfig()
        fighter = combat.Fighter.__new__(combat.Fighter)
        fighter.session, fighter.cfg = session, cfg

        def says(text, at=110.0, name="Aldwena"):
            chat[:] = [{"name": name, "text": text, "time": at}]
            return fighter._raise_wait()

        self.assertEqual(fighter._raise_wait(), cfg.wait_for_return)
        self.assertLess(cfg.wait_for_return, cfg.wait_for_raise)
        for text in ("не повернусь, тисни в місто", "Йди в місто", "бб", "я все. зберігай лог"):
            self.assertEqual(says(text), cfg.respawn_after, text)
        for text in ("зараз повернусь", "чекай, підніму", "ти в місто?", "лежи"):
            self.assertEqual(says(text), cfg.wait_for_return, text)
        self.assertEqual(says("йду в місто", at=90.0), cfg.wait_for_return, "said before the death")
        self.assertEqual(says("йду в місто", name="Other"), cfg.wait_for_return, "somebody else")
        chat.clear()
        session.char.level = 65
        self.assertEqual(fighter._raise_wait(), cfg.wait_for_return * combat.HIGH_WAITS)
        session.char.level = 49
        healer["pos"] = (18989, 145201, -3123)  # in Dion
        self.assertEqual(fighter._raise_wait(), cfg.respawn_after)
        healer.update(pos=(65131, 166754, -3148), cur_hp=0)  # it fell as well
        self.assertEqual(fighter._raise_wait(), cfg.respawn_after)
        healer.update(cur_hp=2000, class_id=4)  # a knight that ran off raises nobody
        self.assertEqual(fighter._raise_wait(), cfg.respawn_after)
        healer.update(class_id=16, pos=(63900, 161100, -3400))  # back
        self.assertEqual(fighter._raise_wait(), cfg.wait_for_raise)
        members.clear()  # it left the party
        self.assertEqual(fighter._raise_wait(), cfg.respawn_after)


class ModeKeptTest(unittest.TestCase):
    def _mind(self, folder: Path, account: str = "main"):
        m = Mind.__new__(Mind)
        m.character = SimpleNamespace(account=account, home="main")
        m.port = SimpleNamespace(dir=folder / "main")
        m.store = CharacterStore(FileStore(mind=folder), "main")
        m.book = DirectiveBook()
        m.events = []
        m.feed = SimpleNamespace(emit=lambda kind, **kw: m.events.append(kind))
        m._mode_saved = ("", 0.0)
        return m

    def test_the_mode_goes_on_after_a_new_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self._mind(Path(tmp))
            first.book.add(parse_command({"kind": "party_play", "args": {"leader": "Bramwell", "role": "healer"},
                                          "why": "test"}))
            first._save_mode(time.time())
            again = self._mind(Path(tmp))
            again._restore_mode()
            self.assertEqual(again.book.mode.kind, "party_play")
            self.assertEqual(again.book.mode.args["role"], "healer")
            self.assertEqual(again.events, ["mode_restored"])

    def test_another_character_of_the_player_has_a_mode_of_its_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self._mind(Path(tmp))
            first.book.add(parse_command({"kind": "party_play", "args": {"leader": "Bramwell", "role": "healer"}, "why": "test"}))
            first._save_mode(time.time())
            young = self._mind(Path(tmp), "main_2")
            young._restore_mode()
            self.assertEqual((young.book.mode.kind, young.events), ("hold", []))

    def test_an_old_mode_is_not_taken(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = self._mind(Path(tmp))
            m.store.mode.save({"kind": "lead", "args": {}, "why": "x", "time": time.time() - 4000})
            m._restore_mode()
            self.assertEqual(m.book.mode.kind, "hold")


if __name__ == "__main__":
    unittest.main()
