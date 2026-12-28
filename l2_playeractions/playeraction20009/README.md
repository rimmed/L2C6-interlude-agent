# playeraction20009: a Shillien Elder and a Spellhowler at the Ivory Tower, 2026-12-28

A live player as the healer (recharges, roots, buffs) with one agent, a Spellhowler that does the killing. The field is the
one of `20006` and `20007`. No LLM: the agent plays and talks by rules, the combat model picks the actions of a fight. Party
logs are numbered from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Nerissha logged in 14:08:35, logged out 14:50:40
  (42.1 min), no relogs. The agent Xarneth stood in the field since 13:51:18 and was logged out by command at 14:51
* **The party: 14:08:48 to the end; the hunt 14:10:36-14:50:40 (40.1 min)**
* **Place:** the field south of the Ivory Tower, 4500 round 92000 25000; Formor (45), Formor Elder (46), Tarlk Bugbear (47):
  passive monsters that come one by one
* **Characters:**
  * Nerissha - Shillien Elder (class 43), level 48, 49 from 14:29:59, **the live player**
  * Xarneth - Spellhowler (class 40), level 48, agent (leads the party, there is no tank)
* **Counts of the party (server log):** 239 kills, all by Xarneth, 358 an hour (Formor 95, Formor Elder 83, Tarlk Bugbear 61).
  By ten minutes: 64, 63, 56, 56. No deaths

## Files

* `../playeraction20009.log` - the server's PlayerActionLogger lines of both characters from the login to the logout of
  Nerissha (2 s more at each end), unchanged. In front of them the login lines of Xarneth (gear, skills) of 13:51:18
* `agents/` - the agent's side: `Xarneth.events.jsonl`, `Xarneth.commands.jsonl`, `Xarneth.tuning.json`

## How the two played

* **The mage:** Death Spike 198, Hurricane 125, Vampiric Claw 31, Shadow Flare 16, Twister 6. 702 868 damage, all of the party's;
  272 of the 377 casts from 400 or farther. MP 96 % on average, never below 78 %. HP never below 77 %, damage taken 4 254.
  Median time between two kills 9.3 s. Potions: Magic Haste 2, Haste 1
* **The healer:** Recharge 79 (at 95 % MP of the mage on average, 72 of them at 90 % or more), Dryad Root 61, Heal 10, buffs.
  100 of the 239 kills were of monsters it had rooted. Its own MP by ten minutes: 62, 60, 86, 90 %. One Magic Haste
  Potion, no Mana Potion. Damage taken 1 663
* **The mage without a spell or a blow for 3 s or more:** 24.4 min of the 40.1, in 193 stretches, the longest 23 s. Nearly all of
  it are the walks from one monster to the next and the loot (21 min went after the next one was chosen, 3 min before)

## The field that goes along

First live game with the code of `130018d0` (the field of the order follows the party). It moved seven times from 14:36:10 on, to the
east, after monsters a little past the edge; at the end its middle was 1 942 from where it was named. Nothing went wrong with it.

The agent's journal has 29 notes "nothing pulled". In 62 cases it gave a far monster up as "no way to it" and left it alone for two
minutes. Of the 18 whose place is in this log all had a way: 12 of these were just over 4000 long, the most the agent goes for one
monster. Seventeen of 219 pulls went to a farther monster than one so left alone (for this or another reason): about 9 800 units
of walking in all.

## Interventions

| Time | What |
| --- | --- |
| 14:08:44 | command `invite` by a helper outside the agent |
| 14:09:08 | the helper gives `lead`, 92000 25000, radius 4500; at 14:09:25 the player says "стій", at 14:10:36 "веди" |
| 14:51:11 | command `log_out` |

## For training: do not learn these

* **To 14:10:36:** the meeting and the buffs
