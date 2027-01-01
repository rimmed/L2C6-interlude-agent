"""The pieces that belong to a character and not to its player (``PIECES`` of :mod:`.tablemap` without the database)."""

OF_CHARACTER = frozenset({"account", "clan", "commissions", "offline", "orders", "stockroom", "stowed", "state", "status",
                          "signs", "enchant", "mode", "tuning"})
