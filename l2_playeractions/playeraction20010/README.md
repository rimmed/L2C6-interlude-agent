# playeraction20010: an Overlord, a Tyrant and a Bounty Hunter in the Catacomb of the Branded, 2026-12-28

A live player as the Overlord (the buffs of Pa'agrio) with two agents: a Tyrant that leads and pulls, a Bounty Hunter that hits along,
spoils and sweeps. No LLM: the agents play and talk by rules, the combat model picks the actions of a fight. Party logs are
numbered from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Garnakh logged in 15:53:47, logged out 16:35:06
  (41.3 min), no relogs. The agents stood at the gate since 15:51:53 and 15:52:02 and were logged out by command at 16:35:55 and 16:36:25
* **The party: 15:54:23 to the end; the hunt 15:54:48-16:35:06 (40.3 min)**
* **Place:** Catacomb of the Branded, room 6 (102 kills) and once the room next to it, 10 (4 kills). Barrow Overlord (40), Barrow
  Priest, Gigant Confessor and Lith Shaman (42), with 6100-6600 HP: the kind that stands one by one with more HP
* **Characters:**
  * Garnakh - Overlord (class 51), level 48, **the live player**
  * Uzgara - Tyrant (class 48), level 48, agent (leads the party)
  * Dorgrim - Bounty Hunter (class 55), level 48, agent (role `spoiler`)
* **Counts of the party (server log):** 106 kills, 158 an hour (Uzgara 47, Dorgrim 41, Garnakh 18 by the last blow). By ten minutes:
  28, 22, 29, 26. Barrow Priest 28, Barrow Overlord 26, Gigant Confessor 26, Lith Shaman 26. No deaths

## Files

* `../playeraction20010.log` - the server's PlayerActionLogger lines of the three from the login to the logout of Garnakh (2 s more at each
  end), unchanged. In front of them the login lines of the agents (gear, skills) of 15:51:53 and 15:52:02
* `agents/` - the agents' side: `Uzgara.*` and `Dorgrim.*` with `events.jsonl`, `commands.jsonl`, `tuning.json`

## How the three played

* **The leader:** 343 611 damage. Burning Fist 34, Stunning Fist 11, Soul Breaker 8, Cripple 8, Force Blaster 6. Damage taken 12 476, HP
  never below 67 %, MP about 80 %. Three Greater Healing Potions
* **The spoiler:** 260 816 damage. Spoil was cast on 95 of the 106 monsters killed, Sweeper used on 89. Its MP by ten minutes:
  64, 36, 48, 22 %, 2 % at the lowest
* **The Overlord:** 102 312 damage with the weapon and Soulshots, eight party buffs kept up for all three (put on at 15:56, 16:05 and 16:20),
  Chant of Life 6, Steal Essence 3, Life Drain 4. Damage taken 6 046; HP under 45 % twice (16:02:54 and 16:08:06), 21 % at the
  lowest; MP 6 % at the lowest
* **The fights:** 60, one monster at a time in 42 of them, two in 16, three and four once each; half of them shorter than 13.4 s. The tactic was
  "one by one, walk up and hit" nearly all the time, three times the monsters were lured out into the corridor
* **The targets:** neither agent left a living monster for another one, but for once (Dorgrim 16:16:10)

## Where the time went

No blow and no attack spell of anybody for 5 s or more: 16.5 min of the 40.3, by what the leader was doing:

| What | Seconds |
| --- | --- |
| on the way to the next monster, loot | 366 |
| waits in the cleared room until the monsters are back | 309 |
| waits for the HP of a member | 159 |
| waits for a member that is not near, goes back to it | 78 |
| looks round before it takes the room for empty | 32 |
| a member sits | 32 |
| the rest | 15 |

The longest one, 16:08:47-16:11:42, is the wait for the HP of Garnakh: it starts below 50 % and ends at 80 %. "веди" of the player at 16:09:35
did not end it, and the leader said only "ще не час, чекаємо", not what for.

## Interventions

| Time | What |
| --- | --- |
| 15:54:01, 15:54:17 | commands `invite` by a helper outside the agents |
| 15:54:08 | the player says "стій" |
| 15:54:48 | the helper gives `party_play` (Dorgrim, spoiler) and `lead` (Uzgara) |
| 16:35:32 | commands `log_out` |

## For training: do not learn these

* **To 15:54:48:** the meeting at the gate
* **16:08:47-16:11:42:** the pause above
