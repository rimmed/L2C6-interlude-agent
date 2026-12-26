"""
Clans: what a character knows of its clan and, in later stages, what it decides and does about one.

Stage 1 holds the protocol and the state only: :class:`~.state.ClanState` is the clan window of a player, kept by the
session from the pledge packets. Nothing here acts yet.
"""

from .state import ClanMember, ClanState, Privilege

__all__ = ["ClanMember", "ClanState", "Privilege"]
