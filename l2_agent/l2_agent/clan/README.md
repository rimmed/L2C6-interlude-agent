# Clans

How an agent lives with clans, as a player does: it stays alone, joins a clan or founds one by its nature, gives to
the clan's warehouse, and as a leader sets the ranks, raises the clan's level, learns its skills, founds the academy
and the guards and bids on a clan hall. Wars, sieges and castles are not here: they wait for the PvP layer.

Run against the live server on 2026-12-27 with two clans of some twenty agents: recruiting, ranks, the warehouse, levels
2 and 3, the academy and its graduates, an alliance, a bid on a hall, a clan skill and an expulsion.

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
| `proof.AllianceProof` | character | quest 501, for the clan's fourth level: the leader's and a member's part |
| `ambition.ClanAmbition` | character | quest 503, for its fifth |
| `muster.Muster` | character | who has come to the leader's muster, the parties, when they set out |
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

Without `--parties` the society sets a member free that waits for its first directive (`hold` after a login).

`CharacterConfig.clans` gives a character its `ClanDesk`; it is off until the live tests are done: start the agent
with `--clans` or with `L2_CLANS=1` in its environment. A founder founds a clan from level
10-20 (by its leadership); members give 2-8 % of their spare adena a few times a day; the leader raises the level
when its SP, the adena (its own and the warehouse's) and the item are there.

## Not done

- No clan wars, sieges, castles, manor (PvP layer first).
- The hall: bids only; no functions, no doors, nothing sold.

## Growing through the levels

`growth.py`. The leader's desk knows what the next level lacks (`ClanDesk.missing`, the clan's warehouse counted in) and
turns the part the members can bring into one `ClanNeed`: adena (levels 1 and 2) or a thing that can be handed over (the Blood Mark of level 3; it drops from
the Blood Queens of the Dragon Valley, level 60). The leader says it in the clan's chat every few hours
(`ClanTalk._call_clan`); a member's talk reads the line (`recruit.read_need`) and passes it to its character as the
command `clan_call`. Who put something into the warehouse says so there ("541к на складі клану"); the leader thanks and goes
to look (`clan_put`). A called member gives more adena and sooner than by itself (`ClanDuty.gift`), likes the hunting
grounds where the thing drops (`ClanDesk.wanted` feeds the market's `GatherWish`), and puts the thing into the clan's
warehouse (step `bring`). The leader looks into the warehouse more often while it waits, takes the thing out and raises
the level. Levels 4 and 5 take a quest each (501, 503, below).

**The first level.** A clan of level 0 has no warehouse, so its 650 000 adena and 20 000 SP lie with the leader. In the
8-hour run of 2026-12-27 eleven clans were founded and none got its first level: one leader had 642 000 and went for
gear, another spent its SP on skills. So the leader keeps the price back (`ClanDesk.saving`, `ClanGrowth.saved`): its
gear, bought at merchants or from players, gets only what is above it, its trainer only the SP above it; shots, potions
and fares are bought as before. The leader calls in the clan's chat with other words ("кидайте мені в трейд"), and a
member that took the call opens a trade with the leader when it sees it (`ClanDesk.hands`, `ClanTalk._hand_adena`; out of
a party it walks up to it), puts the adena in and notes the gift (step `handed`). A member in a town that does not see
the leader asks it by whisper where it is (`ClanTalk._hand_line`): the leader goes to the market town near it, writes
that it stands there and waits five minutes, and the member comes. Who is about to found a clan saves the price already. From level 1 on the leader's purse
is its own again; its SP are kept for a later level only when nothing else is missing.

What the clan waits for comes before everything else (`ClanDesk.pressing`): a member's errand, a leader's quest that is
under way and moved within the last hour and a half. A market shop or a hunt ends for it.

For a day after an expulsion the server lets nobody into the clan (system message 231): the leader and the officers call
nobody then (`ClanMemory.takes_new`). A graduate of the academy is no expelled member: it may come back at once.

`L2_CLAN_DAY_S` shortens the clan's "day" for a test run (default 86400): the ranks a leader gives by itself come after
2 and 7 such days, a member gone for 10 is let go.

## The quest for the fourth level (501, Proof of Clan Alliance)

`proof.py`, `AllianceProof`. The quest is the clan's: the leader starts it at Sir Kristof Rodemai (Giran) and waits
beside Kalis (north of Oren, next to the Statue of Offering); three members of level 40+ offer their lives to the statue
and hand their Symbols of Loyalty to the leader; the leader drinks Kalis' poison (70 minutes; it holds the leader in
place); the same three hunt one herb each (three kinds of shamans), Athrea's 16 boxes die, the Blood of Eva goes to the
leader, Kalis and Sir Kristof do the rest.

- The leader's stage is read from the quest's condition and the bag (`AllianceProof.stage`), so nothing is lost by a
  restart. The desk's step `quest` does the next step (`lead`); it is offered when the clan is of level 3 and has
  three members of 40+ beside the leader, and comes before everything once the quest is under way.
- A member's part comes from the leader in the clan's chat: the clan talk reads the leader's lines
  (`recruit.read_quest`) and sends the command `clan_errand`; the desk's step `errand` does the part (`symbol`, `herb`
  with the shaman's id, `deliver`). A member that carries a symbol or the blood is on its way to the leader by itself.
- The things change hands in a plain trade: the member's clan talk opens it beside the leader and puts the thing in;
  the leader's mind takes a trade of a clanmate as it takes one of a party member.

- Athrea starts her game only when all three herbs are found, and only for the finder of the first. Who has a herb says so,
  waits beside her for four minutes and lives its own life then; the leader, who has heard of all three, names the first
  finder and calls everybody that gave a symbol (`boxes`), every five minutes until the blood is there.
- A member that died three times at a part (of either quest, the way to a muster apart) leaves it alone for two hours and
  says so (`desk.ERRAND_DEATHS`).

- The poison takes 20 HP a second, 84 000 in all. The leader takes potions for it along (`POISON_HP`), bought in Giran
  before the quest, and drinks one whenever its HP are below three quarters. When it dies all the same, the poison and
  the quest are over: it gives the quest up, says so in the clan's chat, and each member gives up its own (`anew`), for
  the statue takes nobody twice.
- The game cuts a long chat line in two, in the middle of a name if need be: every member gets its herb in its own line.

## The quest for the fifth level (503, Pursuit of Clan Ambition)

`ambition.py`, `ClanAmbition`. The leader's bag and the quest's condition say what is next (`plan`): a talk, the Blitz
Wyrms beside Lutz and Fritz, the drakes' eggs, the Lesser Giants, the grave keeper. The things of the quest drop to the
leader only, so the members (55+) hunt beside it: it calls them in the clan's chat (`HUNTS`).
Who has come for one hunt goes along to the next, and the errand ends when the clan has its fifth level.

To the giants and to the cemetery the clan goes as an ordinary party (`GROUNDS`), not one by one: `support.py` heals the
party only, and on 2026-12-28 eleven of levels 61-76 died seventeen times on the way without getting there.

1. The leader calls in the clan's chat ("збір в Адені біля гейткіпера ..."), goes there and waits (`Muster`). A member that
   agrees gets the errand `muster` and waits beside it.
2. They set out with a tank and a healer and enough people; without them the muster is put off for half an hour.
3. The leader's `PartyFinder` invites them without a talk (`_gather_clan`). From there it is the usual party: ready, shops,
   the way, the fight. Its place stays the quest's; more than nine make a second party when it has a tank and a healer too.
4. The way (`travel` with `part`): all meet at the gatekeeper's exit, the tank goes first and waits for who falls behind
   or fell (`Rally.march`). Nobody passes the monsters alone: a leader that came to life in the town calls all back.
5. The party ends when the leader has what the part needs ("збір закінчено").

Played live on 2026-12-27 (DuskOrder, level 5). What it taught:

- The Dragon Valley is entered by its gate (Antharas' Lair, from Giran). Hardin's Academy is nearer to Lutz and has no
  way to him, so `_reach` goes by the gate and on foot. The company is called before that way, not at its end.
- In sight is not beside: the gravekeeper is seen 2000 away in its hall, the leader walks up to it before the fight.
- The hunts want a party with a tank and a healer. Four mages died in the Dragon Valley and at the Lesser Giants, at
  level 61 and at 74: they were set down beside Lutz, six thunder wyrm eggs and the giants' things were given by GM.
  The other eggs, the six keys, the gravekeeper and all the talks were their own.
