# Room 7 with and without tactics (7c438fbc), 2026-12-25 22:24 - 2026-12-26 00:16 UTC

Drelvath (tank, 52) and Vexara (blade dancer, 53), no healer, soulshots all the time, room 7 of the Catacomb of the Branded
kept by a word. Every stretch starts in the corridor with full HP and MP and the eight monsters back.

| Stretch | Tactics | Start (UTC) | Min | Kills | Kills/h | Damage taken/kill | Tank's lowest HP | At once, mean / most | Deaths | Rest | Wait for respawn |
|---|---|---|---|---|---|---|---|---|---|---|---|
| r0c.1 | 0 | 23:00:52 | 15 | 9 | 36 | 600 | 47 % | 1.09 / 2 | 0 | 58 % | 0 % |
| r1c.1 | 1 | 23:20:13 | 15 | 7 | 28 | 668 | 51 % | 1.17 / 2 | 0 | 69 % | 0 % |
| r1d.1 | 1 | 23:38:37 | 4 | 2 | 30 | 1452 | 0 % | 1.59 / 3 | 1 | 1 % | 0 % |
| r1d.2 | 1 | 23:46:01 | 11 | 5 | 27 | 795 | 40 % | 1.14 / 2 | 0 | 47 % | 0 % |
| r0d.1 | 0 | 00:01:20 | 15 | 7 | 28 | 926 | 31 % | 1.38 / 3 | 0 | 43 % | 0 % |
| **all** | **0** | | 30 | 16 | 32 | 743 | 31 % | 1.23 / 3 | 0 | 51 % | 0 % |
| **all** | **1** | | 30 | 14 | 28 | 826 | 0 % | 1.24 / 3 | 1 | 52 % | 0 % |

Not in the totals, the start was spoiled (Vexara took the lead and ran into the room alone):

| Stretch | Tactics | Start (UTC) | Min | Kills | Kills/h | Damage taken/kill | Tank's lowest HP | At once, mean / most | Deaths | Rest | Wait for respawn |
|---|---|---|---|---|---|---|---|---|---|---|---|
| r0a.1 | 0 | 22:24:08 | 15 | 16 | 64 | 1116 | 39 % | 1.96 / 4 | 0 | 40 % | 0 % |
| r1a.1 | 1 | 22:42:26 | 15 | 7 | 28 | 583 | 36 % | 1.36 / 2 | 0 | 45 % | 0 % |

"Damage taken" is that of both. "At once": different monsters that hit the two within 6 s, over the seconds with any.
"Rest": the share of seconds in which the tank's play is a rest. r1d.1 holds almost 2 minutes in which the tank lay dead.

30 minutes each and 16 against 14 kills: no difference in speed is shown.

* Death, 23:40:35 (r1d.1): two priests (816, 817) came to the two resting at the door at 23:39:48; the tank fled at 23:40:03
  with 56 % to (47938, 179561), a third priest (837) joined there (one drain of 493), Vexara stood at (48205, 177440), about
  2000 away.
* With tactics the plan is mostly "one at a time", or "not even one is safe" and then the most careful one.
* Vexara takes the lead when the tank has stood for 30 s (`IDLES_S` in `RoomKeeper.leads`): the wait for a full room caused it.

Files, the account names taken out: `<stretch>.tactics<0|1>.<Name>.jsonl`, the kinds `tactic`, `lure`, `room_order`,
`room_fight`; `trial.22-16_22-18.<Name>.jsonl`: the same for 22:16-22:18 of the trial before. `time` is unix time.
