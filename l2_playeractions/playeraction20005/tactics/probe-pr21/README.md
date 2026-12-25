# Trial of PR 21 (c6635de0), 2026-12-25 20:31:11-20:45:16 UTC

Drelvath (tank) and Vexara (blade dancer), no healer, `tactics` 1. Three tries, each from the corridor of room 7:
20:31:11-20:35:03 and 20:35:58-20:38:25 (both went to room 4), 20:39:15-20:45:16 (room 7, full, 8 monsters).
The soulshots ran out in the last one, Drelvath's by 20:43:18.

* `Drelvath.journal.jsonl`: the kinds `tactic`, `lure`, `room_order`, `target`, `room_fight`, `retreat`, `outlook`
  (`time` is unix time; the account names are taken out)
* `Drelvath.log`: the lines "Tactic for room", "Lures", "Pulls", "No tactic for" (there is none), "Keeps room", "Leads the party"
* `windows.server.log`: the server's lines of the two, 20 s before to 20 s after each lure and the start of the fight in
  room 4 at 20:31:25; the last window ends with the trial

## Who came with the lured monster

Monsters by the last three digits of their object id. "Aggressive" is `isAggressive` of the server's NPC templates
(true when not given). Distances are from the last server line before the monster went for one of the two. The lines
come a few tenths of a second to some seconds apart and list ten monsters at most, so the distances are approximate.
"To the party's target": to the monster the two were hitting when it joined.

| Moment | Monster | Aggressive | To the tank | To the lured one | To the party's target |
|---|---|---|---|---|---|
| 20:31:25 room 4, no lure | 811 Grave Priest | yes | 517, 2 s before | - | - |
| | 816 Grave Priest | yes | 423 | - | 408 |
| | 810 Grave Overlord | yes | 424 | - | 391 |
| | 813 Gigant Commander | no | 238 | - | 228 (810, just hit) |
| 20:36:11 room 4, lures 810 | 810 Grave Overlord | yes | 57 | itself | - |
| | 811 Grave Priest | yes | 235 | 292 | - |
| 20:37:31 room 4, lures 812 | 812 Lith Commander | no | hit by the tank | itself | - |
| 20:39:18 room 7, lures 815 | 814 Grave Overlord | yes | 540, 3 s before | another one than the lured | - |
| | 819 Lith Commander | no | ~540 | - | 294 (814, just hit by Vexara) |
| 20:41:32 room 7, lures 815 | 815 Grave Overlord | yes | 199 | itself | - |
| | 816 Grave Priest | yes | 281 | 110 | - |
| | 817 Grave Priest | yes | 425 | 235 | - |
| | 820 Gigant Commander | no | ~380-540 | 238 | 291 (816, just hit by Vexara) |
| 20:45:08 room 7, lures 814 | broken off by the end of the trial | | | | |

What it looks like (read from the lines and the server's code, not tested by itself):

* The aggressive ones come by themselves once the tank is within about 450 (`MaxAggroRange`): at 20:41:44 all three
  within 199-425 of it came together.
* The passive Commanders came within a second of the first hit that landed on a Grave monster near them. The templates say
  `clanHelpRange` 300 for Grave Overlord and Priest (plus the collision radius), 400 for the Commanders, all of the clan
  `C_DUNGEON`; `AttackableAI` calls those within the range of the monster that was hit. The first hits of 20:39:34 and
  20:41:51 fell at x 47574 and 47344, still within that range of the Commanders.
* The one that was alone is the passive Lith Commander, 20:37:31. Lith and Gigant ignore each other's calls
  (`ignoreNpcId`).
* The first lure in room 7 is written down as `came`, but the monster that came was 814, not the target 815.
