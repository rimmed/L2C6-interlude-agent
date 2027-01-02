# Dimensional Rift

A party of one range of levels pays fragments, goes through four rooms of monsters (one of the nine may hold a raid boss)
and is put back into the waiting room. The plan has four stages; the first is here.

| File | What it does |
|---|---|
| `book.py` | the six tiers, their rooms, monsters, loot and price. The knowledge service holds them (`kbservice/rift.json`, written by `python -m geo.rift` from the server's SQL, datapack and config); an agent keeps only the tier it asked for |

Facts of the server that the later stages stand on:

- The chests in rooms 5 and 7 blow up when they are hit; only a key opens them. They are no targets (`Room.monsters` leaves
  them out).
- The raid boss curses whoever is more than 8 levels above it, which sets the top of `Tier.levels`.
- The loot is drop and spoil at the rates of `Rates.ini`; spoil is worth more than the items dropped in every tier by the
  datapack's prices, so a spoiler in the party pays off.
