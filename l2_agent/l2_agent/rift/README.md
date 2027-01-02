# Dimensional Rift

A party of one range of levels pays fragments, goes through four rooms of monsters (one of the nine may hold a raid boss)
and is put back into the waiting room. The plan has four stages; the first two are here.

| File | What it does |
|---|---|
| `book.py` | the six tiers, their rooms, monsters, loot and price. The knowledge service holds them (`kbservice/rift.json`, written by `python -m geo.rift` from the server's SQL, datapack and config); an agent keeps only the tier it asked for |
| `gate.py` | the way there and back for one character: a priest of the side that may send (`side`), the Oracle, its Festival Guide, the waiting room; the leader's talks there and in a room; the way home |

The mind's directive `rift` takes one step: `go`, `enter` (`tier`), `change`, `give_up`, `home`.

The Rift is an island: a Scroll of Escape, /unstuck and a death in a room all end in its waiting room, and only a Rift Post
leads on to the town whose priest sent the character. `Traveller.island` is the gate, so `reach` and `go_home` begin with that
way by themselves, whoever asks for the journey.

Facts of the server that the later stages stand on:

- The chests in rooms 5 and 7 blow up when they are hit; only a key opens them. They are no targets (`Room.monsters` leaves
  them out).
- The raid boss curses whoever is more than 8 levels above it, which sets the top of `Tier.levels`.
- The loot is drop and spoil at the rates of `Rates.ini`; spoil is worth more than the items dropped in every tier by the
  datapack's prices, so a spoiler in the party pays off.
