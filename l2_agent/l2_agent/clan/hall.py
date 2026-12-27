"""
A clan hall bought at the auction: the leader of a clan of level 2 or higher looks at the halls for sale at an
auctioneer, bids with the adena of the clan's warehouse (one hall at a time; a tenth of a bid is lost when it is taken
back) and gets the hall when the auction ends with its bid the highest. The weekly lease is taken from the clan's
warehouse by the server; a clan that cannot pay loses the hall.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from ..dialog import Talker
from ..session import Link, Session
from ..travel import Traveller

log = logging.getLogger(__name__)

#: a clan bids from this level
HALL_LEVEL = 2
#: weeks of lease a careful leader keeps in the warehouse beyond its bid
LEASE_WEEKS = 4
#: the list is looked at again after so long
LOOK_EVERY_S = 6 * 3600.0


@dataclass
class Auction:
    """One hall for sale."""

    id: int
    name: str
    min_bid: int
    place: str = ""
    lease: int = 0


def parse_auctions(html: str) -> list[Auction]:
    """The auctioneer's list: a row a hall, with its place, its name (the link ``bidding <id>``) and the least bid."""
    out = []
    for row in re.findall(r"<tr>(.*?)</tr>", html, re.S | re.I):
        link = re.search(r'_bidding (\d+)"[^>]*>(.*?)</a>', row, re.S)
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)]
        if link is None or len(cells) < 4 or not cells[-1].isdigit():
            continue
        out.append(Auction(int(link.group(1)), re.sub(r"<[^>]+>", "", link.group(2)).strip(), int(cells[-1]), cells[0]))
    return out


def _number(html: str, label: str) -> int:
    """The number that follows ``label`` on a page (0: none)."""
    found = re.search(re.escape(label) + r".*?(\d[\d,]*)", re.sub(r"<[^>]+>", " ", html), re.S)
    return int(found.group(1).replace(",", "")) if found else 0


class HallDesk:
    """The character at the auctioneer."""

    def __init__(self, session: Session, traveller: Traveller, talker: Talker):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        self.auctions: list[Auction] = []
        self.looked_at = 0.0
        #: the clan's bid: {auction, name, amount, at}
        self.bid_on: dict = {}
        self.refusal = ""

    def auctioneer(self) -> int | None:
        return self.traveller.nearest_type("Auctioneer")

    def stale(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) - self.looked_at > LOOK_EVERY_S

    def affordable(self, bank_adena: int) -> Auction | None:
        """The cheapest hall the clan's warehouse pays for with a month of lease left (lease unknown: a tenth)."""
        fits = [a for a in self.auctions if a.min_bid + LEASE_WEEKS * (a.lease or a.min_bid // 40) <= bank_adena]
        return min(fits, key=lambda a: a.min_bid) if fits else None

    def cheapest(self) -> Auction | None:
        return min(self.auctions, key=lambda a: a.min_bid) if self.auctions else None

    def _open(self, pattern: str):
        npc_id = self.auctioneer()
        dialog = self.traveller.visit(npc_id) if npc_id is not None else None
        if dialog is None:
            self.refusal = "no auctioneer in reach"
            return None
        link = self.talker.choose(dialog, pattern)
        if link is None:
            self.refusal = "the auctioneer does not show its list"
            return None
        return self.talker.follow(link)

    def look(self) -> list[Auction]:
        """Read the halls for sale (all the pages of the list)."""
        self.refusal = ""
        dialog = self._open(r"_list$")
        if dialog is None:
            return []
        found = {a.id: a for a in parse_auctions(dialog.html)}
        for page in [link for link in dialog.links if re.search(r"_list \d+$", link.command)][1:6]:
            more = self.talker.follow(page)
            if more is not None:
                found.update({a.id: a for a in parse_auctions(more.html)})
        self.auctions = sorted(found.values(), key=lambda a: a.min_bid)
        self.looked_at = time.time()
        mine = self.own_bid()  # after a restart the clan's bid is known only to the server; a lost one is gone
        self.bid_on = {**self.bid_on, **mine, "at": self.bid_on.get("at", time.time())} if mine else {}
        log.info("Clan halls for sale: %d, from %s adena", len(self.auctions),
                 self.auctions[0].min_bid if self.auctions else "-")
        return self.auctions

    def own_bid(self) -> dict:
        """
        The clan's bid as the auctioneer shows it (``{}``: none). The server takes only the links of the page it
        showed last, and "My selected items" is on the first one: the talk begins anew.
        """
        page = self._open(r"_selectedItems$")
        if page is None or "cancelBid" not in page.html:
            return {}
        name = re.search(r"Name of clan hall</font></td>\s*<td[^>]*>(.*?)</td>", page.html, re.S)
        return {"name": re.sub(r"<[^>]+>", "", name.group(1)).strip() if name else "",
                "amount": _number(page.html, "Bid price")}

    def bid(self, auction: Auction, amount: int) -> bool:
        """Bid ``amount`` of the clan's adena on a hall; true when the auctioneer then shows the bid as the clan's."""
        s = self.session
        self.refusal = ""
        dialog = self._open(r"_list$")
        link = self.talker.choose(dialog, rf"_bidding {auction.id}$")
        info = self.talker.follow(link) if link is not None else None
        if info is None:
            self.refusal = self.refusal or "the hall is not for sale any more"
            return False
        auction.lease = _number(info.html, "Rental fee for clan hall") or auction.lease
        form = self.talker.follow(self.talker.button(info, rf"_bid1 {auction.id}$") or
                                  Link("bypass", f"npc_{info.npc_object_id}_bid1 {auction.id}", "Bid"))
        if form is None or not self.talker.button(form, r"_bid \d+ \$bidprice"):
            self.refusal = "the auctioneer takes no bid (clan level below 2, another bid, or not the leader)"
            return False
        least, bank = _number(form.html, "minimum amount that can be bid is"), _number(form.html, "There are currently")
        if amount < least or amount > bank:
            self.refusal = f"bid {amount}: the least is {least}, the clan has {bank}"
            return False
        self.talker.submit(self.talker.button(form, r"_bid \d+ \$bidprice"), {"bidprice": amount},
                           expect=lambda: True)
        s.idle(1.0)
        mine = self.own_bid()
        ok = bool(mine)
        if ok:
            self.bid_on = {"auction": auction.id, "name": auction.name, "amount": amount, "at": time.time()}
        else:
            self.refusal = "the server did not take the bid"
        log.info("Bid of %d on %s: %s", amount, auction.name, "placed" if ok else self.refusal)
        return ok
