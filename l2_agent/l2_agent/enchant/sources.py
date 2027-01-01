"""
Repeatable quests whose tokens are traded for adena or, by a lottery, for enchant scrolls: what a token is worth to this
player in the best of its trades, and a round of such a quest. The table is the knowledge service's
(``kbservice/enchant_sources.json``, read from the quests' scripts).

The server's lotteries pay less than the plain trade unless a scroll is worth much to the player, so most sell the tokens;
one who loves risk overrates the rare prize and now and then plays.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from . import rules
from .choice import EnchantChoice

log = logging.getLogger(__name__)

ADENA = 57
#: a prize is a dream below this chance; who loves risk feels it so many times its worth at the most, who fears it none
RARE, DREAMT = 0.3, 4.0
#: kills a quest gets in a round, an estimate: a third of the 90 an hour of the runs
ROUND_KILLS = 30
#: with fewer tokens it does not go to the town
WORTH_A_TRIP = 30
#: how much more a quest is liked for what its tokens bring, at the most
WORTH_LIKED = 0.3
#: more trades than this are not done at one visit
TRADES_MOST = 20


@dataclass(frozen=True)
class Trade:
    """One thing an NPC gives for the tokens: ``needs`` of them (``all_of``: it takes all there are)."""

    npc: int
    path: tuple[str, ...]
    needs: int
    fee: int
    all_of: bool
    out: tuple[tuple[float, dict[int, int]], ...]


@dataclass(frozen=True)
class TokenQuest:
    id: int
    start: int
    level: int
    tokens: tuple[int, ...]
    gives: dict[int, float]
    trades: tuple[Trade, ...]


def read_table(table: dict) -> dict[int, TokenQuest]:
    return {int(i): TokenQuest(int(i), q["start"], q["level"], tuple(q["tokens"]), {int(n): p for n, p in q["gives"].items()}, tuple(
        Trade(t["npc"], tuple(t["path"]), t["needs"], t["fee"], t["all"],
              tuple((p, {int(k): n for k, n in got.items()}) for p, got in t["out"])) for t in q["trades"]))
            for i, q in (table or {}).get("quests", {}).items()}


class ScrollSources:
    """``quests``: the character's :class:`~l2_agent.quests.QuestRunner`."""

    def __init__(self, session, quests, choice: EnchantChoice):
        self.session = session
        self.quests = quests
        self.choice = choice

    @property
    def table(self) -> dict[int, TokenQuest]:
        return self.session.knowledge.scroll_sources(read_table) or {}

    # -- what it is worth --------------------------------------------------------------------------------------------

    def item_worth(self, item_id: int) -> float:
        """One of the item, to this player: a scroll it would read is worth what it does for it."""
        if item_id == ADENA:
            return 1.0
        sold = self.choice.sells_for(item_id)
        scroll = rules.SCROLLS.get(item_id)
        uses = self.choice.uses(scroll)[self.session.item_count(item_id):] if scroll is not None else []
        return max(sold, uses[0] if uses else 0.0)

    def brings(self, trade: Trade) -> float:
        """What the player expects of the trade, as it feels it."""
        dream = 1.0 + (DREAMT - 1.0) * max(self.choice.taste.persona.risk - 0.5, 0.0) * 2.0
        total = -float(trade.fee)
        for chance, got in trade.out:
            for item_id, count in got.items():
                rare = chance < RARE and item_id in rules.SCROLLS
                total += chance * count * self.item_worth(item_id) * (dream if rare else 1.0)
        return total

    def _a_token(self, trade: Trade) -> float:
        return self.brings(trade) / trade.needs

    def trade(self, quest: TokenQuest, tokens: int | None = None) -> Trade | None:
        """The trade it likes best, of those ``tokens`` and its adena are enough for (``None``: of all)."""
        fits = [t for t in quest.trades if tokens is None or tokens >= t.needs and self.session.adena >= t.fee]
        best = max(fits, key=self._a_token, default=None)
        return best if best is not None and self.brings(best) > 0 else None

    def liked(self, quest_id: int, minute: float) -> float:
        """How much more the quest is liked for its tokens; ``minute``: the adena a minute of play brings."""
        quest = self.table.get(int(quest_id))
        trade = self.trade(quest) if quest is not None else None
        if trade is None:
            return 0.0
        gain = ROUND_KILLS * sum(quest.gives.values()) / len(quest.gives) * self._a_token(trade)
        return WORTH_LIKED * gain / (gain + max(minute, 1.0) * 10.0)

    # -- a round of it -------------------------------------------------------------------------------------------------

    def tokens(self, quest: TokenQuest) -> int:
        return sum(self.session.item_count(i) for i in quest.tokens)

    def run(self, quest_id: int, pause: Callable[[], bool], stop: Callable[[], bool], timeout: float) -> str:
        """
        Take the quest, hunt its tokens and trade them: ``paused`` after a round (it can be done again and again),
        ``refused`` when it did not start, ``stuck`` when its NPC or its monsters were not reached.
        """
        quest, runner = self.table[int(quest_id)], self.quests
        facts = runner.book.facts(quest_id)
        if quest_id not in runner.refresh():
            if runner.advance(quest.start, facts) is None:
                return "stuck"
            if quest_id not in runner.refresh():
                return "refused"
        liked = self.trade(quest)
        goal = max(liked.needs if liked is not None else 1, WORTH_A_TRIP)
        reason = "done"
        if self.tokens(quest) < goal:
            before = self.tokens(quest)
            reason = runner.hunt_spread(facts, until=lambda: self.tokens(quest) >= goal or pause() or stop(),
                                        timeout=timeout, max_deaths=3).reason
            log.info("[%s] %d tokens more, %d now: %s", facts.name, self.tokens(quest) - before, self.tokens(quest), reason)
            if self.tokens(quest) == before and reason in ("no way", "no spawn"):
                return "stuck"
        if stop():
            return "paused"
        # fewer than a trip to the town is worth are kept for the next round, unless there will be none soon
        if liked is not None and self.tokens(quest) >= (goal if reason in ("done", "timeout") else liked.needs):
            return "paused" if self.cash(quest, facts) or not self.tokens(quest) else "stuck"
        return "paused"

    def cash(self, quest: TokenQuest, facts) -> int:
        """Trade the tokens, the best trade first; how many trades were done."""
        done = 0
        while done < TRADES_MOST and (trade := self.trade(quest, self.tokens(quest))) is not None:
            if done and trade != self.trade(quest):
                break  # the rest waits until there are enough again
            before, adena = self.tokens(quest), self.session.adena
            self._trade(trade, facts)
            if not self.session.wait_until(lambda: self.tokens(quest) < before, 3.0):
                log.info("[%s] %s did not take the tokens", facts.name, self.session.knowledge.npc_name(trade.npc))
                break
            done += 1
            log.info("[%s] %d tokens traded at %s, %+d adena", facts.name, before - self.tokens(quest),
                     self.session.knowledge.npc_name(trade.npc), self.session.adena - adena)
            self.session.idle(0.5)
        return done

    def _trade(self, trade: Trade, facts) -> None:
        dialog = self.quests.open(trade.npc, facts)
        for event in trade.path:
            link = next((lk for lk in dialog.links if event in lk.command), None) if dialog is not None else None
            if link is None:
                return
            dialog = self.quests.talker.follow(link)
