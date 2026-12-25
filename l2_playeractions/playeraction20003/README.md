# playeraction20003: party in the Catacomb of the Branded, 2026-12-24

A live player as the prophet (healer and buffer) with two agents: a dark elf tank and a blade dancer.
Party logs are numbered from `20001` (solo logs `1xxxx`).

* **Session of the live player** (`accounting0.log` of the game server, UTC): Solmira logged in 13:08:02, logged out
  14:34:22 (86.3 min), no relogs
* **Agents:** Drelvath logged in 12:42:56, relogged 13:17:22-13:17:30 and 13:18:41-13:18:51 (crystals for the cubics;
  between them two short logins for the hand-over); Vexara logged in 12:36:06, no relogs. Both played on alone for some
  minutes after the player had left; that is not in the log. The test run without the player before 12:36 is not in it either
* **Place:** Catacomb of the Branded, two neighbouring rooms of level 45-47 monsters (Lith / Gigant Commander, Grave
  Overlord / Priest), after a wing with Barrow Overlord / Priest, Lith Shaman and Gigant Confessor
* **Characters:**
  * Solmira - Prophet (class 17), level 47 -> 48, **the live player** (heals, buffs)
  * Drelvath - Shillien Knight (class 33), 48 -> 49, agent (`lead`: tank, pulls)
  * Vexara - Blade Dancer (class 34), 48 -> 49, agent (`party_play` role `dps`: assists the tank, keeps the dances)
* **Counts (server log):** kills Drelvath 81, Vexara 93; one death: Drelvath 13:12:03, raised 13:12:12

## Files

* `../playeraction20003.log` - the server's PlayerActionLogger lines of the three characters, 26 129 lines (Drelvath
  12 889, Vexara 11 518, Solmira 1 722), unchanged:
  * 13:08:02.500-14:34:22.676, the session of Solmira: all lines, 26 031
  * before it 98 lines of the agents, from the login of each (12:36:06 Vexara, 12:42:56 Drelvath): STATS / EQUIP / SKILLS
    and four EFFECT / AUTOSHOT lines. They stood and waited, no fight; without these lines the gear of Vexara is unknown
  * the session lies in two files of the server log (`playeraction1.log`, rotated at 13:43:07, and `playeraction0.log`)
* `l2jc6_playeractions.parquet`, `l2jc6_characters.parquet`, `l2jc6_character_skills.parquet` - that log through
  `l2_agent/l2_NN/tools/playeraction_log2parquet.py` (25 211 frames x 91 columns: Drelvath 12 475, Vexara 11 221,
  Solmira 1 515; class, equipment and known skills are filled in all); not in git
* `agents/` - the agents' side from their login to the logout of Solmira: `<Name>.events.jsonl`, `<Name>.commands.jsonl`,
  `<Name>.tuning.json` (the party-play numbers at the end), `dialogs.jsonl` (the chat of the society)

## For training: when the agents did not play as usual

The behaviour of the agents changed during the game, by hot reloads (branch `claude/party-map`; `aa7ac653` holds the
state at the end). Times are UTC:

| Time | Change |
| --- | --- |
| start | new tracking of the others and of the way to a target; the tank casts only stuns, its defence and hate |
| 13:17:20-13:19:00 | Drelvath away twice for the crystals; from here on it can summon its cubics |
| 13:22:59, 13:27:00 | it waits for the MP of a cubic; a broken cast is repeated (cubics on 13:23, 13:27) |
| 13:29:00 | «сідаємо», «на реген» in the chat stop the party (ignored before) |
| 13:51:08 | no pull while the healer sits, none further than 1000 on foot from the healer |
| 13:52:21 | «веди» in the chat leads on after a stop |
| 13:59:35 | «веди далі» no longer opens the next room |
| 14:08:55 | «бийте мобів», «будемо в цій кімнаті» and the like lead on after «за мною» |

Known defects, do not learn them:

* **The tank and the blade dancer hit different monsters** for 17 % of the time when both had a live target (494 of
  2 878 s). In 73 % of that time Vexara hit a monster which attacked her, in 18 % one which attacked the healer, in 9 %
  she stayed on the former target of the tank. A party should hit the target of its leader
* **Drelvath hardly had MP from about 13:18 to 13:48** (4-6 % on average) and carried a load of about 70 % with too many
  shots, which slows regeneration
* **13:39 and 13:41-13:43:** the agents went to monsters of the neighbouring room while the healer sat for MP (13:42:23: a
  pull 1 698 on foot away). In the whole session 28 of 174 kills were made in another room than the healer's, 21 in passages
* **14:03:43-14:07:05:** after «за мною» both only followed and defended themselves in a room with monsters
* Stops on the player's word: 13:44:13-13:51:35 («стоп», regeneration) and 14:16:17-14:24:36 («сідайте»)
* 13:52:27-13:56:01: the tank waited for the sitting healer (the rule of 13:51:08); 14:12:10-14:13:01: a trade that failed
