# Second trial of PR 21 (10d5235e), 2026-12-25 21:25:25-21:41:10 UTC

Drelvath (tank) and Vexara (blade dancer), no healer, `tactics` 1, soulshots all the time.

* 21:25:25-21:34:20: room 13, 8 monsters, taken by the two themselves on the way, new to them
* 21:35:10-21:41:10: room 7, full, 8 monsters, kept by a word of Vexara ("займаємо цю кімнату")

Files, the account names taken out:

* `<Name>.journal.jsonl`: the kinds `tactic`, `lure`, `room_order`, `target`, `room_fight`, `retreat`, `outlook` (`time` is unix time)
* `<Name>.log`: the lines of the tactics, the rooms and the approach, "Pulls", "Leads the party"
* `server.log`: the server's lines of the two for both parts

## Lures

"On us at once": monsters that hit the two within 5 s, at most, until the next lure. "Vexara's first blow": seconds after
the monster went for one of the two.

| Lure | Room | Target | `came` | `who` | Same | On us at once | Tank's lowest HP | Vexara's first blow |
|---|---|---|---|---|---|---|---|---|
| 21:25:48 | 13 | 802 Overlord | came | 804 Priest | no | 1 | 84 % | 10 s |
| 21:27:02 | 13 | 805 Priest | no | - | - | 0 | 90 % | - |
| 21:27:42 | 13 | 802 Overlord | came | 803 Overlord | no | 1 | 82 % | 11 s |
| 21:28:26 | 13 | 802 Overlord | no | - | - | - | 78 % | - |
| 21:29:02 | 13 | 805 Priest | came | 804 Priest, then 805 | no | 2 | 65 % | 5 s |
| 21:30:26 | 13 | 802 Overlord | came | 802 | yes | 1 | 74 % | 12 s |
| 21:31:12 | 13 | 803 Overlord | came | 803 | yes | 1 | 77 % | 7 s |
| 21:31:50 | 13 | 808 Gigant Commander | no | - | - | 0 | 90 % | - |
| 21:32:23 | 13 | 805 Priest | came | 805 | yes | 1 | 79 % | 4 s |
| 21:33:14 | 13 | 804 Priest | came | 804 | yes | 1 | 74 % | 1 s |
| 21:34:03 | 13 | 803 Overlord | came | 803 | yes | broken off | - | - |
| 21:35:23 | 7 | 814 Overlord | came | 814 | yes | 1 | 75 % | **none in 44 s** |
| 21:36:28 | 7 | 817 Priest | came | 817 | yes | 1 | 74 % | **45 s** |
| 21:37:52 | 7 | 816 Priest | came | 816 | yes | 1 | 84 % | 8 s |
| 21:38:48 | 7 | 815 Overlord | came | 815 | yes | 1 | 75 % | 5 s |
| 21:39:43 | 7 | 814 Overlord | came | 814, and 817 Priest | yes | 2 | 76 % | 1 s |

After the last lure, 21:40:43, only calm ones were left. The tactic said "не беремось", the tank went in as without tactics
("Pulls Lith Commander in room 7"), and three calm ones came together: 819 and 818 Lith Commander, 33 apart, and 821
Gigant Commander, 400-450 from them. The tank had 71 % of its HP when the trial ended in that fight.

## Where Vexara was in the first two fights of room 7

She held a place about 590 from the tank's. The tank's corridor was at (48216, 177096); hers at (47640, 176920). In
`PartyAccord.listen` the place of the plan is where the leader stands when the line is heard, and the line ("агресивних
приводжу по одному, б'ємо в коридорі", 21:35:28) came five seconds after the tank had started to run for the monster
(21:35:23): the tank passed (47640, 176920) at 21:35:27.6. At 21:35:36-21:35:39 she went to and fro between the monster and her place, about 20 MOVE a second.

| | Room 13 | Room 7 |
|---|---|---|
| The tank tells of the corridor | 21:25:46 | 21:35:28 |
| It starts for the monster | 21:25:48 | 21:35:23, five seconds before |
| Where it is at the word | (47640, 176024), in the corridor | (47640, 176920) at 21:35:27.6, on its way into the room |
| The tank's place in the corridor | (47640, 176024) | (48216, 177096) |
| Vexara's place | (47640, 176024) | (47640, 176920), about 600 from it |

## The refusal before the last fight

At 21:40:43 the last aggressive one, 817 Priest, had just died. Left near the room were four calm ones: 818 and 819 Lith
Commander, 820 and 821 Gigant Commander. The journal says why no tactic was taken: "небезпечний навіть один моб", the most
careful one was "HP 48% (0%), 1.4 at once, 42 s, 0.9 a minute, not safe": by its cautious estimate nothing of the tank's HP
is left. The tank had 2287 of 2352 HP at that moment, so its HP was not the reason.

It went in all the same. The room was kept by a word, and for such a room `TacticRunner._careful` gives the most careful
tactic though it is not safe. What that tactic was is not in the journal. The tank said "агресивних уже нема, заходимо"
(21:40:49) and `party_play` pulled the monster ("Pulls"), so it was fought in the room, not led out to the corridor.

When the tank struck 819 at 21:40:48, 818 was about 200 from it, within the `clanHelpRange` of 400, and came at once.
821 was about 270 from it and came four seconds later. By the templates a Gigant does not answer the call of a Lith, so why
821 came is not known.
