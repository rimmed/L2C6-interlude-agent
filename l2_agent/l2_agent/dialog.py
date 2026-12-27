"""
Talking to an NPC that stands next to the character: open its dialog and follow links. A dialog is the server's
HTML; its links are bypasses or links to other HTML files. Walking up to the NPC is :class:`travel.Traveller`'s.
"""

from __future__ import annotations

import logging
import random
import re
import time
from typing import Callable

from l2_client import packets

from .journal import recorded
from .session import Dialog, Link, Npc, Session

log = logging.getLogger(__name__)

#: the server drops a bypass that comes within FloodProtectorServerBypassInterval (300 ms) of the last one
BYPASS_INTERVAL_S = 0.5
#: a page is the last one when none followed for this long
PAGE_SETTLE_S = 0.4


def html_text(html: str) -> str:
    """The text of a dialog without tags, for logs and matching."""
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


class Talker:
    """Opens the dialogs of NPCs within reach and follows links."""

    def __init__(self, session: Session):
        self.session = session
        #: every dialog seen: (npc id, html) - the exploration report reads it
        self.seen: list[tuple[int, str]] = []
        self._bypass_at = 0.0
        self.rng = random.Random()

    def open(self, npc: Npc) -> Dialog | None:
        """Click ``npc``, which stands within reach, and return its first dialog; ``None`` when it does not answer."""
        s = self.session
        if s.world.sitting:  # an NPC has no word for who sits (it rested beside it after a fight)
            s.send(packets.build_request_action_use(0))
            s.wait_until(lambda: not s.world.sitting, 3.0)
        asked = time.time()
        x, y, z = s.position
        s.send(packets.build_action(npc.object_id, x, y, z))  # selects the NPC (talks to it when it already is)

        def opened() -> bool:
            return s.dialog is not None and s.dialog.received >= asked

        if not s.wait_until(opened, 0.8):
            s.send(packets.build_action(npc.object_id, x, y, z))  # ... and talks to it
        # A second click on an open dialog would send the page again, and it would pass for the next answer.
        if not s.wait_until(opened, 4.0 + s.distance(npc.x, npc.y) / 80.0):
            return None
        self._read()
        self._note(npc.npc_id)
        return s.dialog

    @recorded("link", lambda self, link, *a, **k: {"npc": self._dialog_npc_id(), "text": link.text, "command": link.command})
    def follow(self, link: Link, timeout: float = 4.0, expect: Callable[[], bool] | None = None) -> Dialog | None:
        """Click ``link``; return the next dialog (``expect`` instead decides what answer to wait for)."""
        s = self.session
        wait = self._bypass_at + BYPASS_INTERVAL_S - time.time()
        if wait > 0:
            s.idle(wait)
        asked = time.time()
        self._bypass_at = asked
        npc_id = self._dialog_npc_id()
        log.info("Link: %s (%s %s)", link.text, link.kind, link.command)
        s.send(packets.build_bypass_to_server(link.command) if link.kind == "bypass" else packets.build_link_html(link.command))
        done = expect or (lambda: s.dialog is not None and s.dialog.received >= asked)
        if not s.wait_until(done, timeout):
            return None
        if s.dialog is not None and s.dialog.received >= asked:
            self._read()
            self._note(npc_id)
        return s.dialog

    def submit(self, button: Link, values: dict[str, object], timeout: float = 4.0,
               expect: Callable[[], bool] | None = None) -> Dialog | None:
        """
        Fill in a form and press ``button``: each ``$var`` of its command becomes ``values[var]`` (the names as the
        page's ``<edit var>`` has them, case ignored); the typing takes as long as a player's.
        """
        typed = {k.lower(): str(v) for k, v in values.items()}

        def fill(m: re.Match) -> str:
            return typed.get(m.group(1).lower(), m.group(0))

        command = re.sub(r"\$(\w+)", fill, button.command)
        if "$" in command:
            log.warning("Form field left empty: %s (%s)", button.command, values)
            return None
        self.session.idle(sum(self.rng.uniform(0.15, 0.35) for _ in "".join(typed.values())) + self.rng.uniform(0.3, 0.8))
        return self.follow(Link("bypass", command, button.text), timeout=timeout, expect=expect)

    def button(self, dialog: Dialog | None, *patterns: str) -> Link | None:
        """The first button of a form whose text or command matches one of ``patterns``."""
        if dialog is None:
            return None
        for pattern in patterns:
            for b in dialog.buttons:
                if re.search(pattern, b.text, re.I) or re.search(pattern, b.command, re.I):
                    return b
        return None

    @recorded("quest_abort", lambda self, quest_id: {"quest": quest_id})
    def abort_quest(self, quest_id: int) -> bool:
        """Give up a started quest (the button of the quest journal)."""
        s = self.session
        s.send(packets.build_quest_abort(quest_id))
        return s.wait_until(lambda: quest_id not in s.quests, 4.0)

    def _read(self) -> None:
        """
        Wait until no newer page comes and as long as a player needs to skim it. An answer may be two or three pages
        sent at once; the server takes a link of the last one only and drops the others without a word.
        """
        s = self.session
        page = None
        while page is not s.dialog:
            page = s.dialog
            s.idle(PAGE_SETTLE_S)
        skim = min(0.3 + len(html_text(page.html)) / 350, 2.5) * self.rng.uniform(0.5, 1.5)
        s.idle(max(skim - PAGE_SETTLE_S, 0.0))

    def choose(self, dialog: Dialog | None, *patterns: str) -> Link | None:
        """The first link whose text or command matches one of ``patterns`` (regular expressions, case ignored)."""
        if dialog is None:
            return None
        for pattern in patterns:
            for link in dialog.links:
                if re.search(pattern, link.text, re.I) or re.search(pattern, link.command, re.I):
                    return link
        return None

    def _dialog_npc_id(self) -> int:
        s = self.session
        if s.dialog is None:
            return 0
        npc = s.npcs.get(s.dialog.npc_object_id)
        return npc.npc_id if npc else 0

    def _note(self, npc_id: int) -> None:
        dialog = self.session.dialog
        self.seen.append((npc_id, dialog.html))
        log.info("%s: %s", self.session.knowledge.npc_name(npc_id), html_text(dialog.html)[:160].replace("\n", " "))
