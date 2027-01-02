"""
The orders a character gives its pet, and whether the server followed them: call it and send it back, give it things and take them,
let it use them, its name, its skills, getting on and off. When to do what is decided elsewhere.

A dead pet can be raised but not sent back, and a starved one obeys nothing. Each order says ``True`` only when the server's
packets show the effect; those of a fight (follow, attack, skill) have none of their own and say that they were sent.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from l2_client import packets

from ..journal import REFUSED, recorded
from .bag import PetBag
from .book import PetBook, PetKind

#: the summon of PetInfo that is a pet and no servitor
PET = 2
#: the actions of the panel (``RequestActionUse.java``); following is switched on and off by the same one
FOLLOW, ATTACK, STOP, SEND_BACK, RIDE = 15, 16, 17, 19, 38
#: /dismount of the chat, which gets one off a hungry mount too (``Dismount.java``)
GET_OFF = 62
#: the call is a cast of 5 s, asked for again no sooner than 1.6 s later (FloodProtector.ini)
CALL_S, CALL_AGAIN_S = 9.0, 1.7
#: the list of its bag comes this soon after the pet
BAG_S = 2.0
ANSWER_S = 4.0
#: under so much percent of its food it does not go back into its collar
SENT_BACK_FED = 40.0
#: how near the mount must stand to get on
MOUNT_REACH = 200.0
NAME_MOST = 8
#: what the server says when it will not (``SystemMessageId.java``)
NO = {543: "there is one already", 544: "it cannot carry that", 545: "its bag is full", 546: "too heavy for it", 578: "in a fight",
      579: "it is in a fight", 584: "the name is taken", 589: "it is dead", 591: "a wrong letter in the name", 594: "it is hungry",
      695: "it has a name", 972: "it cannot use that", 1008: "it is hungry", 1009: "dead", 1010: "it is dead", 1011: "it is in a fight",
      1012: "in a fight", 1013: "sitting", 1846: "too far from it", 1864: "it does not obey", 1918: "it is too strong for its owner"}


def _order(what: str) -> Callable:
    """Records the order as an action ``pet`` for the watcher."""
    return recorded("pet", lambda self, *args, **kw: {"do": what, "of": args[0] if args else next(iter(kw.values()), None)})


class PetControl:
    """The pet of one character: one for a session (:meth:`of`)."""

    def __init__(self, session, book: PetBook | None = None):
        self.session = session
        self.book = book or PetBook()
        self.bag = PetBag(session)
        self._called_at = 0.0
        #: the pet that was told to stay (it follows by itself once called)
        self._stays = 0

    @classmethod
    def of(cls, session) -> PetControl:
        control = getattr(session, "pet_control", None)
        if not isinstance(control, cls):
            control = session.pet_control = cls(session)
        return control

    # -- what there is ----------------------------------------------------------------------------------------------

    @property
    def pet(self) -> dict | None:
        """The pet that is out, dead or alive; ``None``: none, or a servitor is."""
        pet = getattr(self.session.char, "pet", None)
        return pet if pet and pet.get("summon_type") == PET else None

    @property
    def kind(self) -> PetKind | None:
        return self.book.kind(self.pet["npc_id"]) if self.pet else None

    @property
    def fed(self) -> float | None:
        """How full it is, in percent."""
        pet = self.pet
        return 100.0 * pet["left"] / pet["lasts"] if pet and pet.get("lasts") else None

    @property
    def obeys(self) -> bool:
        return self.pet is not None and not self.pet.get("dead") and self.fed != 0.0

    @property
    def follows(self) -> bool:
        return self.obeys and self._stays != self.pet["object_id"]

    @property
    def riding(self) -> bool:
        return bool(self.session.char.mount_type)

    def own(self) -> list[tuple[dict, PetKind]]:
        """The pets in the bag: the item that calls each (its enchantment is the level of the pet) and the kind."""
        pairs = ((item, self.book.called_by(item.get("item_id"))) for item in self.session.char.items)
        return [(item, kind) for item, kind in pairs if kind is not None]

    # -- out and back -----------------------------------------------------------------------------------------------

    @_order("call")
    def call(self, collar: int) -> bool:
        """Call the pet of this collar (its object id) and wait for it."""
        s = self.session
        if s.char.pet or self.riding:
            return self._no("there is one already")
        if s.world.sitting:
            return self._no("sitting")
        kind = next((k for item, k in self.own() if item["object_id"] == collar), None)
        if kind is None:
            return self._no("no such collar")
        s.idle(max(0.0, self._called_at + CALL_AGAIN_S - time.time()))
        since = self._called_at = time.time()
        s.send(packets.build_use_item(collar))
        if not self._until(lambda: self.pet is not None, since, CALL_S, broken=True):
            return False
        s.wait_until(lambda: self.pet is None or self.pet.get("bag_seen"), BAG_S)
        # who logged out with a pet gets it back at its first step or click, whatever was asked for
        return self.kind == kind or self._no("another one came back")

    @_order("send back")
    def send_back(self) -> bool:
        """Into its collar, with all it carries."""
        if not self._can():
            return False
        if self.fed is not None and self.fed < SENT_BACK_FED:
            return self._no("it is hungry")
        return self._act(SEND_BACK, lambda: self.pet is None)

    # -- orders -----------------------------------------------------------------------------------------------------

    def follow(self, on: bool = True) -> bool:
        """Come along, or stay where it is."""
        if not self.obeys:
            return False
        if self.follows != on:
            self.session.send(packets.build_request_action_use(FOLLOW))
            self._stays = 0 if on else self.pet["object_id"]
        return True

    def attack(self, target: int) -> bool:
        """At this one (its object id), which becomes the character's own target."""
        return self._at(target, ATTACK)

    def stop(self) -> bool:
        """Break off what it does."""
        if not self.obeys:
            return False
        self.session.send(packets.build_request_action_use(STOP))
        return True

    def skill(self, skill_id: int, target: int | None = None) -> bool:
        """One of its own skills (``PetKind.skills``), a blow at the character's target or at ``target``."""
        kind = self.kind
        found = next((k for k in kind.skills if k.skill_id == skill_id), None) if kind else None
        return found is not None and self._at(target, found.action)

    def _at(self, target: int | None, action: int) -> bool:
        s = self.session
        if not self.obeys:
            return False
        if target is not None and target != s.world.target_id:
            s.send(packets.build_action(target, *map(int, s.position)))
        s.send(packets.build_request_action_use(action))
        return True

    # -- its bag ----------------------------------------------------------------------------------------------------

    @_order("give")
    def give(self, item_id: int, count: int = 1) -> bool:
        """Put so many pieces of an item into its bag, as many as one stack has of it."""
        s = self.session
        if not self._alive():
            return False
        s.pump(0.0)  # shots and potions go by themselves, and to offer more than there is counts as cheating
        mine = next((i for i in s.items_of(item_id) if not i.get("equipped")), None)
        if mine is None:
            return self._no("none in the bag")
        if not self.bag.free_slots and not self.bag.count(item_id):
            return self._no("its bag is full")
        before, since = self.bag.count(item_id), time.time()
        s.transact(packets.build_give_item_to_pet(mine["object_id"], min(count, int(mine["count"]))))
        return self._until(lambda: self.bag.count(item_id) > before, since, ANSWER_S)

    @_order("take")
    def take(self, item_id: int, count: int = 1) -> bool:
        """Take so many pieces of an item out of its bag."""
        s = self.session
        if self.pet is None:
            return self._no("no pet")
        s.pump(0.0)  # it eats and drinks by itself
        its = next((i for i in self.bag.items_of(item_id) if not i["equipped"]), None)
        if its is None:
            return self._no("none in its bag")
        before, since = self.bag.count(item_id), time.time()
        s.transact(packets.build_get_item_from_pet(its["object_id"], min(count, int(its["count"]))))
        return self._until(lambda: self.bag.count(item_id) < before, since, ANSWER_S)

    @_order("use")
    def use(self, item_id: int) -> bool:
        """It eats, drinks, puts on or takes off an item of its own bag."""
        if not self._alive():
            return False
        its = next(iter(self.bag.items_of(item_id)), None)
        if its is None:
            return self._no("none in its bag")
        object_id, count, worn, since = its["object_id"], its["count"], its["equipped"], time.time()
        self.session.send(packets.build_pet_use_item(object_id))

        def used() -> bool:
            now = self.bag.item(object_id)
            return now is None or now["count"] < count or now["equipped"] != worn

        return self._until(used, since, ANSWER_S)

    def drink(self, item_id: int) -> bool:
        """A potion out of its bag in the middle of a fight: asked for, not waited for."""
        its = next(iter(self.bag.items_of(item_id)), None) if self.obeys else None
        if its is not None:
            self.session.send(packets.build_pet_use_item(its["object_id"]))
        return its is not None

    # -- its name ---------------------------------------------------------------------------------------------------

    @_order("name")
    def name(self, name: str) -> bool:
        """Name it: once for all its life, letters and digits, and no two of a kind alike."""
        if not self._can():
            return False
        if self.pet.get("name"):
            return self._no("it has a name")
        if not name.isalnum() or len(name) > NAME_MOST:
            return self._no("no name for a pet")
        since = time.time()
        self.session.send(packets.build_change_pet_name(name))
        return self._until(lambda: (self.pet or {}).get("name") == name, since, ANSWER_S)

    # -- on its back ------------------------------------------------------------------------------------------------

    @_order("mount")
    def mount(self) -> bool:
        """Get on. The server takes weapon and shield off, and the pet is gone from the ground while it is ridden."""
        s = self.session
        if self.riding:
            return True
        if not self._can():
            return False
        if not self.pet.get("mountable"):
            return self._no("nobody rides it")
        if s.world.sitting:
            return self._no("sitting")
        kind = self.kind
        if kind is not None and self.fed is not None and self.fed < kind.hungry:
            return self._no("it is hungry")
        if s.distance(self.pet["x"], self.pet["y"]) > MOUNT_REACH:
            return self._no("too far from it")
        return self._act(RIDE, lambda: self.riding)

    @_order("dismount")
    def dismount(self) -> bool:
        """Get off. The mount is back in its bugle then, to be called anew."""
        if not self.riding or self._act(RIDE, lambda: not self.riding):
            return True
        since = time.time()
        self.session.send(packets.build_user_command(GET_OFF))
        return self._until(lambda: not self.riding, since, ANSWER_S)

    # -- helpers ----------------------------------------------------------------------------------------------------

    def _no(self, why: str) -> bool:
        self.session.journal.hint(REFUSED, why)
        return False

    def _alive(self) -> bool:
        """Whether there is one to be given something: a starved one takes its food."""
        if self.pet is not None and not self.pet.get("dead"):
            return True
        return self._no("no pet" if self.pet is None else "it is dead")

    def _can(self) -> bool:
        """Whether an order makes sense now."""
        return self._alive() and (self.obeys or self._no("it does not obey"))

    def _act(self, action: int, done: Callable[[], bool]) -> bool:
        since = time.time()
        self.session.send(packets.build_request_action_use(action))
        return self._until(done, since, ANSWER_S)

    def _until(self, done: Callable[[], bool], since: float, timeout: float, broken: bool = False) -> bool:
        """Wait for the effect, or for the server's refusal; a ``broken`` cast ends the wait too."""
        s = self.session

        def refusal() -> str | None:
            said = next((NO[m] for t, m in s.system_messages if t >= since and m in NO), None)
            return said or ("the cast was broken off" if broken and s.cast_broken_at > since else None)

        s.wait_until(lambda: done() or refusal() is not None or s.world.dead, timeout)
        if done():
            return True
        why = refusal()
        return self._no(why) if why else False
