"""
The social layer without a server: routing, requests, words, memory, the society over the port's files.

Run from ``l2_agent/``: ``python -m unittest tests.test_society``.
"""

import json
import random
import tempfile
import time
import unittest
from pathlib import Path

from l2_agent.mind.port import append_line
from l2_agent.society.buffs import _Track
from l2_agent.society.intents import IntentMapper, role_of
from l2_agent.society.memory import SocialState
from l2_agent.society.party_contract import PartyContract
from l2_agent.society.party_finder import PartyFinder
from l2_agent.society.router import intent_of, ALL, COMMAND, ME, NOBODY, PARTY, TELLING, ChatRouter, Intent, classify
from l2_agent.society.society import Society
from l2_agent.society.style import ChatStyle, ukrainian
from l2_agent.society.talker import TemplateBackend
from l2_agent.store import file_record


class RouterTest(unittest.TestCase):
    """Requests in Cyrillic and in Latin letters, kinds, whom a line is for."""

    def test_requests_in_both_alphabets(self):
        cases = {
            "follow": ["йди за мною", "idy za mnoju", "Bramwell, ходи за мною", "go za mnoj", "за мною",
                       "не стійте, бежіть у катакомби", "бігом у кати"],
            "come": ["ходи сюди", "hody sjudy", "біжи до мене", "підходьте до мене", "до мене", "до мене вийдіть"],
            "sit": ["сідай", "sidaj", "сідайте відпочинемо", "після цих мобів сідаємо на реген, мало мп"],
            "wait": ["стій", "stij", "чекай тут", "stop", "почекай"],
            "pull": ["пул", "тягни", "pull", "beri", "веди", "бийте мобів", "можете бити"],
            "stay": ["будемо у цій кімнаті", "качаємось тут", "займаємо цю кімнату", "давай у цій кімнаті будемо"],
            "gather": ["реген та баф", "до мене, сідайте", "до мене, баф"],
            "deeper": ["го далі", "може підемо далі?"],
            "give_shots": ["дай шоти", "kin ss", "dai shoty pls", "ss pls"],
            "to_town": ["в місто", "SoE"],
            "buff": ["бафни", "buff pls"],
            "invite": ["кинь інвайт", "inv pls"],
            "leave": ["вийди з паті"],
        }
        for intent, lines in cases.items():
            for line in lines:
                kind, got = classify(line)
                self.assertEqual((kind, got and got.name), (COMMAND, intent), line)

    def test_tellings(self):
        cases = {"low_mana": ["нема мани на баф", "у мене не достатньо мани на баф та хіл", "мало мп", "oom"],
                 "ready": ["готовий", "gotov", "я все"], "rests": ["сідаю на ману"], "gave": ["я всі вже віддав"],
                 "afk": ["я в коридор, 5 хвилин афк"], "place": ["ось кімната"], "back": ["я тут"]}
        for name, lines in cases.items():
            for line in lines:
                kind, got = classify(line)
                self.assertEqual((kind, got and got.name), (TELLING, name), line)
        for line in ("мана є?", "я бачу", "готовий?", "я все на сьогодні", "на сьогодні все", "я все, веди далі"):
            self.assertNotEqual(classify(line)[0], TELLING, line)
        self.assertEqual(classify("на сьогодні все")[0], "farewell")

    def test_a_question_about_a_buff_is_no_request(self):
        for line in ("який баф спав?", "який баф?", "якого бафу нема", "які бафи треба?", "шо за баф впав?",
                     "чого не вистачає з бафів?", "Bramwell, який баф злетів"):
            kind, got = classify(line)
            self.assertEqual((kind, got and got.name), ("question", "which_buff"), line)
        for line in ("у тебе є баф", "у тебе вже є баф", "баф ще висить", "баф є"):
            self.assertEqual(classify(line)[1].name, "which_buff", line)
        for line in ("баф", "бафни", "даси баф?", "є баф?", "баф плз", "ребаф", "треба баф"):
            self.assertEqual(classify(line)[1].name, "buff", line)

    def test_not_an_order(self):
        for line in ["а вам нащо у місто, я б добаг", "біжу, телепорта немає у локації поряд з катами"]:
            kind, got = classify(line)
            self.assertIsNone(got, line)

    def test_kinds(self):
        cases = {"greeting": ["привіт", "privit", "ку", "добрий вечір"], "farewell": ["bb", "бувай"],
                 "thanks": ["дякую", "djakuju", "thx"], "question": ["де ти?", "що робимо", "Брамвіл ти де? чого туди пішов?"],
                 "trade": ["WTS SS D 1k", "куплю зілля"], "party_search": ["lfp 29 tank", "шукаю хіла"],
                 "insult": ["нуб", "ти дурак", "пішов ти нах"], "yes": ["+", "ок", "tak"], "no": ["ні", "no"]}
        for kind, lines in cases.items():
            for line in lines:
                self.assertEqual(classify(line)[0], kind, line)

    def test_whom(self):
        r = ChatRouter("Bramwell", party={"Mirena"})
        self.assertEqual(r.route({"name": "Seliora", "channel": "whisper", "text": "hi"}).to, ME)
        self.assertEqual(r.route({"name": "Mirena", "channel": "party", "text": "сідай"}).to, PARTY)
        self.assertEqual(r.route({"name": "Mirena", "channel": "party", "text": "bram сідай"}).to, ME)
        self.assertEqual(r.route({"name": "Mirena", "channel": "party", "text": "скільки шотів, bram?"}).to, ME)
        self.assertEqual(r.route({"name": "X", "channel": "party", "text": "Mirena сідай"}).to, NOBODY)
        self.assertEqual(r.route({"name": "X", "channel": "all", "text": "привіт"}).to, ALL)
        self.assertEqual(r.route({"name": "", "channel": "announce", "text": "привіт"}).to, NOBODY)
        self.assertEqual(r.route({"name": "Bramwell", "channel": "party", "text": "сідай", "own": True}).to, NOBODY)


class DrinkTest(unittest.TestCase):
    """"Випий банку на хасту" and the like: the potion is drunk, an unknown imperative is asked again."""

    def test_route(self):
        cases = {"банку на хасту випий": "haste", "шо ну? випий банку на швидкість бою": "haste",
                 "юзни банку на атак спід": "haste", "vypyj banku na hastu": "haste", "випий хілку": "heal",
                 "пий ману": "mana", "випий банку": ""}
        for line, what in cases.items():
            kind, got = classify(line)
            self.assertEqual((kind, got and got.name, got and got.args.get("what")), (COMMAND, "drink", what), line)
        self.assertEqual(classify("хільни мене")[1].name, "heal")
        self.assertEqual(classify("купи мені шоти")[1].name, "unknown")

    def test_plan(self):
        m = IntentMapper()
        status = {"class_id": 4, "items": {"potions": {"735": 3, "1375": 0}}}
        plan = m.plan(Intent("drink", {"what": "haste"}), "Seliora", status, True)
        self.assertEqual(plan.commands[0]["kind"], "use_item")
        self.assertEqual(plan.commands[0]["args"], {"item_id": 735})
        self.assertEqual(plan.answer, "drink")
        self.assertEqual(m.plan(Intent("drink", {"what": "mana"}), "Seliora", status, True).answer, "no_potion")
        self.assertEqual(m.plan(Intent("drink", {"what": ""}), "Seliora", status, True).answer, "drink_which")
        self.assertEqual(m.plan(Intent("unknown"), "Seliora", status, True).answer, "unknown")


class DeeperTest(unittest.TestCase):
    """"Ходімо глибше?": finish this room first, else go after the one who leads."""

    def test_route_and_plan(self):
        for line in ["Ходімо глибше?", "йдемо далі", "пішли в наступну кімнату", "go deeper", "го далі?"]:
            kind, got = classify(line)
            self.assertEqual((kind, got and got.name), (COMMAND, "deeper"), line)
        m = IntentMapper()
        busy = {"class_id": 4, "play": "fight", "monsters": [{"distance": 600}]}
        clear = {"class_id": 4, "play": "looks for a monster", "monsters": [{"distance": 2500}]}
        self.assertEqual(m.plan(Intent("deeper"), "Seliora", busy, True).answer, "deeper_finish")
        self.assertEqual(m.plan(Intent("deeper"), "Seliora", clear, True).answer, "deeper_go")


class IntentTest(unittest.TestCase):
    """Requests become port commands; strangers and too few shots are refused."""

    status = {"class_id": 4, "step": ["mind", "hold"], "party_leader": "me", "items": {"soulshot_d": 2800},
              "party": [{"name": "Mirena", "class_id": 15}]}

    def test_commands(self):
        m = IntentMapper()
        plan = m.plan(Intent("follow"), "Seliora", self.status, trusted=True)
        self.assertEqual(plan.commands[0], {"kind": "party_play", "args": {"leader": "Seliora", "role": "tank"},
                                            "why": "Seliora asked in the chat: follow"})
        self.assertEqual(m.plan(Intent("pull"), "Seliora", self.status, True).commands[0]["args"], {"healer": "Mirena"})
        shots = m.plan(Intent("give_shots"), "Seliora", self.status, True)
        self.assertEqual([c["kind"] for c in shots.commands + shots.then], ["trade_open", "trade_add", "trade_confirm"])
        self.assertEqual(shots.then_on, "trade_changed")
        poor = {**self.status, "items": {"soulshot_d": 900}}
        self.assertEqual(m.plan(Intent("give_shots"), "Seliora", poor, True).answer, "few_shots")
        self.assertEqual(m.plan(Intent("follow"), "Stranger", self.status, False).answer, "refuse_stranger")
        self.assertEqual(m.plan(Intent("follow"), "Foe", self.status, True, attitude=-0.8).answer, "refuse_angry")
        self.assertEqual(m.plan(Intent("buff"), "Seliora", self.status, True).answer, "not_my_role")
        stopped = {"class_id": 15, "step": ["mind", "hold"], "party_leader": "Bramwell", "party": [{"name": "B"}]}
        back = m.plan(Intent("pull"), "Seliora", stopped, True)
        self.assertEqual((back.commands[0]["kind"], back.commands[0]["args"], back.answer),
                         ("party_play", {"leader": "Bramwell", "role": "healer"}, ""))
        # a player has the crown, the tank leads: the damage dealer goes back behind the tank
        stopped = {"class_id": 34, "step": ["mind", "hold"], "party_leader": "Solmira",
                   "party": [{"name": "Solmira", "class_id": 17}, {"name": "Drelvath", "class_id": 33}]}
        for text in ("веди", "го, ведіть"):
            back = m.plan(intent_of(text), "Solmira", stopped, True)
            self.assertEqual(back.commands[0]["args"], {"leader": "Drelvath", "role": "dps"})
        # no tank: behind the healer it stands, "веди" makes the damage dealer lead
        pair = {"name": "Caelyndra", "class_id": 27, "step": ["mind", "party_play"], "party_leader": "me",
                "party": [{"name": "Lysandriel", "class_id": 30}]}
        lead = m.plan(intent_of("веди"), "Lysandriel", pair, True)
        self.assertEqual((lead.commands[0]["kind"], lead.commands[0]["args"], lead.answer),
                         ("lead", {"healer": "Lysandriel", "radius": 3000}, "pull"))
        self.assertEqual(m.plan(intent_of("веди"), "Lysandriel", {**pair, "step": ["mind", "lead"]}, True).answer, "already")
        self.assertEqual(m.plan(intent_of("веди"), "Lysandriel", {**pair, "rooms": {"room": 7}}, True).commands, [])
        two = {**pair, "party": [*pair["party"], {"name": "Bramwell", "class_id": 9}]}
        self.assertEqual(m.plan(intent_of("веди"), "Lysandriel", two, True).commands, [], "one of the two leads")
        # «за мною» put both behind the player, «бийте мобів» puts them to work again
        after = {**stopped, "step": ["mind", "party_play"],
                 "directives": [{"kind": "party_play", "args": {"leader": "Solmira"}}]}
        back = m.plan(intent_of("бийте мобів"), "Solmira", after, True)
        self.assertEqual(back.commands[0]["args"], {"leader": "Drelvath", "role": "dps"})
        after["directives"][0]["args"]["leader"] = "Drelvath"
        self.assertEqual(m.plan(intent_of("бийте мобів"), "Solmira", after, True).commands, [])
        tank = {"class_id": 33, "step": ["mind", "party_play"], "party_leader": "Solmira",
                "party": [{"name": "Solmira", "class_id": 17}, {"name": "Vexara", "class_id": 34}]}
        self.assertEqual(m.plan(intent_of("бийте мобів"), "Solmira", tank, True).commands[0]["kind"], "lead")
        for text in ("не бийте мобів", "не будемо у цій кімнаті"):
            self.assertNotEqual(getattr(intent_of(text), "name", None), "pull", text)
        self.assertEqual(role_of(15), "healer")
        self.assertEqual(role_of(54), "spoiler")


class PlaceTest(unittest.TestCase):
    """2026-12-25, the live check of the chat: two answers for a room, and "підходжу" of one who sat beside."""

    def plan(self, name, distance=30, args=None, **status):
        st = {"class_id": 33, "party": [{"name": "Kira", "class_id": 51, "distance": distance}], **status}
        return IntentMapper().plan(Intent(name, args or {}), "Kira", st, True)

    def test_the_keeper_of_the_rooms_alone_answers(self):
        plan = self.plan("stay", rooms={"room": 3})
        self.assertEqual((plan.commands, plan.answer), ([], ""))

    def test_who_is_there_does_not_say_it_comes(self):
        plan = self.plan("gather", args={"buff": True}, sitting=True)
        self.assertEqual((plan.commands, plan.answer, [c["kind"] for c in plan.then_quiet]), ([], "ok", ["rest"]))
        plan = self.plan("gather", args={"buff": True})
        self.assertEqual((plan.commands, plan.answer, [c["kind"] for c in plan.then_quiet]), ([], "sit", ["rest"]))
        plan = self.plan("gather", distance=900, args={"buff": True})
        self.assertEqual(([c["kind"] for c in plan.commands], plan.answer), (["go_to"], "gather_buff"))

    def test_the_dead_are_not_sent_anywhere(self):
        """2026-12-25: a tank that lay dead was told to come and to sit down, and did both in the village."""
        for name in ("come", "gather", "sit", "stand", "drink"):
            plan = self.plan(name, distance=900, dead=True, party_leader="me")
            self.assertEqual((plan.commands, plan.then, plan.then_quiet, plan.answer), ([], [], [], "dead"), name)
        plan = self.plan("pull", distance=900, dead=True)
        self.assertEqual([c["kind"] for c in plan.commands], ["lead"], "how to play once it is up")

    def test_who_is_called_in_a_fight_comes_after_it(self):
        self.assertEqual([c["kind"] for c in self.plan("come", distance=145).commands], ["go_to"])
        plan = self.plan("come", distance=145, play="fight")
        self.assertEqual((plan.commands, plan.answer, [c["kind"] for c in plan.then_quiet]), ([], "come_after", ["go_to"]))


class WordsTest(unittest.TestCase):
    """Templates, state answers, style, no Russian."""

    def test_templates_and_state(self):
        b = TemplateBackend(random.Random(1))
        status = {"level": 29, "area": "Gludin", "items": {"soulshot_d": 2400}, "hp": [500, 1000], "mp": [10, 100]}
        self.assertIn("29", b.answer({"kind": "question", "text": "який в тебе лвл?", "state": status}))
        self.assertIn("2400", b.answer({"kind": "question", "text": "скільки шотів?", "state": status}))
        self.assertIn("500", b.answer({"kind": "command", "key": "give_shots", "args": {"count": 500}}))
        self.assertIsNone(b.answer({"kind": "nothing"}))

    def test_style_and_language(self):
        style = ChatStyle.from_persona(type("P", (), {"extraversion": 0.9, "conscientiousness": 0.1})())
        rng = random.Random(3)
        lines = [style.render("Привіт, як справи.", rng) for _ in range(50)]
        self.assertTrue(all(len(x) <= style.max_len + 3 for x in lines))
        self.assertTrue(any(x[0] == "п" for x in lines))
        self.assertTrue(ukrainian("привіт, як справи"))
        self.assertFalse(ukrainian("привет, что делаем"))
        self.assertFalse(ukrainian("ты где"))


class MemoryTest(unittest.TestCase):
    """Lines and attitudes kept over a restart."""

    def test_relations_and_lines_survive(self):
        with tempfile.TemporaryDirectory() as d:
            state = SocialState("Bramwell", file_record(Path(d) / "Bramwell.json"))
            for i in range(30):
                state.conversations.add("Seliora", "Seliora", f"line {i}")
            state.relations.note("Seliora", "gift", "дала шоти")
            state.relations.note("Seliora", "gift")
            state.relations.note("Troll", "insult")
            state.save()
            again = SocialState("Bramwell", file_record(Path(d) / "Bramwell.json"))
            self.assertEqual(len(again.conversations.last("Seliora")), 20)
            self.assertEqual(again.relations.attitude("Seliora"), 0.3)
            self.assertEqual(again.relations.friends(), {"Seliora"})
            self.assertEqual(again.people["Seliora"].facts, ["дала шоти"])
            self.assertLess(again.relations.attitude("Troll"), 0)


class PartyTest(unittest.TestCase):
    """The contract of a party and the finder's choices."""

    def test_contract_and_finder(self):
        status = {"party_leader": "me", "area": "Necropolis", "level": 29,
                  "party": [{"name": "Mirena", "class_id": 15}]}
        c = PartyContract.from_status("Bramwell", "tank", status, role_of)
        self.assertEqual(c.leader, "Bramwell")
        self.assertEqual(c.missing(), [])
        f = PartyFinder(type("P", (), {"teamplay": 0.9, "extraversion": 0.9})(), random.Random(1))
        self.assertEqual(f.accept_chance(0.0, friend=True), 1.0)
        self.assertEqual(f.accept_chance(-0.5, friend=False), 0.0)
        self.assertIsNone(f.lfp_line(status, "tank", now=1000.0))  # in a party
        line = f.lfp_line({"level": 29, "area": "Gludin"}, "tank", now=1000.0)
        self.assertIn("29", line)
        self.assertIsNone(f.lfp_line({"level": 29}, "tank", now=1100.0))  # too soon
        self.assertEqual(f.seek_line({"level": 29, "area": "Necropolis"}, ["healer"], now=5000.0),
                         "шукаю хіла, 29+, Necropolis")
        self.assertEqual(f.whom_to_call({"A", "B"}, {"A"}, set(), now=0.0), ["A"])
        self.assertEqual(f.whom_to_call({"A", "B"}, {"A"}, set(), now=10.0), [])


class SocietyTest(unittest.TestCase):
    """Two agents in a party over the port's files: one request, both act, one answers."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.mind = root / "mind"
        for account, name, cls, mate in (("kn", "Bramwell", 4, "Mirena"), ("cl", "Mirena", 15, "Bramwell")):
            folder = self.mind / account
            folder.mkdir(parents=True)
            party = [{"name": mate, "class_id": 15 if cls == 4 else 4}, {"name": "Seliora", "class_id": 15}]
            (folder / "status.json").write_text(json.dumps(
                {"name": name, "class_id": cls, "level": 29, "area": "Gludin", "step": ["mind", "hold"],
                 "party_leader": "me" if cls == 4 else "Bramwell", "party": party,
                 "items": {"soulshot_d": 3000}, "players": [{"name": "Seliora"}]}))
            (folder / "events.jsonl").write_text("")
        self.society = Society(["kn", "cl"], rng=random.Random(2), root=self.mind, social_dir=root / "social",
                               persona_dir=root / "persona")
        self.society.step(now=time.time())

    def tearDown(self):
        self.dir.cleanup()

    def chat(self, name, channel, text):
        for account in ("kn", "cl"):
            append_line(self.mind / account / "events.jsonl",
                        {"id": 1, "time": time.time(), "kind": "chat", "channel": channel, "name": name, "text": text,
                         "own": False})

    def commands(self, account):
        path = self.mind / account / "commands.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def test_party_request_both_act_one_answers(self):
        self.chat("Seliora", "party", "сідайте")
        now = time.time()
        self.society.step(now)
        self.society.step(now + 10)
        sits = [c for a in ("kn", "cl") for c in self.commands(a) if c["kind"] == "sit"]
        says = [c for a in ("kn", "cl") for c in self.commands(a) if c["kind"] == "say"]
        self.assertEqual(len(sits), 2)
        self.assertEqual(len(says), 1)
        dialogs = list((Path(self.dir.name) / "social" / "dialogs").glob("*.jsonl"))
        self.assertTrue(dialogs)

    def about_a_buff(self, text, left=None):
        """What the agents do and say to the healer's ``text``; Wind Walk was on Bramwell, now for ``left`` s more."""
        now = time.time()
        kn = next(o for o in self.society.links if o.account == "kn")
        kn.status["buffs"] = [] if left is None else [{"id": 1204, "left": left}]
        self.society.buffs.tracks[(kn.name, "buff")] = _Track(had={1204}, asked_at=now - 15)
        path = self.mind / "kn" / "status.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "buffs": kn.status["buffs"]}))
        self.chat("Seliora", "party", text)
        self.society.step(now)
        self.society.step(now + 10)
        sent = [c for a in ("kn", "cl") for c in self.commands(a)]
        self.assertFalse([c for c in sent if c["kind"] in ("rest", "go_to", "sit")], text)
        says = [c["args"]["text"].lower() for c in sent if c["kind"] == "say"]
        self.assertEqual(len(says), 1, text)
        return says[0]

    def test_which_buff_is_answered_with_its_name(self):
        """2026-12-26: "який баф спав?" of the healer was taken for its "баф": the mage sat down between two fights."""
        self.assertIn("wind walk", self.about_a_buff("який баф спав?"))

    def test_the_healer_says_the_buff_is_on(self):
        """The same day, of a buff with 30 s left: "у тебе є баф"."""
        self.assertRegex(self.about_a_buff("у тебе є баф", left=20), "wind walk (скоро|закін|майже)")

    def test_no_buff_is_missing(self):
        self.assertNotIn("wind walk", self.about_a_buff("є баф?", left=900))

    def test_stranger_is_not_obeyed_and_question_gets_one_answer(self):
        self.chat("Seliora", "party", "де ви?")
        now = time.time()
        self.society.step(now)
        self.society.step(now + 10)
        says = [c for a in ("kn", "cl") for c in self.commands(a) if c["kind"] == "say"]
        self.assertLessEqual(len(says), 1)
        append_line(self.mind / "kn" / "events.jsonl", {"id": 2, "time": now, "kind": "chat", "channel": "whisper",
                                                        "name": "Stranger", "text": "йди за мною", "own": False})
        self.society.step(now + 11)
        self.society.step(now + 20)
        self.assertFalse([c for c in self.commands("kn") if c["kind"] == "party_play"])

    def test_own_agents_talk_but_do_not_order_each_other(self):
        self.society.own_talk = True
        append_line(self.mind / "cl" / "events.jsonl", {"id": 3, "time": time.time(), "kind": "chat",
                                                        "channel": "party", "name": "Bramwell", "text": "сідайте",
                                                        "own": False})
        now = time.time()
        self.society.step(now)
        self.society.step(now + 10)
        self.assertFalse([c for c in self.commands("cl") if c["kind"] == "sit"])

    def test_a_fellow_agents_invitation_is_answered_here(self):
        """The mind leaves the agents beside it to the society; a player who is a friend is taken by the mind."""
        for link in self.society.links:
            link.state.relations.friends = lambda: {"Bramwell", "Seliora"}
            link.state.relations.attitude = lambda name: 0.6
        now = time.time()
        path = self.mind / "cl" / "status.json"
        alone = dict(json.loads(path.read_text()), party=[], party_leader="")
        for n, inviter in ((3, "Bramwell"), (4, "Seliora")):
            path.write_text(json.dumps(dict(alone, invited_by=inviter)))
            append_line(self.mind / "cl" / "events.jsonl", {"id": n, "time": now, "kind": "party_invite",
                                                            "name": inviter, "distribution": 1})
            self.society.step(now + n)
            self.society.step(now + n + 10)
            self.assertEqual([c["kind"] for c in self.commands("cl")], ["accept_invite"])

    def test_shots_go_in_when_the_trade_window_opens(self):
        self.chat("Seliora", "party", "bram дай шоти")
        now = time.time()
        self.society.step(now)
        self.assertEqual([c["kind"] for c in self.commands("kn")], ["trade_open"])
        append_line(self.mind / "kn" / "events.jsonl", {"id": 3, "time": now, "kind": "trade_changed",
                                                        "player": "Seliora", "own": [], "other": []})
        self.society.step(now + 1)
        self.assertEqual([c["kind"] for c in self.commands("kn")][:3], ["trade_open", "trade_add", "trade_confirm"])


if __name__ == "__main__":
    unittest.main()
