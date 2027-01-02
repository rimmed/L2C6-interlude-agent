"""
The mind's parts that need no server: directives, the port's files, the chat timing, the command line.

Run from ``l2_agent/``: ``python -m unittest tests.test_mind``.
"""

import json
import tempfile
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.mind import cli
from l2_agent.mind.chat import RATE_LINES, Chatter
from l2_agent.mind.directives import CommandError, Directive, DirectiveBook, parse_command
from l2_agent.mind.port import MindPort, append_line
from l2_agent.mind.recorder import MindRecorder


@dataclass
class Opt:
    step: tuple
    score: float


class DirectivesTest(unittest.TestCase):
    def test_why_is_required(self):
        with self.assertRaises(CommandError):
            parse_command({"kind": "sit"})

    def test_wrong_arguments(self):
        for bad in ({"kind": "invite", "why": "x"}, {"kind": "party_play", "args": {"leader": "A", "role": "x"}, "why": "x"},
                    {"kind": "say", "args": {"channel": "whisper", "text": "hi"}, "why": "x"},
                    {"kind": "go_to", "args": {}, "why": "x"}, {"kind": "fly", "why": "x"},
                    {"kind": "trade_add", "args": {"item_id": "57"}, "why": "x"}):
            with self.assertRaises(CommandError, msg=bad):
                parse_command(bad)

    def test_modes_replace_each_other(self):
        book = DirectiveBook()
        self.assertEqual(book.mode.kind, "hold")
        first = parse_command({"kind": "party_play", "args": {"leader": "Seliora"}, "why": "x"})
        book.add(first)
        self.assertNotIn("role", book.mode.args)  # not given: the character's class tells it
        gone = book.add(parse_command({"kind": "lead", "why": "y"}))
        self.assertEqual([d.id for d in gone], [first.id])
        self.assertEqual(first.state, "replaced")
        self.assertTrue(book.interrupt(1))
        self.assertFalse(book.interrupt(book.generation))

    def test_actions_interrupt_and_expire(self):
        book = DirectiveBook()
        sit = parse_command({"kind": "sit", "why": "x", "ttl": 1})
        book.add(sit)
        self.assertTrue(book.interrupt(book.generation))
        gone = book.expire(time.time() + 5)
        self.assertEqual(gone, [sit])
        self.assertIsNone(book.next_action())

    def test_bias(self):
        book = DirectiveBook()
        book.add(parse_command({"kind": "prefer", "args": {"step": "hunt"}, "why": "x"}))
        book.add(parse_command({"kind": "avoid", "args": {"step": "shop"}, "why": "x"}))
        # the quest of its class stays before the hunt, unless the character itself would rather hunt
        for own, first in ((0.57, "career"), (0.8, "hunt")):
            options = book.bias([Opt(("hunt",), own), Opt(("career",), 0.74)])
            self.assertEqual(max(options, key=lambda o: o.score).step[0], first)
        hunt, shop, quest = book.bias([Opt(("hunt",), 0.4), Opt(("shop", 3), 0.8), Opt(("quest", 1), 0.5)])
        self.assertGreater(hunt.score, 0.4)
        self.assertLess(shop.score, 0.8)
        self.assertEqual(quest.score, 0.5)

    def test_who_must_shop_hunts_not_on_whatever_was_wished(self):
        """2026-12-29: "prefer hunt" without potions: one hunt after another ended at once, up to 39 minutes long."""
        from l2_agent.mind.mind import Mind

        mind = Mind.__new__(Mind)
        mind.book = DirectiveBook()
        mind.book.add(parse_command({"kind": "free", "why": "x"}))
        mind.book.add(parse_command({"kind": "prefer", "args": {"step": "hunt"}, "why": "x"}))
        options = [Opt(("hunt",), 0.6), Opt(("shop", 6), 0.75)]
        for must_shop, first in ((True, "shop"), (False, "hunt")):
            mind.character = SimpleNamespace(_must_shop=lambda: must_shop)
            self.assertEqual(max(mind.choose_options(lambda: options), key=lambda o: o.score).step[0], first)

    def test_cancel(self):
        book = DirectiveBook()
        mode = parse_command({"kind": "lead", "why": "x"})
        book.add(mode)
        book.add(parse_command({"kind": "cancel", "args": {"id": mode.id}, "why": "x"}))
        self.assertEqual(book.mode.kind, "hold")
        self.assertEqual(mode.state, "cancelled")


class PortTest(unittest.TestCase):
    def test_commands_from_the_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "acc").mkdir()
            append_line(root / "acc" / "commands.jsonl", {"kind": "old"})
            port = MindPort("acc", root)
            self.assertEqual(port.read_commands(), [])  # older than the agent
            append_line(port.commands, {"kind": "sit", "why": "x"})
            with open(port.commands, "a") as f:
                f.write("not json\n{\"kind\": \"half")
            self.assertEqual(port.read_commands(), [{"kind": "sit", "why": "x"}, "not json"])
            with open(port.commands, "a") as f:
                f.write("\"}\n")
            self.assertEqual(port.read_commands(), [{"kind": "half"}])
            port.write_status({"a": 1})
            self.assertEqual(json.loads(port.status.read_text()), {"a": 1})


class ChatTest(unittest.TestCase):
    def test_typing_and_rate(self):
        sent = []
        session = mock.Mock()
        session.send = sent.append
        persona = mock.Mock(extraversion=0.5)
        chatter = Chatter(session, persona)
        now = 1000.0
        line = chatter.say("party", "ok " * 10, now=now)
        self.assertGreater(line.due, now + 2)
        chatter.tick(now + 1)
        self.assertEqual(sent, [])
        chatter.tick(line.due)
        self.assertEqual(len(sent), 1)
        for _ in range(RATE_LINES + 2):
            chatter.say("all", "hi", now=line.due)
        chatter.tick(line.due + 30)
        self.assertEqual(len(sent), RATE_LINES)  # the 7th waits for the minute
        with self.assertRaises(ValueError):
            chatter.say("nowhere", "x")


class CliTest(unittest.TestCase):
    STATUS = {"time": 0, "name": "Bram", "class_id": 4, "level": 27, "hp": [10, 20], "mp": [5, 10], "cp": [1, 1],
              "dead": False, "sitting": True, "target": None, "adena": 5,
              "items": dict.fromkeys(("healing_potions", "soulshot_d", "spiritshot_d", "blessed_spiritshot_d",
                                      "mana_potions", "scroll_of_escape"), 1),
              "position": [1, 2, 3], "area": "Gludin", "party_leader": "me",
              "party": [{"name": "Sel", "class_id": 15, "level": 25, "hp": 90, "mp": 50, "distance": 100, "leader": False,
                         "sits": False, "target": None}],
              "players": [], "monsters": [], "step": ["mind", "hold"], "play": "holds", "options": [],
              "directives": [{"id": "default", "kind": "hold", "args": {}, "why": "w", "age_s": 1}], "closed": [],
              "chat": [{"t": 0, "ch": "party", "name": "Sel", "text": "hi", "own": False}],
              "persona": {"risk": 0.85}, "mood": {"tilt": 0}}

    def test_render(self):
        text = cli.render(self.STATUS)
        self.assertIn("Bram Knight L27", text)
        self.assertIn("Sel Cleric L25 hp90%", text)
        self.assertIn("party Sel: hi", text)
        self.assertLessEqual(len(text.splitlines()), 40)
        self.assertEqual(len(cli.render(self.STATUS, short=True).splitlines()), 3)

    def test_cursor_and_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            append_line(folder / "events.jsonl", {"id": 1, "kind": "chat", "time": 0, "channel": "all", "name": "a",
                                                  "text": "b"})
            cursor = cli.Cursor(folder, "t")
            self.assertEqual(len(cursor.read()), 1)
            self.assertEqual(cursor.read(), [])
            with mock.patch.object(cli, "ACK_WAIT_S", 0.5):
                self.assertIsNone(cli.send(folder, {"kind": "sit", "why": "x"}))
            command = json.loads((folder / "commands.jsonl").read_text())
            self.assertEqual(command["kind"], "sit")

    def test_recorder(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = MindRecorder("acc", Path(tmp), backend="b", model="m")
            rec.observation("status", {"x": 1})
            rec.decision({"kind": "sit", "why": "tired"}, {"ok": True})
            day = next(Path(tmp).iterdir()) / "acc"
            line = json.loads((day / "decisions.jsonl").read_text())
            self.assertEqual((line["why"], line["model"]), ("tired", "m"))
            self.assertIsNotNone(line["after_obs_s"])



class DeadTest(unittest.TestCase):
    def test_the_dead_refuse_what_only_the_living_do(self):
        """2026-12-25: "come here" to a dead tank was put off and done from the village."""
        from types import SimpleNamespace

        from l2_agent.mind.mind import Mind

        mind, acks, sent = Mind.__new__(Mind), [], []
        rooms = SimpleNamespace(asked_rest=0.0)
        mind.session = SimpleNamespace(world=SimpleNamespace(dead=True, sitting=False), send=sent.append)
        mind.character = SimpleNamespace(fighter=SimpleNamespace(rooms=rooms))
        mind.book, mind._declined = DirectiveBook(), set()
        mind.feed = SimpleNamespace(emit=lambda kind, **a: acks.append((kind, a.get("ok"))))
        for command in ({"kind": "go_to", "args": {"player": "A"}, "why": "x"}, {"kind": "rest", "why": "x"}):
            mind._take(command)
        self.assertEqual((mind.book.actions, sent, acks), ([], [], [("ack", False)] * 2))
        mind._take({"kind": "lead", "args": {}, "why": "x"})
        self.assertEqual(mind.book.mode.kind, "lead", "for when it is up again")
        mind.session.world.dead = False
        mind._take({"kind": "rest", "why": "x"})
        self.assertEqual((len(sent), rooms.asked_rest > 0), (1, True))
        mind.session.world.sitting = True
        mind._take({"kind": "stand", "why": "x"})
        self.assertEqual((len(sent), rooms.asked_rest), (2, 0.0))

    def test_ok_for_a_trade_waits_for_the_thing_that_goes_in(self):
        """2026-12-27: OK overtook the thing, the trade closed empty, and the clan's leader never got its symbol."""
        from types import SimpleNamespace

        from l2_agent.mind.mind import Mind

        mind, order = Mind.__new__(Mind), []
        mind.session = SimpleNamespace(world=SimpleNamespace(dead=False), trade=SimpleNamespace(own=[], other=[]),
                                       send=lambda packet: order.append("at once"), items_of=lambda i: [{"object_id": 7}],
                                       transact=lambda packet: order.append("ok"))
        mind.character, mind.hot_reload, mind.logout = SimpleNamespace(), lambda: [], False

        def put(object_id, count):
            order.append("thing")
            mind._take({"kind": "trade_confirm", "why": "another, while the thing goes in"})
            mind.session.trade.own.append(object_id)
            return True

        mind.social = SimpleNamespace(put_in_trade=put)
        mind.book, mind._declined = DirectiveBook(), set()
        mind.feed = SimpleNamespace(emit=lambda kind, **a: None)
        mind._take({"kind": "trade_add", "args": {"item_id": 3837, "count": 1}, "why": "x"})
        mind._take({"kind": "trade_confirm", "why": "x"})
        self.assertEqual(order, [])
        mind.run_actions()
        self.assertEqual(order, ["thing", "ok", "ok"])
        mind._take({"kind": "trade_confirm", "why": "x"})
        self.assertEqual(order[-1], "at once")

    def test_who_swims_ashore_tells_the_end_of_the_command(self):
        """2027-01-02: nobody was told that the way to the party was over: 25 minutes in town."""
        from l2_agent.breath import Drowning
        from l2_agent.mind.mind import Mind

        mind, told = Mind.__new__(Mind), []

        def act(_directive):
            raise Drowning("out of breath")

        mind.book, mind.hot_reload, mind.logout, mind._act = DirectiveBook(), lambda: [], False, act
        mind.feed = SimpleNamespace(emit=lambda kind, **a: told.append((kind, a["what"])))
        mind.book.add(parse_command({"kind": "travel", "args": {"place": "Alligator Island"}, "why": "x"}))
        with self.assertRaises(Drowning):
            mind.run_actions()
        self.assertEqual(told, [("directive_failed", "travel")])

    def test_a_new_word_ends_a_break(self):
        """2026-12-28: a player that waits on the market for another takes the trade when it comes, not minutes later."""
        from l2_agent.mind.mind import Mind

        mind, seen = Mind.__new__(Mind), []

        def pause(seconds, until):
            seen.append((seconds, until()))
            mind.book.add(parse_command({"kind": "trade_open", "args": {"player": "Aldric"}, "why": "x"}))
            seen.append(until())

        mind.session = SimpleNamespace(world=SimpleNamespace(dead=False))
        mind.social, mind.tuning = SimpleNamespace(), {}
        mind.character, mind.book = SimpleNamespace(pause=pause), DirectiveBook()
        mind.book.add(parse_command({"kind": "to_market", "args": {}, "why": "after the break"}))
        self.assertEqual(mind._act(parse_command({"kind": "take_break", "args": {"min": 2}, "why": "x"})), (True, ""))
        self.assertEqual(seen, [(120.0, False), True])

    def test_the_goodbye_is_said_before_it_leaves_the_party(self):
        """2027-01-02: out of the party at once, the line typed for it came six seconds later and nobody heard it."""
        from types import SimpleNamespace

        from l2_agent.mind.chat import Chatter
        from l2_agent.mind.mind import Mind

        did, mind = [], Mind.__new__(Mind)
        books = lambda: [d.kind for d in mind.book.actions]
        mind.session = SimpleNamespace(world=SimpleNamespace(dead=False), send=lambda body: did.append("line"))
        mind.chatter, mind.book, mind._declined = Chatter(mind.session, None), DirectiveBook(), {}
        mind.feed = SimpleNamespace(emit=lambda *a, **k: None)
        mind._take({"kind": "say", "args": {"channel": "party", "text": "бб"}, "why": "x"})
        mind._take({"kind": "leave_party", "args": {}, "why": "x"})
        self.assertEqual((did, books()), ([], []))
        mind.chatter.tick(mind.chatter.pending[-1].due)
        self.assertEqual((did, books()), (["line"], ["leave_party"]))
        mind.book = DirectiveBook()
        mind._take({"kind": "leave_party", "args": {}, "why": "x"})
        self.assertEqual(books(), ["leave_party"], "nothing to say: at once")

    def test_who_plays_by_itself_stands_while_a_trade_is_open(self):
        """2026-12-28: a member pressed OK, went to open a store, and the trade with its leader never ended."""
        from types import SimpleNamespace

        from l2_agent.mind.mind import Mind

        mind, waits = Mind.__new__(Mind), []

        def wait_until(cond, seconds):
            waits.append(seconds)
            self.assertFalse(cond())
            mind.session.trade = None
            self.assertTrue(cond())

        mind.session = SimpleNamespace(trade=SimpleNamespace(own=[1], other=[]), wait_until=wait_until)
        mind.character, mind.hot_reload, mind.logout = SimpleNamespace(in_fight=False), lambda: [], False
        mind.book = DirectiveBook()
        mind.run_actions()
        self.assertEqual(waits, [])  # in a mode of the mind it is the mind's to stand
        mind.book.add(parse_command({"kind": "free", "why": "x"}))
        mind.run_actions()
        self.assertEqual(len(waits), 1)
        mind.run_actions()  # no window: the next step
        self.assertEqual(len(waits), 1)


if __name__ == "__main__":
    unittest.main()


class ChatTextTest(unittest.TestCase):
    def test_latin_and_split(self):
        from l2_agent.mind.chat import latin, split_line

        self.assertEqual(latin("Привіт, Їжак! Щось є?"), "Pryvit, Jizhak! Shchos je?")
        long = "slovo " * 40
        parts = split_line(long.strip())
        self.assertTrue(all(len(p) <= 100 for p in parts))
        self.assertEqual(" ".join(parts), long.strip())

    def test_for_client(self):
        from l2_agent.mind.chat import for_client

        self.assertEqual(for_client("Ґанок, ґудзик"), "Ганок, гудзик")
        self.assertEqual(for_client("Ґанок", cyrillic=False), "Ganok")

    def test_chatter_splits_long_lines(self):
        sent = []
        session = mock.Mock()
        session.send = sent.append
        chatter = Chatter(session, persona=None, rng=__import__("random").Random(1))
        chatter.say("party", "дуже " * 40, now=0.0)
        self.assertGreater(len(chatter.pending), 1)
        self.assertTrue(all(len(line.text) <= 100 and "ґ" not in line.text for line in chatter.pending))


class WatchTest(unittest.TestCase):
    def test_what_wakes_the_mind(self):
        self.assertTrue(cli.needs_mind({"kind": "chat", "channel": "party", "own": False}))
        self.assertFalse(cli.needs_mind({"kind": "chat", "channel": "party", "own": True}))
        self.assertFalse(cli.needs_mind({"kind": "heartbeat"}))
        self.assertTrue(cli.needs_mind({"kind": "low_supplies"}))
        self.assertTrue(cli.needs_mind({"kind": "invite_answer", "accepted": False}))
        self.assertFalse(cli.needs_mind({"kind": "invite_answer", "accepted": True}))


class ReportTest(unittest.TestCase):
    def test_gains_over_runs_and_spending(self):
        from l2_agent.mind.report import _gains, _spent

        beats = [{"kills": 0, "run_start": True}, {"kills": 5}, {"kills": 9},
                 {"kills": 0, "run_start": True}, {"kills": 3}]  # a new login: the counter starts again
        self.assertEqual(_gains(beats, "kills"), 12)
        shots = [{"shots": 3000}, {"shots": 2000}, {"shots": 0}, {"shots": 500}, {"shots": 300}]  # bought 500 between
        self.assertEqual(_spent(shots, "shots"), 3200)


class ReloadTest(unittest.TestCase):
    def test_party_play_is_reloaded_when_the_file_changes(self):
        from l2_agent.mind import mind

        for module in mind._PLAY_MODULES.values():
            module.__dict__.pop("_mind_loaded_mtime", None)
        self.assertFalse(mind._reload_party_play())  # first look: remembers the time
        mind._party_play._mind_loaded_mtime -= 10  # as if the file changed since
        self.assertTrue(mind._reload_party_play())
        self.assertIs(mind._healer.PartyPlay, mind._party_play.PartyPlay)  # the healer is built on the new one
        self.assertFalse(mind._reload_party_play())

    def test_a_reload_of_mind_does_not_forget_a_changed_play_file(self):
        import importlib

        from l2_agent.mind import mind

        mind._reload_party_play()
        mind._party_play._mind_loaded_mtime -= 10  # the file changed ...
        mind = importlib.reload(mind)  # ... and mind.py was hot-reloaded before the next step of the mode
        self.assertTrue(mind._reload_party_play())


class HotReloadTest(unittest.TestCase):
    def test_changed_module_moves_objects_names_and_hooks_to_the_new_code(self):
        import sys

        from l2_agent.mind import directives, hot, mind  # noqa: F401 (mind: a module that took names)

        reloader = hot.HotReload(("directives",))
        book = directives.DirectiveBook()
        hook = [book.interrupt]
        old_class, old_parse = type(book), directives.parse_command
        counter = directives._ids
        self.assertEqual(reloader.reload([book], [hook]), [])  # nothing changed
        reloader._mtimes["directives"] -= 10  # as if the file changed since
        self.assertTrue(reloader.pending(now=1e12))
        self.assertEqual(reloader.reload([book], [hook]), ["directives"])
        new = sys.modules["l2_agent.mind.directives"]
        self.assertIsNot(type(book), old_class)
        self.assertIs(type(book), new.DirectiveBook)
        self.assertIs(mind.parse_command, new.parse_command)
        self.assertIsNot(mind.parse_command, old_parse)
        self.assertIs(new._ids, counter, "the ids keep counting")
        self.assertIs(hook[0].__func__, new.DirectiveBook.interrupt)
        self.assertFalse(reloader.pending(now=2e12))


class StandInTest(unittest.TestCase):
    def test_a_whisper_that_ends_the_talk_wants_no_answer(self):
        from l2_agent.mind.mind import Mind

        asks = lambda channel, text: Mind._asks({"channel": channel, "text": text})  # noqa: E731
        self.assertTrue(asks("whisper", "hi"))
        self.assertFalse(asks("whisper", "сорі, вже знайшов паті"))
        self.assertFalse(asks("whisper", "+, кидаю інвайт"))
        self.assertTrue(asks("whisper", "так, а ти де?"))
        self.assertFalse(asks("whisper", "сек, афк"), "who is away wants no answer")

    def test_two_that_are_away_do_not_answer_each_other(self):
        """2026-12-25 19:18-19:23: "сек, афк" of two agents to each other, five times."""
        from types import SimpleNamespace

        from l2_agent.mind.mind import Mind
        from l2_agent.talk.chooser import ReplyChooser

        minds, whispers = {}, []
        for name in ("Drelvath", "Vexara"):
            m = Mind.__new__(Mind)
            m.session = SimpleNamespace(chat=[], conn=SimpleNamespace(character_name=name))
            m._mind_at = m._stood_in = 0.0
            m.talk = ReplyChooser(name)
            m.chatter = SimpleNamespace(say=lambda channel, text, to, directive, now, me=name: whispers.append((now, me, to, text)))
            minds[name] = m
        told = 0

        def hear():
            nonlocal told
            for at, me, to, text in whispers[told:]:
                minds[me].session.chat.append({"time": at, "own": True, "channel": "whisper", "name": f"->{to}", "text": text})
                minds[to].session.chat.append({"time": at, "own": False, "channel": "whisper", "name": me, "text": text})
            told = len(whispers)

        whispers += [(1000.0, "Vexara", "Drelvath", "ти де? не бачу тебе"), (1002.0, "Drelvath", "Vexara", "не дочекався")]
        hear()
        for t in range(1003, 2000):
            for m in minds.values():
                m.talk.listen(m.session.chat, t)
                m._stand_in(float(t))
            hear()
        self.assertEqual(whispers[2:], [], "a talk of two lines ends without a word")

    def test_what_was_said_before_a_new_login(self):
        """2026-12-25: "нема кристалів D, кубіка не буде" at each login of the tank."""
        import tempfile
        from pathlib import Path

        from l2_agent.mind.port import MindPort, append_line
        from l2_agent.talk.chooser import ReplyChooser

        text = "нема кристалів D, кубіка не буде"
        with tempfile.TemporaryDirectory() as tmp:
            port = MindPort("x", Path(tmp))
            self.assertEqual(port.past_chat(), [])
            append_line(port.events, {"id": 1, "time": 990.0, "kind": "heartbeat", "hp": 1})
            append_line(port.events, {"id": 2, "time": 1000.0, "kind": "chat", "channel": "party", "name": "Drelvath", "text": text,
                                      "own": True})
            talk = ReplyChooser("Drelvath")
            talk.listen(port.past_chat(), 1100.0)
            self.assertIsNone(talk.line(text, 1100.0))
            self.assertIsNotNone(talk.line(text, 1000.0 + 7300.0))


class RoleTest(unittest.TestCase):
    """2026-12-27: a Bishop told to hold right after its login played the tank for 30 minutes and healed nobody."""

    def role(self, class_id: int, *orders: dict) -> str:
        from l2_agent.mind import mind as module

        made = []

        def play_of(cls):
            def make(*_args, role="", **_kw):
                made.append((cls, role))
                return SimpleNamespace(asked=_args[3], role=role, healer="", supplies=SimpleNamespace(), run=lambda **_k: "")
            return make

        m = module.Mind.__new__(module.Mind)
        m.book, m.play, m.buff_run, m.tuning = DirectiveBook(), None, None, {}
        m.errand = None
        m.session = SimpleNamespace(char=SimpleNamespace(class_id=class_id), position=(0, 0, 0))
        m.character = SimpleNamespace(persona=None, equipment=SimpleNamespace(_shot_item=lambda: None),
                                      traveller=SimpleNamespace(in_a_town=None),
                                      fighter=SimpleNamespace(nav=None, rooms=SimpleNamespace(asked_rest=0.0)))
        m.hot_reload = lambda: []
        with mock.patch.object(module, "_reload_party_play", lambda: False), \
                mock.patch.object(module, "_healer", SimpleNamespace(HealerPlay=play_of("healer"))), \
                mock.patch.object(module, "_party_play", SimpleNamespace(PartyPlay=play_of("party"))):
            for order in orders:
                m.book.add(parse_command({"why": "x", **order}))
                m.run_mode(m.book.mode.kind)
        self.assertEqual(made[-1][0] == "healer", made[-1][1] == "healer")
        return made[-1][1]

    def test_the_first_order_is_to_hold(self):
        hold = {"kind": "hold"}
        self.assertEqual([self.role(c, hold) for c in (16, 5, 34, 55, 12)], ["healer", "tank", "dps", "spoiler", "dps"])

    def test_a_role_that_was_told_stays_in_hold(self):
        told = {"kind": "party_play", "args": {"leader": "A", "role": "dps"}}
        self.assertEqual(self.role(16, told, {"kind": "hold"}), "dps")
        self.assertEqual(self.role(16, {"kind": "party_play", "args": {"leader": "A"}}), "healer")


class ListeningTest(unittest.TestCase):
    def test_a_walk_hears_the_party(self):
        from l2_agent.mind.mind import Mind

        heard = []
        m = Mind.__new__(Mind)
        m.character = SimpleNamespace(fighter=SimpleNamespace(rooms=SimpleNamespace(tick=heard.append)))
        self.assertFalse(m._listening()())
        self.assertTrue(m._listening(lambda: True)())
        self.assertEqual(len(heard), 2)


class SelfSupplyTest(unittest.TestCase):
    def _mind(self, z, sold=True):
        from types import SimpleNamespace

        from l2_agent.mind.mind import Mind

        said, added, emitted = [], [], []
        me = SimpleNamespace(
            tuning={"self_supply_s": 300.0}, _mind_at=0.0, _supplied_at=0.0,
            book=SimpleNamespace(actions=[], mode=SimpleNamespace(kind="party_play"), add=added.append),
            session=SimpleNamespace(world=SimpleNamespace(dead=False), position=(0, 0, z), adena=50000, party=True,
                                    item_count=lambda item: 3),
            character=SimpleNamespace(market=None, equipment=SimpleNamespace(
                _shot_item=lambda: 1463, has_merchant=lambda _: sold)),
            chatter=SimpleNamespace(say=lambda channel, text, now=None: said.append(text)),
            feed=SimpleNamespace(emit=lambda kind, **data: emitted.append((kind, data))))
        Mind._self_supply(me, 10000.0)
        return said, added, emitted

    def test_goes_to_town_from_a_hunting_ground(self):
        said, added, _ = self._mind(-3000)
        self.assertEqual([d.kind for d in added], ["resupply"])
        self.assertIn("збігаю в місто", said[0])

    def test_no_way_to_town_for_what_nobody_sells(self):
        said, added, emitted = self._mind(-3000, sold=False)
        self.assertEqual((said, added), ([], []))
        self.assertIn("no merchant", emitted[0][1]["note"])

    def test_stays_in_a_catacomb(self):
        said, added, emitted = self._mind(-7904)  # the Catacomb of the Heretic: no way back past the Ziggurat
        self.assertEqual(added, [])
        self.assertIn("не пройду", said[0])
        self.assertEqual(emitted[0][0], "self_supply")


class ToTownTest(unittest.TestCase):
    """"town" and "go_to town" of the LLM read a scroll and went on: the next step stood still for the 20 s of the cast."""

    def mind(self, in_town, scrolls=1, arrives=True):
        from l2_agent.mind.mind import Mind

        read = []
        m = Mind.__new__(Mind)
        m.session = SimpleNamespace(world=SimpleNamespace(dead=False), position=(0, 0, 0), items_of=lambda _i: [{}] * scrolls)
        m.character = SimpleNamespace(in_town=in_town, fighter=SimpleNamespace(rooms=SimpleNamespace(asked_rest=0.0)),
                                      traveller=SimpleNamespace(go_home=lambda: read.append(1) or arrives))
        m.social = m.play = None
        return m, read

    def test_waits_for_the_town(self):
        for kind, args in (("town", {}), ("go_to", {"town": True})):
            m, read = self.mind(in_town=False)
            self.assertTrue(m._act(Directive("d", kind, args))[0])
            self.assertEqual(read, [1])
            self.assertFalse(self.mind(in_town=False, arrives=False)[0]._act(Directive("d", kind, args))[0])

    def test_no_scroll_in_town(self):
        m, read = self.mind(in_town=True)
        self.assertEqual(m._act(Directive("d", "town", {})), (True, "in the town already"))
        self.assertEqual(read, [])

    def test_without_a_scroll(self):
        """2026-12-27: 38 of 57 trips for supplies ended with "no such item": it goes on foot then."""
        m, read = self.mind(in_town=False, scrolls=0)
        self.assertTrue(m._act(Directive("d", "town", {}))[0])
        self.assertEqual(read, [1])
        m.session.position = (0, 0, -7900)  # a catacomb: no way back into it
        self.assertFalse(m._act(Directive("d", "town", {}))[0])
        self.assertEqual(read, [1])


class InviteTest(unittest.TestCase):
    """Only the party leader invites; a friend who does not answer an auto invitation is not asked every 2 min."""

    def mind(self, party=None):
        from types import SimpleNamespace

        from l2_agent.mind.mind import Mind

        sent = []
        m = Mind.__new__(Mind)
        m.session = SimpleNamespace(party=party, char=SimpleNamespace(object_id=1), send=sent.append,
                                    party_answer=None)
        m.tuning = {"loot_distribution": 1}
        m._invited, m._declined, m.feed = None, set(), SimpleNamespace(emit=lambda *a, **k: None)
        return m, sent

    def test_a_member_does_not_invite(self):
        from types import SimpleNamespace

        from l2_agent.mind.directives import Directive

        m, sent = self.mind(SimpleNamespace(leader_id=2))
        self.assertEqual(m._fast(Directive("d", "invite", {"player": "Arti"})), (False, "only the party leader invites"))
        self.assertFalse(sent)
        m, sent = self.mind(SimpleNamespace(leader_id=1))
        self.assertEqual(m._fast(Directive("d", "invite", {"player": "Arti"})), (True, "asked"))
        self.assertEqual(len(sent), 1)

    def test_a_friend_is_answered_after_a_moment(self):
        """2026-12-25: the agents took an invitation in the same tick, no player does."""
        import time as clock
        from types import SimpleNamespace

        m, sent = self.mind()
        s, now = m.session, clock.time()
        s.party_invite, s.own_windows, s.answers_in = {"name": "Arti", "received": now}, set(), lambda: 3.0
        m.friends = {"arti"}
        m.book = SimpleNamespace(mode=SimpleNamespace(args={}))
        m._friends()
        self.assertFalse(sent)
        s.party_invite["received"] = now - 4.0  # another one, seen four seconds ago
        m._friends()
        self.assertEqual((len(sent), s.party_invite), (1, None))
        s.party_invite = {"name": "Arti", "received": now - 14.0}
        m._friends()
        self.assertEqual(len(sent), 1, "too late: the server has dropped it")

    def trader(self, members=(7,), friends=()):
        """A mind asked for a trade by the player 7 a moment ago: (mind, session, sent, time)."""
        import time as clock
        from types import SimpleNamespace

        from l2_agent.social import Social

        m, sent = self.mind(SimpleNamespace(leader_id=1, members={oid: {} for oid in members}))
        s, now = m.session, clock.time()
        s.trade, s.trade_request, s.answers_in = None, (7, now), lambda: 3.0
        m.social, m.friends = Social.__new__(Social), set(friends)
        m.social.session = s
        m.feed.name_of = lambda oid: "Urkesh"
        return m, s, sent, now

    def test_a_trade_of_the_party_is_taken(self):
        """2026-12-25 18:59-19:01: a player held out potions four times and nobody answered (no mind was running)."""
        from l2_agent.session import Trade
        from l2_client import packets

        for of in ({}, {"members": (), "friends": ("urkesh",)}):
            m, s, sent, now = self.trader(**of)
            m._gift(now)
            self.assertFalse(sent, "not in the same tick")
            m._gift(now + 3.1)
            self.assertEqual((sent, s.trade_request), ([packets.build_answer_trade_request(True)], None))
            s.trade = Trade(7, other=[{"object_id": 5, "item_id": 1539, "count": 50}])
            m._gift(now + 5)
            self.assertEqual(len(sent), 1, "they have not pressed OK")
            s.trade.other_ok = True
            m._gift(now + 6)
            self.assertEqual(len(sent), 1)
            m._gift(now + 9.1)
            m._gift(now + 9.2)
            self.assertEqual(sent[1:], [packets.build_trade_done(True)], "once")

    def test_ok_is_pressed_beside_the_giver(self):
        """2026-12-26: both fought on, OK was pressed 160-600 apart, and the server cancelled the trade."""
        from l2_agent.session import Trade

        m, s, sent, now = self.trader()
        s.position, s.players = (0, 0, 0), {7: (600, 0)}
        s.trade_request = None  # the mind's own word took the trade (trade_answer)
        s.trade = Trade(7, other=[{"object_id": 5, "item_id": 1463, "count": 100}], other_ok=True)
        m._gift(now)
        m._gift(now + 9)
        self.assertFalse(sent)
        s.players[7] = (60, 0)
        m._gift(now + 10)
        self.assertEqual(len(sent), 1)

    def test_a_window_nobody_touches_is_closed(self):
        from l2_agent.session import Trade
        from l2_client import packets

        m, s, sent, now = self.trader()
        s.trade, s.trade_request = Trade(42), None
        m._gift(now)
        m._gift(now + 100)
        s.trade.other.append({"object_id": 1, "item_id": 57, "count": 5})  # the partner still puts things in
        for later in (110, 200):
            m._gift(now + later)
        self.assertNotIn(packets.build_trade_done(False), sent)
        m._gift(now + 231)
        self.assertEqual(sent.count(packets.build_trade_done(False)), 1)

    def test_whose_trade_is_not_taken(self):
        from l2_agent.session import Trade

        m, s, sent, now = self.trader(members=())
        m._gift(now)
        m._gift(now + 4)
        self.assertFalse(sent, "a stranger: the mind's word")
        m, s, sent, now = self.trader()
        m._dealing = True
        m._gift(now)
        m._gift(now + 4)
        self.assertFalse(sent, "a deal looks into the window itself")
        m, s, sent, now = self.trader()
        m._gift(now)
        m._gift(now + 4)
        s.trade = Trade(7, own=[{"object_id": 9, "item_id": 57, "count": 1}], other_ok=True)
        m._gift(now + 5)
        m._gift(now + 9)
        self.assertEqual(len(sent), 1, "something of ours is in it")

    def test_how_long_a_player_takes(self):
        import random

        from l2_agent.persona import Persona

        rng, p = random.Random(1), Persona.draw("Arti")
        calm = [p.answers_in(rng) for _ in range(500)]
        busy = [p.answers_in(rng, True) for _ in range(500)]
        self.assertTrue(all(1.3 <= t <= 9.0 for t in calm + busy))
        self.assertGreater(sum(busy), 1.4 * sum(calm))
        self.assertGreater(max(calm) - min(calm), 1.0)

    def test_no_answer_to_an_auto_invitation(self):
        m, _ = self.mind()
        m._invited = ("Arti", 0.0, "auto")
        m._invite_answer(now=1000.0)
        self.assertIn("arti", m._declined)
        self.assertIsNone(m._invited)
