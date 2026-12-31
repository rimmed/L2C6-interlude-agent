"""An agent's first steps on a server: it makes its account and its character by itself."""

from .account import Account, AccountBook
from .choice import CharacterChoice
from .newcomer import Newcomer

__all__ = ["Account", "AccountBook", "CharacterChoice", "Newcomer"]
