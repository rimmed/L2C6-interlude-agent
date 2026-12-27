"""
The clans the run begins with. The server keeps clans in its memory, so nothing is written to the database but the
leader's skill points: the leader founds the clan as a GM for the moment, then, a player again, puts the clan's goods into
its warehouse and invites the members, who say yes themselves.
"""

from __future__ import annotations

import logging
import time

from l2_client import packets

from .. import crowd, server
from ..gm import MASTER, command
from .people import ClanSeed

log = logging.getLogger(__name__)

ANSWER_S = 12.0


class Founder:
    """Makes the clans of the plan; what is there already is left as it is."""

    def __init__(self, people, model: str):
        self.people = {p.account: p for p in people}
        self.model = model

    def make(self, seed: ClanSeed) -> str:
        leader = self.people[seed.leader]
        missing = self._outside(seed)
        begun = self._stands(seed)
        if not begun:
            self._found(seed, leader)
        given = self._fill_bank(seed, leader) if seed.bank else {}
        joined = self._invite(seed, leader, [a for a in missing if a != seed.leader])
        return (f"level {seed.level}, {'there already' if begun else 'founded'} by {leader.name}, {joined} joined, "
                f"into the warehouse {given or 'nothing'}")

    # -- what there is ----------------------------------------------------------------------------------------------

    def _clan_of(self, accounts: list[str]) -> dict[str, str]:
        """The name of each one's clan, "" without one (reads)."""
        names = ",".join(f"'{self.people[a].name}'" for a in accounts)
        out = {}
        for line in server.sql("SELECT c.account_name, COALESCE(d.clan_name, '-') FROM characters c LEFT JOIN clan_data d "
                               f"ON d.clan_id=c.clanid WHERE c.char_name IN ({names})").splitlines():
            account, clan = line.split(None, 1)
            out[account.lower()] = "" if clan.strip() == "-" else clan.strip()
        if absent := [a for a in accounts if a.lower() not in out]:
            raise RuntimeError(f"not made yet: {absent}")
        return {a: out[a.lower()] for a in accounts}

    def _outside(self, seed: ClanSeed) -> list[str]:
        """Who is not in the clan yet; somebody in another one is an error."""
        clan = self._clan_of([seed.leader, *seed.members])
        if others := {a: c for a, c in clan.items() if c and c != seed.name}:
            raise RuntimeError(f"in another clan: {others}")
        return [a for a, c in clan.items() if not c]

    @staticmethod
    def _stands(seed: ClanSeed) -> bool:
        """The clan is there at its level (reads): its goods were given then, they come last."""
        row = server.sql(f"SELECT clan_level, reputation_score FROM clan_data WHERE clan_name='{seed.name}'").split()
        return bool(row) and int(row[0]) >= seed.level and int(row[1]) >= seed.reputation

    # -- the steps --------------------------------------------------------------------------------------------------

    def _session(self, p):
        from ...session import Session, SessionConfig  # noqa: PLC0415

        s = Session(SessionConfig(account=p.account, password=p.account + "pw", model=self.model))
        s.connect()
        s.idle(1.5)
        return s

    def _found(self, seed: ClanSeed, leader) -> None:
        """The clan at its level with its reputation, and the leader's points and things."""
        if seed.sp:
            server.sql(f"UPDATE characters SET sp={int(seed.sp)} WHERE {crowd._ours(leader)} AND online=0")
        if not server.set_access(leader.name, MASTER, account=leader.account):
            raise RuntimeError(f"{leader.name} is online or unknown")
        try:
            s = self._session(leader)
            try:
                s.send(packets.build_action(s.char.object_id, *map(int, s.position)))  # the commands are for the target
                s.idle(1.0)
                if not s.clan.in_clan:
                    command(s, f"pledge create {seed.name}", 3.0)
                if not s.wait_until(lambda: s.clan.in_clan, ANSWER_S):
                    raise RuntimeError(f"the clan {seed.name} was not founded")
                command(s, f"pledge setlevel {seed.level}", 2.0)
                if seed.reputation > s.clan.reputation:  # the command adds
                    command(s, f"pledge rep {seed.reputation - s.clan.reputation}", 2.0)
                if not s.wait_until(lambda: s.clan.level == seed.level, ANSWER_S):
                    raise RuntimeError(f"the clan {seed.name} is of level {s.clan.level}, not {seed.level}")
                crowd.handed(s, {i: s.item_count(i) + n for i, n in self._goods(seed).items()})
            finally:
                s.close()
                time.sleep(4.0)
        finally:
            crowd.settle(leader)  # whatever happened: nobody stays a GM

    @staticmethod
    def _goods(seed: ClanSeed) -> dict[int, int]:
        """What the leader gets: its own things and what it will put into the warehouse."""
        out = dict(seed.leader_has)
        for item_id, count in seed.bank.items():
            out[item_id] = out.get(item_id, 0) + count
        return out

    def _fill_bank(self, seed: ClanSeed, leader) -> dict[int, int]:
        """The leader puts in what the warehouse lacks of ``seed.bank``; what went in."""
        from ...clan.bank import ClanBank  # noqa: PLC0415
        from ..craft_test import _character  # noqa: PLC0415

        c = _character(leader.account, self.model)
        try:
            bank = ClanBank(c.session, c.traveller, c.equipment.trader)
            there = bank.stock() or {}
            wanted = {i: n - there.get(i, 0) for i, n in seed.bank.items() if n > there.get(i, 0)}
            given = bank.put(wanted) if wanted else {}
            if any(given.get(i, 0) < n for i, n in wanted.items()):
                raise RuntimeError(f"the clan's warehouse has {given} of {wanted}: {bank.refusal}")
            return given
        finally:
            c.log_out()
            time.sleep(4.0)

    def _invite(self, seed: ClanSeed, leader, accounts: list[str]) -> int:
        """The leader stands on the square and invites one after the other; how many said yes and are in."""
        if not accounts:
            return 0
        boss, joined = self._session(leader), 0
        try:
            for account in accounts:
                member = self._session(self.people[account])
                try:
                    joined += self._join(boss, member)
                finally:
                    member.close()
                    boss.idle(4.0)
        finally:
            boss.close()
            time.sleep(4.0)
        if joined < len(accounts):
            raise RuntimeError(f"{len(accounts) - joined} of {len(accounts)} did not get into {seed.name}")
        return joined

    @staticmethod
    def _join(boss, member) -> bool:
        for _ in range(2):
            boss.idle(1.0)  # it sees who came in
            boss.send(packets.build_request_join_pledge(member.char.object_id, packets.PLEDGE_MAIN))
            if member.wait_until(lambda: member.clan.invite is not None, ANSWER_S):
                member.idle(1.0)
                member.send(packets.build_answer_join_pledge(True))
                if member.wait_until(lambda: member.clan.in_clan, ANSWER_S):
                    return True
        return False


def check(people, seeds: list[ClanSeed]) -> list[str]:
    """What is not as planned with the clans, from the database (reads; the server writes a clan at once)."""
    names, wrong = {p.account.lower(): p.name for p in people}, []
    for seed in seeds:
        row = server.sql("SELECT clan_id, clan_level, reputation_score, "
                         "(SELECT char_name FROM characters c WHERE c.charId=d.leader_id) FROM clan_data d "
                         f"WHERE clan_name='{seed.name}'").split()
        if not row:
            wrong.append(f"{seed.name}: no such clan")
            continue
        clan_id, level, reputation, leader = row
        inside = set(server.sql(f"SELECT account_name FROM characters WHERE clanid={int(clan_id)}").lower().split())
        adena = int(server.sql(f"SELECT COALESCE(sum(count),0) FROM items WHERE owner_id={int(clan_id)} AND loc='CLANWH' "
                               "AND item_id=57").strip() or 0)
        out = {seed.leader.lower(), *map(str.lower, seed.members)} - inside
        faults = [text for bad, text in (
            (int(level) != seed.level, f"level {level}"), (int(reputation) < seed.reputation, f"reputation {reputation}"),
            (leader != names[seed.leader.lower()], f"led by {leader}"),
            (bool(out), f"without {sorted(out)}"),
            (adena < seed.bank.get(57, 0), f"{adena} adena in the warehouse")) if bad]
        if faults:
            wrong.append(f"{seed.name}: {', '.join(faults)}")
    return wrong
