# Dimensional Rift

A party of one range of levels pays fragments, goes through four rooms of monsters (one of the nine may hold a raid boss)
and is put back into the waiting room.

| File | What it does |
|---|---|
| `book.py` | the six tiers, their rooms, monsters, loot and price. The knowledge service holds them (`kbservice/rift.json`, written by `python -m geo.rift` from the server's SQL, datapack and config); an agent keeps only the tier it asked for |
| `gate.py` | the way there and back for one character: a priest of the side that may send (`side`), the Oracle, its Festival Guide, the waiting room; the leader's talks there and in a room; the way home |
| `forecast.py` | `RiftForecast`: the first wave of each room against a party, and the raid boss in the time the server gives. An estimate until the trials have measured it |
| `play.py` | `RiftPlay`, the trip for one member, in the place of a raid trip in `PartyPlay.raid`: together in the waiting room, room after room, the end |
| `room.py` | `RoomFight`, one room: its ground, the chests let alone, the raid boss, and when the leader changes the room or ends the trip |
| `fragments.py` | `FragmentStock`: what a trip costs. Who wants to go keeps them, buys them of players and takes quest 634 in the dungeons of the Seven Signs; who does not sells its own |
| `wish.py` | `RiftWish`: how much the player feels like it (persona, mood, what it could wear of the drop; never race or class), whether the party it is in is strong enough; the block `rift` of the status |
| `../society/rift_outing.py` | `RiftOuting`: the party agreed on in the chat, the way, once more or home |

With `--rifts` / `L2_RIFTS=1` (off by default) the agents gather by themselves, in the chat alone and without the language
model: from five people with a tank and a healer, when the forecast says that they get through. A spoiler is looked for first,
for 15 minutes, and then anybody who hits; a spoiler counts as one who hits as well. The invitation says "random with spoil"
(2), so the spoil goes to everybody by chance. The leader asks each for the fragments in a whisper. After a trip it asks who
can pay again, and they go in once more only when all can.

A trip begins with the argument `rift` (a tier) of the directives `lead` and `party_play`, once all stand in the waiting room.

The mind's directive `rift` takes one step: `go`, `enter` (`tier`), `change`, `give_up`, `home`.

The Rift is an island: a Scroll of Escape, /unstuck and a death in a room all end in its waiting room, and only a Rift Post
leads on to the town whose priest sent the character. `Traveller.island` is the gate, so `reach` and `go_home` begin with that
way by themselves, whoever asks for the journey.

The leader changes a room that the forecast calls too hard (`LOW`) or whose boss the party cannot kill in time. Each change
costs one of the trip's four rooms; in the last one the leader ends the trip instead. Nobody walks to a member in another room
or back in the waiting room: for `PartyPlay.where` it is nowhere until the server's next jump brings the party together.

Facts of the server that the later stages stand on:

- The chests in rooms 5 and 7 blow up when they are hit; only a key opens them. They are no targets (`Room.monsters` leaves
  them out).
- The raid boss curses whoever is more than 8 levels above it, which sets the top of `Tier.levels`.
- The loot is drop and spoil at the rates of `Rates.ini`; spoil is worth more than the items dropped in every tier by the
  datapack's prices, so a spoiler in the party pays off.
