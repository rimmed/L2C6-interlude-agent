"""
Hot reload of the mind's own code, so a change needs no new login (the party sees no one leave).

:class:`HotReload` looks at the files of :data:`MODULES` (at most every :data:`LOOK_EVERY_S`) and, when one changed,
loads it again and moves the running objects onto the new code:

* the module is reloaded in place; its counters (:data:`CARRY`) keep counting where they were;
* the names other modules took from it (``from .directives import parse_command``) point to the new ones;
* the objects of its classes (the mind's book, feed, chatter, tuning, the mind itself) get the new class: their state
  stays, their methods are the new ones; the bound methods kept in the session's listeners and tickers and in the
  objects themselves are bound again.

A file that does not load keeps the old code (see the log). What it cannot do: an attribute a new ``__init__`` adds is
missing on an old object (give it a class-level default), and a change of the session, the combat or the navigation
still needs a new login. ``party_play.py`` / ``healer.py`` are reloaded by ``mind._reload_party_play`` (the play is
built anew).
"""

from __future__ import annotations

import importlib
import logging
import sys
import time
import types
from pathlib import Path

log = logging.getLogger(__name__)

PACKAGE = __name__.rsplit(".", 1)[0]
#: the modules reloaded, in this order (a module after those it imports)
MODULES = ("tuning", "directives", "chat", "events", "mind")
#: module state carried over a reload
CARRY = {"directives": ("_ids",), "events": ("_seq",)}
LOOK_EVERY_S = 3.0


class HotReload:
    """Watches the mind's modules for one running :class:`mind.Mind`."""

    def __init__(self, modules: tuple[str, ...] = MODULES):
        self.modules = modules
        self._mtimes: dict[str, float] = {}
        self._looked = 0.0
        self._pending = False
        for name in modules:
            mtime = self._mtime(name)
            if mtime is not None:
                self._mtimes[name] = mtime

    @staticmethod
    def _mtime(name: str) -> float | None:
        module = sys.modules.get(f"{PACKAGE}.{name}")
        try:
            return Path(module.__file__).stat().st_mtime if module is not None else None
        except OSError:
            return None

    def changed(self) -> list[str]:
        return [n for n in self.modules if self._mtime(n) not in (None, self._mtimes.get(n))]

    def pending(self, now: float | None = None) -> bool:
        """Whether a file changed (looked at most every ``LOOK_EVERY_S``): a step may end early for the reload."""
        now = time.time() if now is None else now
        if not self._pending and now - self._looked >= LOOK_EVERY_S:
            self._looked = now
            self._pending = bool(self.changed())
        return self._pending

    def reload(self, objects: list, hooks: list[list]) -> list[str]:
        """
        Reload what changed; ``objects`` move to the new classes, the bound methods in the ``hooks`` lists (the
        session's listeners, tickers) are bound again. The names of the modules reloaded.
        """
        self._pending = False
        done = []
        for name in self.changed():
            self._mtimes[name] = self._mtime(name)
            if _reload(f"{PACKAGE}.{name}", objects):
                done.append(name)
        if done:
            _rebind(objects, hooks)
        return done


def _reload(full: str, objects: list) -> bool:
    module = sys.modules[full]
    before = dict(vars(module))
    try:
        module = importlib.reload(module)
    except Exception:
        log.exception("%s does not load: the old code plays on", full)
        vars(module).update(before)  # a failed reload may have run half the file
        return False
    short = full.rsplit(".", 1)[1]
    for name in CARRY.get(short, ()):
        if name in before:
            setattr(module, name, before[name])
    new = vars(module)
    # names taken from the module by the others of the package
    for other in list(sys.modules.values()):
        if other is module or not isinstance(other, types.ModuleType) or not other.__name__.startswith(PACKAGE):
            continue
        space = vars(other)
        for name, value in list(space.items()):
            if name in before and value is before[name] and name in new and not isinstance(value, types.ModuleType):
                space[name] = new[name]
    # the running objects of its classes
    for obj in objects:
        cls = type(obj)
        if cls.__module__ == full and isinstance(new.get(cls.__name__), type):
            obj.__class__ = new[cls.__name__]
    log.info("%s reloaded", full)
    return True


def _rebind(objects: list, hooks: list[list]) -> None:
    """Bound methods of ``objects`` kept in the ``hooks`` lists or in the objects' attributes: bound to the new code."""
    owners = {id(o) for o in objects}

    def fresh(value):
        if isinstance(value, types.MethodType) and id(value.__self__) in owners:
            return getattr(value.__self__, value.__func__.__name__, value)
        return value

    for hook in hooks:
        hook[:] = [fresh(v) for v in hook]
    for obj in objects:
        for name, value in list(getattr(obj, "__dict__", {}).items()):
            if isinstance(value, types.MethodType):
                setattr(obj, name, fresh(value))
