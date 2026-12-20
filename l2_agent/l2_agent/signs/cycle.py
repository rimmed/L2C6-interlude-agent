"""
What the character knows about the Seven Signs cycle, as a player knows it: from the system messages of the server
(the period changes, the winner, the seals, its own joining) and from the first page of a priest, which tells the
period and who won. It is kept between runs: the client has no way to ask the server for it.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..dialog import html_text
from .catalog import AVARICE, COMPETITION, DAWN, DUSK, GNOSIS, NULL, PERIODS, RECRUITING, RESULTS, STRIFE, VALIDATION

log = logging.getLogger(__name__)

#: SystemMessageId -> what it tells (SystemMessageId.java, client ids)
COMPETITION_BEGUN = (1210, 1261)
COMPETITION_ENDED = 1211
VALIDATION_BEGUN, VALIDATION_ENDED = 1218, 1219
WON = {1240: DUSK, 1241: DAWN}
SEAL_TAKEN = {1212: (AVARICE, DAWN), 1213: (GNOSIS, DAWN), 1214: (STRIFE, DAWN),
              1215: (AVARICE, DUSK), 1216: (GNOSIS, DUSK), 1217: (STRIFE, DUSK)}
JOINED = {1273: DAWN, 1274: DUSK}
SEAL_CHOSEN = {1275: AVARICE, 1276: GNOSIS, 1277: STRIFE}
#: "Only a Lord of Dawn / Revolutionary of Dusk may use this": a gatekeeper turned the character away
GATE_REFUSED = (1301, 1302)
#: what the character knows is old after this long: the periods change on Mondays, but a GM may change them any time
STALE_S = 6 * 3600.0


class SignsCycle:
    """The period, the winner, the seals and the character's own side and seal."""

    def __init__(self, session, path: Path):
        self.session = session
        self.path = path
        self.period: int | None = None
        #: the side that won the last competition (in the results and validation periods), NULL: a tie
        self.winner: int | None = None
        #: seal -> side that owns it in this validation period
        self.seals: dict[int, int] = {}
        self.cabal = NULL
        self.seal = 0
        #: when the period / the character's side was learned last
        self.seen_at = 0.0
        self.cabal_at = 0.0
        #: the system messages of gatekeepers that turned the character away: when
        self.refused_at = 0.0
        #: what the character gave this cycle (contribution points) and whether it took its reward
        self.contributed = 0
        self.rewarded = False
        self._load()
        session.listeners.append(self._on_packet)

    # -- persistence -----------------------------------------------------------------------------------------------

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            d = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        self.period, self.winner = d.get("period"), d.get("winner")
        self.seals = {int(k): v for k, v in (d.get("seals") or {}).items()}
        self.cabal, self.seal = d.get("cabal", NULL), d.get("seal", 0)
        self.seen_at, self.cabal_at = d.get("seen_at", 0.0), d.get("cabal_at", 0.0)
        self.contributed, self.rewarded = d.get("contributed", 0), d.get("rewarded", False)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"period": self.period, "winner": self.winner, "seals": self.seals,
                                   "cabal": self.cabal, "seal": self.seal, "seen_at": self.seen_at,
                                   "cabal_at": self.cabal_at, "contributed": self.contributed,
                                   "rewarded": self.rewarded}))
        tmp.replace(self.path)

    # -- what it knows ---------------------------------------------------------------------------------------------

    @property
    def stale(self) -> bool:
        return self.period is None or time.time() - self.seen_at > STALE_S

    @property
    def joined(self) -> bool:
        return self.cabal != NULL

    @property
    def won(self) -> bool:
        """The character's side won the last competition (it matters in the validation period)."""
        return self.joined and self.winner == self.cabal

    def opens(self, kind: str) -> bool | None:
        """
        Whether a gatekeeper lets the character into a necropolis (``necro``) or catacomb (``cata``) now, as far as it
        knows (``DungeonGatekeeper.java``): in the competition anyone who joined; in the validation period the winners,
        if their side holds Avarice (necropolises) / Gnosis (catacombs); after a tie anyone who joined.
        ``None``: it does not know the period.
        """
        if self.period is None:
            return None
        if not self.joined:
            return False
        if self.period != VALIDATION:
            return True
        if self.winner == NULL:
            return True
        if self.winner is not None and self.winner != self.cabal:
            return False  # the losers stay out, whoever holds the seals
        if self.winner is None or not self.seals:
            return None  # the validation period, but who won and holds what it has not heard: try
        seal = AVARICE if kind == "necro" else GNOSIS
        return self.winner == self.cabal and self.seals.get(seal) == self.cabal

    def describe(self) -> str:
        return (f"{PERIODS.get(self.period, '?')}, side {self.cabal}, seal {self.seal}, winner {self.winner}, "
                f"seals {self.seals}")

    # -- learning --------------------------------------------------------------------------------------------------

    def _set_period(self, period: int, why: str) -> None:
        if period != self.period:
            log.info("Seven Signs: the %s period (%s)", PERIODS[period], why)
        if period == RECRUITING or (self.period == VALIDATION and period == COMPETITION):
            self.cabal, self.seal, self.winner, self.seals = NULL, 0, None, {}  # a new cycle: everybody starts over
            self.contributed, self.rewarded = 0, False
        if period == COMPETITION:
            self.winner, self.seals = None, {}
        self.period, self.seen_at = period, time.time()
        self.save()

    def _on_packet(self, body: bytes, now: float) -> None:
        if body[0] != G.SYSTEM_MESSAGE:
            return
        msg = packets.parse_system_message(body)
        mid = msg.get("msg_id") if msg else None
        if mid is None:
            return
        if mid in COMPETITION_BEGUN:
            self._set_period(COMPETITION, "server message")
        elif mid == COMPETITION_ENDED:
            self._set_period(RESULTS, "server message")
        elif mid == VALIDATION_BEGUN:
            self._set_period(VALIDATION, "server message")
        elif mid == VALIDATION_ENDED:
            self._set_period(RECRUITING, "server message")
        elif mid in WON:
            self.winner = WON[mid]
            self.save()
        elif mid in SEAL_TAKEN:
            seal, cabal = SEAL_TAKEN[mid]
            self.seals[seal] = cabal
            self.save()
        elif mid in JOINED:
            self.cabal, self.cabal_at = JOINED[mid], now
            self.save()
        elif mid in SEAL_CHOSEN:
            self.seal = SEAL_CHOSEN[mid]
            self.save()
        elif mid in GATE_REFUSED:
            self.refused_at = now

    def read_priest(self, html: str, priest_cabal: int) -> None:
        """
        What the first page of a Priest of Dawn / Dusk Priestess tells (``dawn_priest_*.htm``, ``dusk_priest_*.htm``):
        the period, and in the validation period whether the priest's side won.
        """
        text = html_text(html).lower()
        other = DUSK if priest_cabal == DAWN else DAWN
        if re.search(r"begone at once|go back under the rock|makes me want to puke", text):
            self.cabal, self.cabal_at = other, time.time()  # the other side's priest sends it away
            self.save()
            return
        if "competition period" in text:
            self._set_period(COMPETITION, "a priest")
        elif "scores are being" in text:
            self._set_period(RESULTS, "a priest")
        elif "initialization period" in text:
            self._set_period(RECRUITING, "a priest")
        elif "validation period" in text:
            if "no decisive victory" in text:
                self.winner = NULL
            elif "humiliating defeat" in text:
                self.winner = other
            else:
                self.winner = priest_cabal
            self._set_period(VALIDATION, "a priest")
            # the priest of a winning side whose side does not hold Gnosis sends 2c; with it 2a: the catacombs page
            # ("I want to teleport to the nearest Necropolis or Catacomb") is on both, so Gnosis stays as learned

    def read_seal_status(self, html: str) -> None:
        """The priest's "Seal Status" page (SevenSigns 20): the owner of each seal."""
        text = html_text(html)
        for seal, name in ((AVARICE, "Avarice"), (GNOSIS, "Gnosis"), (STRIFE, "Strife")):
            m = re.search(rf"{name}:\s*([A-Za-z ]+?)\]", text)
            if not m:
                continue
            owner = m.group(1).lower()
            self.seals[seal] = DAWN if "dawn" in owner else DUSK if "dusk" in owner else NULL
        self.save()

    def joined_as(self, cabal: int, seal: int) -> None:
        self.cabal, self.seal, self.cabal_at = cabal, seal, time.time()
        self.save()
