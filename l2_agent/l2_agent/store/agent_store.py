"""What one player and one of its characters keep, each piece under its own name."""

from __future__ import annotations

from .base import Record, Store


class AgentStore:
    """What a player keeps for itself, whichever of its characters it plays. ``agent``: its name in our files."""

    def __init__(self, store: Store, agent: str):
        self.store = store
        self.agent = agent

    def _record(self, kind: str) -> Record:
        return self.store.record(kind, self.agent)

    def character(self, account: str, home: str = "") -> CharacterStore:
        """``home``: the account the player is known by, when this is not it."""
        return CharacterStore(self.store, account, self.agent if account == (home or account) else account)

    @property
    def persona(self) -> Record:
        return self._record("persona")

    @property
    def aims(self) -> Record:
        return self._record("aims")

    @property
    def needs(self) -> Record:
        return self._record("needs")

    @property
    def roster(self) -> Record:
        return self._record("roster")

    @property
    def social(self) -> Record:
        """The people it knows."""
        return self._record("social")

    @property
    def clan_heard(self) -> Record:
        """What its talk heard of the clans; the character's own clan life is :attr:`CharacterStore.clan`."""
        return self._record("clan_heard")

    @property
    def prices(self) -> Record:
        return self._record("prices")

    @property
    def demand(self) -> Record:
        return self._record("demand")

    @property
    def clientele(self) -> Record:
        return self._record("clientele")

    @property
    def crafters(self) -> Record:
        """The crafters it has met."""
        return self._record("crafters")

    @property
    def raids(self) -> Record:
        """What it knows of the raid bosses, and its trips to them."""
        return self._record("raids")

    @property
    def circle(self) -> Record:
        """What its characters make for one another."""
        return self._record("circle")


class CharacterStore:
    """
    What is one character's alone. ``own``: the name some of its pieces go by; those of a player's first character bear the
    player's, from the time when a player had one.
    """

    def __init__(self, store: Store, account: str, own: str = ""):
        self.store = store
        self.account = account
        self.own = own or account
        store.same(self.own, account)

    def append(self, rows: list) -> None:
        """What happened to it, for the history."""
        self.store.append(self.account, rows)

    @property
    def login(self) -> Record:
        """Its account on the login server, with the password."""
        return self.store.record("account", self.account)

    @property
    def state(self) -> Record:
        return self.store.record("state", self.account)

    @property
    def status(self) -> Record:
        """What it tells of itself once a minute, for the others who look."""
        return self.store.record("status", self.account)

    @property
    def signs(self) -> Record:
        return self.store.record("signs", self.account)

    @property
    def enchant(self) -> Record:
        """What its tries at enchanting came to, and until when it leaves it."""
        return self.store.record("enchant", self.account)

    @property
    def stockroom(self) -> Record:
        """What lies in its warehouse."""
        return self.store.record("stockroom", self.account)

    @property
    def stockroom_of_customer(self) -> Record:
        """The same of one that does not craft itself: kept under the other name since before."""
        return self.store.record("stockroom", self.own)

    @property
    def stowed(self) -> Record:
        """The items it put into the warehouse because it could not sell them."""
        return self.store.record("stowed", self.own)

    @property
    def tuning(self) -> Record:
        return self.store.record("tuning", self.account)

    @property
    def mode(self) -> Record:
        """What its mind had it do last."""
        return self.store.record("mode", self.account)

    @property
    def clan(self) -> Record:
        return self.store.record("clan", self.own)

    @property
    def commissions(self) -> Record:
        return self.store.record("commissions", self.own)

    @property
    def offline(self) -> Record:
        """The store it left in the game."""
        return self.store.record("offline", self.own)

    @property
    def orders(self) -> Record:
        """What it has a crafter make."""
        return self.store.record("orders", self.own)
