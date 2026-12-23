# playeraction20016: party in the Catacomb of the Heretic, 2026-12-20

The first party session for training the combat model in a party: a live player as the healer, two agents.

Party logs are numbered `2xxxx` (solo logs `1xxxx`); this one was `playeraction10016` until 2026-12-23.

* **Date / time (server, UTC):** 2026-12-20, 13:26-15:09 (about 1 h 45 min; the server log has no lines of the three after 15:09:45)
* **Session of the live player** (`accounting0.log` of the game server, UTC): Seliora logged in 13:24:35, logged out
  15:10:06, no relogs between
* **Place:** Catacomb of the Heretic, the entrance wing (rooms of level 30-32 monsters: Barrow Sentinel/Monk,
  Lith Guard, Gigant Footman); a few minutes in Dion (a death, a scroll to town, shopping)
* **Characters:**
  * Seliora - Cleric (class 15), level 27 -> 28, **the live player** (healer, later the party leader)
  * Bramwell - Human Knight (class 4), 30 -> 31, agent with the mind (`lead`: tank, pulls to the healer)
  * Borvik - Dwarven Scavenger (class 54), 28 -> 30, agent with the mind (`party_play` role `spoiler`)
* **Counts (server log):** kills Bramwell 52, Borvik 91, Seliora 2; deaths Bramwell 4, Seliora 2
* **Loot:** random distribution, spoil to Borvik

## Files

* `../playeraction20016.log` - the server's PlayerActionLogger lines of the three characters, 13:26:31.831-15:09:45.532,
  unchanged; 23 879 lines. All of them are inside the session above, so the cut to login..logout on 2026-12-23 removed
  nothing: the file is byte for byte the former `playeraction10016.log`
* Missing at the start: the 101 lines of 13:24:35-13:26:31 (server `playeraction2.log`), with the STATS / EQUIP / SKILLS
  that Seliora and Borvik got at login. So `equipment` is empty in all 1 843 frames of Seliora and `known_skills` in
  1 545 of them
* `l2jc6_playeractions.parquet`, `l2jc6_characters.parquet`, `l2jc6_character_skills.parquet` - that log through
  `l2_agent/l2_NN/tools/playeraction_log2parquet.py` (23 181 frames x 91 columns, `party` filled in 22 797)
* `agents/` - the agents' side: `<Name>.events.jsonl` (what each agent saw and did: chat, acks, heartbeats),
  `<Name>.commands.jsonl` (commands of the mind / the society / Claude), `dialogs.jsonl` (the society's chat lines and
  its answers), `Bramwell.tuning.json` (the party-play numbers at the end)

## Code during the session

Agents: branch `claude/market`, from `a756dfcc` to `74a3b704` - fixed live, with hot reloads, during the session:
no pause after a kill, the guard of the healer without MP, pulls nearer the healer (pull_radius 900), the tank goes
after a healer that walked on, the room is 1800 wide, no trip to town for shots out of a catacomb, buff/song/dance
reminders, chat intents (drink a potion, "ходімо глибше", "бежіть у кати"). Game server: GameServer.jar built from
`claude/market` `a756dfcc` (store logging), deployed 13:09, restarted by the owner 13:22.

Deaths (server time): Bramwell 13:31 (walked ahead of the healer, aggressive Barrow Monks), 13:36, 14:27, 15:07;
Seliora 13:45 (a Lith Guard while the tank had no MP - fixed after), 15:07. The agents were moved twice by the
database (a relog each) back into the catacomb, which they cannot enter by the Ziggurat yet.
