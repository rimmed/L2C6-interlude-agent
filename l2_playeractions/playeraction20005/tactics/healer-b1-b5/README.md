# Tactics with a healer agent in the catacomb, 2026-12-27 08:58 - 10:29 UTC

Agents only, all level 48, `tactics` 1, from the corridor of room 7, soulshots all the time. Nobody died.

* `B1a` 08:58:08-09:28:08 (`eae101a4`): Gardric (paladin, tank) and Aldwena (bishop). **Not a trial of a healer**: told to hold
  right after the login, Aldwena got the role of a tank, fought and healed nobody.
* `B1b` 09:29:44-09:59:45 (`eae101a4`): the same two, Aldwena told the role `healer`.
* `B5a` 10:04:25-10:29:25 (`dbb055c4`): Theliand (temple knight, tank; led the party) and Rowenna (hawkeye) besides.

| | B1a | B1b | B5a |
|---|---|---|---|
| Kills, an hour | 24, 48 | 18, 36 | 40, 96 |
| Damage taken a kill | 1066 | 1668 | 1452 |
| Lowest HP: Gardric / Theliand (in fights or by the second) | 33 % / - | 43 % / - | 46 % / 55 % |
| Aldwena's MP, lowest / mean | 78 / 86 % | 83 / 96 % | 31 / 86 % |
| Heals (Heal, Battle Heal, Group Heal) | 0 | 45, 0, 1 | 74, 2, 2 |
| Rest: Gardric / Theliand | 14 % / - | 35 % / - | 3 % / 4 % |
| Greater Healing Potions Gardric had at the start | 23 | 2 | 0 |
| Plans said for one / two / three | 2 / 15 / 0 | 0 / 10 / 0 | 3 / 15 / 2 |
| ... no safe plan, the most careful one | 3 | 0 | 0 |
| Fights planned for two: one / two / three came | 7 / 5 / 0 | 3 / 5 / 1 | 2 / 4 / 2 |
| Fights planned for one | one, three came | - | three came |
| Fights planned for three | - | - | three came |

One stretch each, and the potions differ: the differences may be chance.

What the lines show:

* B1b: the healer heals below 60 % and only in fights (46 of 46). After a fight the tank sat eight times, 604 s in all, from
  61-76 % up to about 90 %, while the healer had 85-100 % of its MP.
* B5a: the two tanks take the monsters from each other. 163 casts of Aggression (82 and 81), 89 of them within 15 s after the
  other tank's on the same monster; the MP of both was below 30 % for 93-94 % of the time. `Fight.threats` lets a tank leave out only
  monsters on itself, not those on the other tank.
* B1b 09:44:43: Gardric said "займаємо цю кімнату" in room 7 at 47389,177035 while it led a monster to the corridor. Its rooms read
  the line at 09:44:58, when it stood at 48384,176095, and took room 13; Aldwena stayed with room 7. The place of the speaker is
  the one at the reading, not at the word.

Files, the account names taken out: `<trial>.<Name>.jsonl`, the kinds `tactic` (here with `count`, how many the plan is for, and
`careful`, no plan was safe), `lure`, `room_order`, `room_fight`, `retreat`, `outlook`, `healer_cast`. `time` is unix time.

## B5b: the same four again with the faults fixed, 13:02:10 - 13:27:10 UTC

A local merge of `09e3d415` (tactics), `ed17e191` (the role of a hold) and `28e00acb` (two tanks, heals between the fights); not a
word on the roles. Everybody rested before it: 100 % HP, MP 85 % (Aldwena) to 100 %.

| | B5a | B5b |
|---|---|---|
| Kills, an hour | 40, 96 | 45, 108 |
| Deaths | 0 | 1 (Gardric, 13:02:54, raised at 13:03:09) |
| Lowest HP: Gardric / Theliand | 46 % / 55 % | died / 46 % |
| MP below 30 %, share of the time: Gardric / Theliand | 94 % / 93 % | 0 % / 0 % |
| Aldwena's MP, lowest / mean | 31 / 86 % | 70 / 91 % |
| Aggression, all / on a monster that hit the other tank | 163 / 80 | 30 / 3 |
| Heal, Battle Heal, Group Heal | 74, 2, 2 | 32, 0, 4 |
| ... Heal on somebody above 60 % (between the fights) | 0 | 8 |
| Rest: Gardric / Theliand | 3 % / 4 % | 1 % / 1 % |
| Plans said for one / two / three | 3 / 15 / 2 | 2 / 15 / 0 |
| Fights planned for two: one / two / three / seven came | 2 / 4 / 2 / 0 | 2 / 1 / 5 / 1 |

* The death: Theliand went to 49161,176503 for a Grave Priest (13:02:22) and brought it back to 48360,176664. Gardric and Rowenna
  followed it to 49304,176488 and stood at 49096-49160 when it was already back; the rest of room 13 went for them, seven monsters at
  once. Aldwena sat for its MP 1300 away and began to walk at 13:02:50.
* «займаємо цю кімнату» during a lure was not said: the trial waited for a state that the status does not show.
