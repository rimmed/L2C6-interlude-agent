"""One filled piece of every kind, made by the classes of the play where they can be made alone."""

import json
import random
from dataclasses import asdict, fields

from l2_agent.aims.goal import GOALS, Goal
from l2_agent.aims.plan import PlayerPlan
from l2_agent.clan.memory import ClanMemory
from l2_agent.config import State
from l2_agent.craft.circle import Smith
from l2_agent.market.commissions import Commission
from l2_agent.market.crafters import Crafter
from l2_agent.newcomer.choice import CharacterChoice
from l2_agent.persona import Persona
from l2_agent.roster.book import JUDGED, Tries, Trouble
from l2_agent.roster.roster import Member
from l2_agent.society.memory import SocialState
from l2_agent.store import FileStore

T = 1_798_800_000.125


def filled(cls, **values):
    """An object of a dataclass with no field at its default."""
    missing = [f.name for f in fields(cls) if f.name not in values]
    assert not missing, f"{cls.__name__}: no sample for {missing}"
    return asdict(cls(**values))


def samples(root, agent="Borvik", account="aden401", second="aden401_2") -> dict:
    """kind -> piece, as JSON gives it back."""
    store, rng = FileStore(root), random.Random(1)
    persona = Persona.draw(agent)
    plan = PlayerPlan.new(persona, agent, store.record("aims", agent), rng)
    kind = GOALS[0].name
    plan.goal, plan.ways, plan.hours, plan.way_since = Goal(kind, 3.0, 1.5, 9.0, 0.5), ["x"], 7.123, 2.5
    plan.met, plan.places, plan.made, plan.bought, plan.faded = {"Ann": 2}, ["Ruins"], [57], [1463], {"wealth": 0.3}
    plan.save()
    social = SocialState(agent, store.record("social", agent))
    social.conversations.add("Ann", "Ann", "привіт", "whisper", T)
    social.conversations.add("Ann", agent, "hi", "whisper", T + 1)
    social.conversations.add("Ann", agent, "hi", "whisper", T + 1)  # said twice
    social.person("Ann").met = T - 5
    social.relations.note("Бор", "gift", "gave me a sword")
    social.person("Бор").met = T
    social.person("Бор").merits = [{"kind": "gift", "weight": 0.4, "at": T}]
    social.person("Бор").gave_rec, social.person("Бор").got_rec = T + 2, T + 3
    social.save()
    clan = ClanMemory(agent, store.record("clan", account))
    clan.heard_ad("Iron Oath", "Ann", 20, T, academy=True)
    clan.joined("Iron Oath", T)
    clan.left("quiet", T + 10)
    clan.joined("Wolves", T + 20)
    clan.current.update(call={"at": T, "what": "ranks"}, gave_at=T + 25, given=500)
    clan.charter, clan.members_seen, clan.helpers, clan.quiet_since = {"kind": "fame"}, {"Ann": T}, ["Ann"], T
    clan.create_after = T + 99
    clan.save()
    heard = ClanMemory(agent, store.record("clan_heard", agent))
    heard.heard_ad("Lions", "Бор", 5, T)
    heard.helpers.append("Ann")
    heard.join_after = float("inf")
    heard.save()
    out = {k: store.load(k, key) for k, key in (("aims", agent), ("social", agent), ("clan", account), ("clan_heard", agent))}
    out |= {
        "persona": asdict(persona),
        "needs": {"judged": JUDGED, "hours": 3.5, "session": 1.25,
                  "troubles": {"gear": filled(Trouble, lost=1.0, now=0.5, sessions=2, remedy="buy", before=0.25,
                                              lost_before=0.125, from_h=0.75)},
                  "known": {"gear/buy": filled(Tries, tries=1.5, helped=0.5)}},
        "roster": {"main": account, "members": [filled(
            Member, account=second, kind="healer", needs=["heal"], goal=40, professions={15: 0.5}, made=T, grown=True,
            given_up=True, hours=1.5, mains=2.5, idle=3)]},
        "account": {"login": "walker77", "password": "пароль-1234", "confirmed": True, "character": filled(
            CharacterChoice, name="Borvik", race=4, female=True, class_id=53, hair_style=1, hair_color=2, face=1,
            profession=54, reason="likes to trade")},
        "prices": {"57": [{"price": 5, "kind": "ask", "who": "Ann", "time": T, "count": 2},
                          {"price": 6, "kind": "wtb", "who": "", "time": T + 1, "count": 0}],
                   "1463": [{"price": 7, "kind": "ask", "who": "Ann", "time": T - 5, "count": 2}],
                   "shelf": {"57": {"hours": 1.5, "marks": 2}}},
        "demand": [[T, 57, "asked", 0.5, "Ann"], [T + 1, 57, "left", 1.25, ""]],
        "clientele": {"Ann": [T, 2500]},
        "crafters": [filled(Crafter, name="Ann", town="Giran", at=T, fees={5: 100}, max_mp=300, off_until=T + 9)],
        "raids": {"sights": [{"boss": 25001, "state": "alive", "at": T, "who": "Ann"}, {"boss": 25002, "state": "gone", "at": T + 1, "who": ""}],
                  "trips": [{"number": 1, "boss": 25001, "at": T, "result": "killed", "strain": 0.85, "party": 9, "deaths": 1, "left": 0.0}]},
        "circle": [filled(Smith, account=account, name="Borvik", level=40, craft=5, room=3, adena=10**11,
                          position=[1, -2, 3], recipes=[4, 5], needs={57: 3}, at=T)],
        "commissions": [filled(Commission, item_id=57, buyer="Ann", price=9, town="Dion", at=T)],
        "offline": {"left_at": T, "kind": "sell", "listed": [{"item_id": 57, "count": 1, "price": 2}], "adena": 5,
                    "bag": {"57": 1}, "at": [-1, -2, -3], "name": "Borvik"},
        "orders": {"chosen": 57, "best": 0.5, "best_at": T, "left": {"58": T}},
        "stockroom": {"known": True, "counts": {"57": 10**10, "58": 1}},
        "stowed": [57, 58],
        "state": filled(State, done_quests=[20, 1], failed={"x": 1}, fruitless={"5": 3}, quest_pace={"5": [1.5, 2.0]},
                        quest_slow={"6": 12}, quest_lacks={"7": {"57": 2}}, quest_deaths={"7": [T]}, deaths=3, started=T,
                        profession=54, tutorial_done=True, helper_met=True, gem_done=True, no_warehouse=[30005],
                        guild_coupons=[1], mana_waited=5.5, income=[1.5, 200.0], recipes_passed=2.5, raised=20,
                        pets={"asked": [30072], "seen": True, "own": {"268435457": {"kind": 2375, "since": T, "level": 17, "fallen": 1}}},
                        soul={"stored": {"4634": 2}, "fetched": T, "asked": T, "grown": 7}),
        "status": {"account": account, "agent": agent, "name": "Borvik", "class_id": 54, "level": 20, "exp": 10**10,
                   "sp": 5, "adena": 6, "area": "Dion", "position": [1, 2, -3], "step": ["hunt", 5], "result": "ok",
                   "deaths": 3, "done_quests": [20, 1], "skills": 9, "time": T, "started": T},
        "signs": {"period": 1, "winner": 2, "seals": {"1": 2}, "cabal": 1, "seal": 3, "seen_at": T, "cabal_at": T,
                  "contributed": 50, "rewarded": True},
        "enchant": {"rest_until": T, "raised": 5, "broken": 1},
        "mode": {"kind": "lead", "args": {"radius": 5}, "why": "test", "time": T, "account": account},
        "tuning": {"retreat": 0.5},
    }
    return json.loads(json.dumps(out))
