# Room 7 with tactics that learn from easy fights too (c911ebe5), 2026-12-26 04:44:17 - 05:14:18 UTC

Drelvath (tank, 52) and Vexara (blade dancer, 53), no healer, `tactics` 1, soulshots all the time, room 7 kept by a word, full
at the start; one stretch of 30 minutes, no death.

| From | Kills | Kills/h | Damage taken/kill | Tank's lowest HP | At once, mean / most | Rest |
|---|---|---|---|---|---|---|
| 04:44 | 4 | 48 | 520 | 62 % | 1.00 / 1 | 35 % |
| 04:49 | 3 | 36 | 340 | 68 % | 1.00 / 1 | 59 % |
| 04:54 | 3 | 36 | 579 | 36 % | 1.49 / 3 | 72 % |
| 04:59 | 3 | 36 | 411 | 76 % | 1.00 / 1 | 54 % |
| 05:04 | 3 | 36 | 489 | 69 % | 1.00 / 1 | 60 % |
| 05:09 | 3 | 36 | 518 | 68 % | 1.00 / 1 | 58 % |
| **all** | 19 | **38** | 478 | 36 % | 1.08 / 3 | 56 % |

The first plan for two at once: 05:04:02, then 05:08:14, 05:09:44, 05:11:38. Each time one monster came and one was fought.
`TacticRunner._which` takes the monster with the fewest that come along beyond the number of the tactic, then an aggressive
one, then the nearest: with a number of two a monster that comes alone is as good as a pair.

Said for one: 63 % at first, 70-80 % later; in the fight (as if begun whole): 73-91 %. Said for two: 48-61 %; the only fight
with two at once (04:54:21, planned for one, 80 %) went to 45 %.

Retreat at 04:54:57: from 46 % HP, about 490 to the corridor in 4.4 s, Vexara there at the same time, both monsters killed
there, the lowest HP 36 %.

Files, the account names taken out: `r1v.1.tactics1.<Name>.jsonl`, the kinds `tactic`, `lure`, `room_order`, `room_fight`,
`retreat`, `outlook`. `time` is unix time.
