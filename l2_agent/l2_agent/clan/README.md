# Clans

How an agent lives with clans, as a player does: it stays alone, joins a clan or founds one by its nature, gives to
the clan's warehouse, and as a leader sets the ranks, raises the clan's level, learns its skills, founds the academy
and the guards and bids on a clan hall. Wars, sieges and castles are not here: they wait for the PvP layer.

Nothing of this has run against the live server yet (2026-12-26): the unit tests use the datapack's own pages and the
packets as the server's sources write and read them.

## Who does what

| Part | Where it runs | What it is |
|---|---|---|
| `state.ClanState` | session | the clan window: members, units, ranks, skills, an open invitation |
| `leaning.ClanLeaning` | both | affinity, leadership, loyalty from the persona; `solo` / `open` / `seeker`, `founder`, `officer` |
| `memory.ClanMemory` | both | what the player knows of clans: opinions, ads heard, its history, the waiting times |
| `choice.ClanChoice` | both | take an invitation, ask a clan, leave, give adena |
| `charter.ClanCharter` | both | a clan's purpose and rules (the founder writes it): kind, lowest level, academy, hall |
| `leader.ClanLeader` | both | whom to take and into which unit, ranks, who is let go; a planner steers it |
| `recruit.Recruiter`, `recruit.read` | society | the words of recruiting (Ukrainian templates) and what a line means |
| `office.ClanOffice` | character | the village master: found, level up, clan skills, academy, guards, alliance |
| `bank.ClanBank` | character | the clan's warehouse: members give, the leader looks and takes |
| `hall.HallDesk` | character | the auctioneer: halls for sale, a bid from the clan's warehouse |
| `calendar.ClanCalendar` | character | gatherings and who comes (kept for raids and sieges) |
| `desk.ClanDesk` | character | the facade: `options()` for the utility AI, `run(step)`, `brief()` for the status |
| `society/clan_talk.ClanTalk` | society | ads, requests, invitations, hello and goodbye, ranks, expulsions |

The character's side writes `clan` and `clan_self` into the mind's status; the society's side reads them and sends
the mind's clan commands: `clan_invite`, `clan_answer`, `clan_leave`, `clan_expel`, `clan_rank`, `ally_invite`,
`ally_answer`, `clan {step}`, `clan_steer`. A planner (the language model) gets `clan_steer` and `clan` only for the
leader of a clan. Each side keeps its own file: `<STATE_DIR>/clan/<agent>.json` (the character) and
`<agent>.heard.json` (the society).

## How a player gets into a clan

1. A recruiter (the leader, or a member with the right to invite and an officer's nature) writes the clan's ad in the
   shout chat when it is in a town and the clan has room.
2. A player without a clan that heard the ad and likes it whispers the recruiter; a seeker without an ad writes
   "шукаю клан". A recruiter also calls its friends that stand near without a clan.
3. The recruiter answers by the charter (level, academy) and the room; "беремо" is a promise kept for two days.
4. The server takes an invitation only of a player the inviter can target, so the invitation is sent when the two
   see each other: the recruiter waits on the market square of its town and the other goes there.
5. The invited one answers within the server's time by its nature, its opinion of the clan and its attitude to the
   inviter; it always says yes to an invitation it asked for.

Real players are read, answered, invited and asked exactly as agents are. The player's own other characters (the
windows of `pilot.Pilot`) are invited by their main character and say yes.

## Running

```
python -m l2_agent.society run <accounts> --parties --clans      # the clan talk is off without --clans
python -m l2_agent.longrun run plan.json --online N --hours H --clans
L2_CLAN_WAIT_MIN=10   # with Player.ini ClanPenaltiesInMinutesForTests = 10 on a test server
```

`CharacterConfig.clans` gives a character its `ClanDesk`; it is off until the live tests are done: start the agent
with `--clans` or with `L2_CLANS=1` in its environment. A founder founds a clan from level
10-20 (by its leadership); members give 2-8 % of their spare adena a few times a day; the leader raises the level
when its SP, the adena (its own and the warehouse's) and the item are there.

## Not done

- Levels 3-5 need the Blood Mark (a raid drop) and the items of quests 501 and 503: the desk says what is missing
  (`clan_self.needs`), nothing goes for them yet.
- No clan wars, sieges, castles, manor (PvP layer first).
- The hall: bids only; no functions, no doors, nothing sold.
