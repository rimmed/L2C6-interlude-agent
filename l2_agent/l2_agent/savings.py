"""The adena a character puts aside, whatever for: its gear is bought of the rest."""

from __future__ import annotations

from collections.abc import Callable


class Savings:
    """One purse with several purposes ("clan", "work"), each with its own reckoning."""

    def __init__(self) -> None:
        self.purposes: dict[str, Callable[[], int]] = {}

    def put(self, purpose: str, amount: Callable[[], int]) -> None:
        self.purposes[purpose] = amount

    def total(self) -> int:
        return sum(max(int(amount()), 0) for amount in self.purposes.values())

    def besides(self, purpose: str) -> int:
        """What is put aside for anything but ``purpose``."""
        return sum(max(int(amount()), 0) for name, amount in self.purposes.items() if name != purpose)
