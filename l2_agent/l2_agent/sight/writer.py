"""The agent's end: writes the picture of its character while somebody watches, and costs next to nothing otherwise."""

from __future__ import annotations

import json
import logging

from .files import sight_file, watch_file, watched
from .snapshot import snapshot
from .verdict import Verdicts

log = logging.getLogger(__name__)

#: how often it looks for a watcher, and how often it writes for one
LOOKS_S, WRITES_S = 1.0, 0.5


class SightWriter:
    """Ticks with the session of one character."""

    def __init__(self, character):
        self.character = character
        self.verdicts = Verdicts.of(character.session)
        self.mark = watch_file(character.cfg.state_dir, character.account)
        self.path = sight_file(character.cfg.state_dir, character.account)
        self._looked_at = self._wrote_at = 0.0
        self._failed = False

    def tick(self, now: float) -> None:
        """Session ticker."""
        if now - self._looked_at >= LOOKS_S:
            self._looked_at = now
            self.verdicts.switch(watched(self.mark, now))
        if not self.verdicts.on or now - self._wrote_at < WRITES_S:
            return
        self._wrote_at = now
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snapshot(self.character, now), ensure_ascii=False, separators=(",", ":"), default=float))
            tmp.replace(self.path)
            self._failed = False
        except Exception:  # noqa: BLE001 - to be watched must never stop the game
            if not self._failed:
                log.exception("Sight")
            self._failed = True
