"""
Run GM commands on the live server through a test character that is made master GM for the moment, e.g. after a
change of the configuration::

    python -m l2_agent.testing.gm "reload config"

A command the server wants confirmed (``confirmDlg`` in ``AdminCommands.xml``) is confirmed.
"""

from __future__ import annotations

import argparse
import struct
import time

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..session import Session, SessionConfig
from . import server

MASTER, GENERAL = 100, 30


def texts(body: bytes) -> list[str]:
    """The readable UTF-16 strings of a packet (the answers come as system messages with a text parameter)."""
    out = []
    for start in (1, 2):
        out += [t for t in body[start:].decode("utf-16le", "ignore").split("\0") if len(t) > 5 and t.isascii() and t.isprintable()]
    return out


def command(session: Session, text: str, wait: float = 3.0) -> list[str]:
    """Send ``//text`` from a character with the access, confirm it when asked; what the server said."""
    said: list[str] = []

    def listen(body: bytes, _now: float) -> None:
        if body[0] == G.CONFIRM_DLG:
            session.send(packets.build_dlg_answer(struct.unpack_from("<i", body, 1)[0], 1))
        elif body[0] in (G.SYSTEM_MESSAGE, G.CREATURE_SAY):
            said.extend(texts(body))

    session.listeners.append(listen)
    try:
        session.send(packets.build_bypass_build_cmd(text))
        session.idle(wait)
    finally:
        session.listeners.remove(listen)
    return said


def run(commands: list[str], account: str = "aiagent02", name: str = "GeoTestA",
        model: str = "checkpoints/agent/combat_policy.onnx") -> list[str]:
    server.set_access(name, MASTER)
    try:
        session = Session(SessionConfig(account=account, password=account + "pw", model=model))
        session.connect()
        session.idle(1.0)
        said = [t for c in commands for t in command(session, c)]
        session.close()
    finally:
        time.sleep(3.0)  # the server saves the character on its way out
        server.set_access(name, GENERAL)
    return said


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("commands", nargs="+")
    for line in run(parser.parse_args().commands):
        print(line)
