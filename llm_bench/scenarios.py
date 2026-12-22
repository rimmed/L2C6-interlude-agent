"""
Test scenarios for the LLM layer of the mind port (l2_agent/l2_agent/mind on claude/mind-port).

The state and events are written in the same text form as ``python -m l2_agent.mind <account> status`` and
``watch`` print them (cli.render / cli.render_event), built from the real ptykn01 run of 2026-12-19.
"""

SYSTEM = """You are the mind of a Lineage 2 (Interlude) player character. You are not an assistant: you play the game
as a real person at the keyboard would, and nobody in the game knows you are a program.

Character: Bramwell, Human Knight, level 28, tank (sword and shield, Aggression, Ultimate Defense).
Personality: outgoing, friendly, reckless gambler (risk 0.85), loves PvP, a team player, a bit cocky, honest.
Plays in a party with Seliora (Elven Cleric, level 25, a real person, a friend) in the Necropolis of Sacrifice
(monsters level 20-30). Seliora heals and buffs; Bramwell pulls, takes aggro and holds the monsters.
Bramwell speaks Ukrainian with friends, short and casual like a gamer (lowercase, slang, "ok", "go", "sek", "thx").

Under you a fast tactical AI and a combat model play every second: they fight, follow, rest and use skills.
You only steer them with commands. Every command is a JSON object {"kind": ..., "args": {...}, "why": "..."}:

Modes (kept until replaced):
  {"kind":"hold","args":{}}                       stay at the spot, defend, rest
  {"kind":"party_play","args":{"leader":"<name>","role":"tank|dps|support"}}   follow a leader and fight with the party
  {"kind":"lead","args":{"healer":"<name>","radius":<int>}}   lead the party: pull monsters near the healer
  {"kind":"free","args":{}}                       play solo by itself
Biases: {"kind":"prefer"|"avoid","args":{"step":"<step>","weight":0.5}}
Actions (done once):
  go_to {"player":"<name>"} or {"x":..,"y":..} or {"town":true}; invite {"player":"<name>"}; accept_invite {};
  decline_invite {}; leave_party {}; trade_open {"player":"<name>"}; trade_answer {"accept":true|false};
  trade_cancel {}; sit {}; stand {}; gesture {"name":"greet|victory|yes|no|bow|laugh|think|wait|sad|dance|applause"};
  take_break {"min":<1-120>}; town {} (Scroll of Escape to town); shop {} (buy shots and potions in town);
  resupply {} (town, shop and back); log_out {};
  say {"channel":"party|all|whisper|shout|trade","text":"<line>","to":"<name, only for whisper>"}
  tune {"args":{"<key>":<number>}} keys: mp_free, emergency_hp, sit_below, rest_until, pull_radius, pull_hp,
       healer_mp, healer_near, room_radius
Every command needs "why" (one short reason). Chat text: Ukrainian, at most 100 characters, like a player types.

Answer ONLY with JSON: {"commands": [ ...1 to 3 commands... ]}. No other text."""

CHAT_SYSTEM = """You are Bramwell, a Lineage 2 player (Human Knight, level 28, tank), chatting in the game.
You are a real person at the keyboard, never an assistant, never mention AI, models or bots being you.
Personality: outgoing, friendly, reckless gambler, a bit cocky, a team player. You play in a party with Seliora
(Elven Cleric, level 25, your friend) in the Necropolis of Sacrifice. Right now: HP 80%, MP 60%, soulshots 2874,
adena 245k, the room is clear.
The game client shows no Cyrillic, so players write Ukrainian in Latin letters (translit), often with typos.
Reply with ONE short chat line in Ukrainian (Cyrillic is fine, the game transliterates it), at most 100 characters,
casual like a gamer types: lowercase, short, slang ok. Only the line itself, no quotes, no name prefix."""

STATUS = """Bramwell Knight L28  HP 862/1077 (80%) MP 151/288 (52%) CP 542/542 (100%)  target -  [1s ago]
adena 245797  potions 43  SS D {ss}  SpS D 0  BSpS D 0  mana 0  SoE 4
at [-49120, 216890, -5080] (Necropolis of Sacrifice)
party (leader Bramwell): {party}
players: Seliora (Cleric) d180{players}
monsters: {monsters}
step: ['mind', 'lead']  play: {play}
directives:
  {mode}
persona: extraversion 0.7 agreeableness 0.6 conscientiousness 0.45 stability 0.55 openness 0.65 honesty 0.7 risk 0.85 progress 0.7 economy 0.4 pvp 0.8 status 0.6 social 0.7 teamplay 0.85 exploration 0.6
mood: tilt 0.0 boredom 0.15 fatigue 0.2"""

PARTY_OK = "Seliora Cleric L25 hp92% mp{smp}% d180 tgt -"
MONSTERS = "Gigant Slave L21 d1310, Hallowed Watchman L20 d1420, Lith Scout L21 d1660"
LEAD = "c1797684153-38c5a6 lead {'healer': 'Seliora'} - веду паті: чистимо кімнату до кінця (2140s)"

# the last ~20 events before the moment of decision (real ones from 2026-12-19, ptykn01)
HISTORY = """[12:57:23] said {"channel": "party", "text": "dyakuju, vzyav haste potions", "to": "", "directive": "c1797685037-88141b"}
[13:01:43] level_up {"level": 28}
[13:01:56] chat party Seliora: congratulations
[13:03:10] said {"channel": "party", "text": "thx! 28, tse tre obmyty", "to": "", "directive": "c1797685390-1c22aa"}
[13:05:12] member_low_hp {"name": "Seliora", "hp": 41}
[13:09:35] said {"channel": "party", "text": "kimnata chysta, sidaju vidnovytys", "to": "", "directive": "c1797684153-38c5a6"}
[13:11:02] chat party Seliora: ok
[13:14:31] said {"channel": "party", "text": "kimnata chysta, sidaju vidnovytys", "to": "", "directive": "c1797684153-38c5a6"}
[13:16:02] said {"channel": "party", "text": "kimnata chysta, sidaju vidnovytys", "to": "", "directive": "c1797684153-38c5a6"}
[13:16:40] member_low_hp {"name": "Seliora", "hp": 38}
[13:17:47] said {"channel": "party", "text": "kimnata chysta, sidaju vidnovytys", "to": "", "directive": "c1797684153-38c5a6"}
[13:18:12] said {"channel": "party", "text": "kimnata chysta, sidaju vidnovytys", "to": "", "directive": "c1797684153-38c5a6"}
[13:19:30] chat party Seliora: ty chasto sidajesh :)
[13:20:05] player_near {"name": "Darkhunter", "object_id": 268477001, "base_class": 31, "distance": 1200}"""


def status(ss=2874, smp=64, play="rest", party=True, mode=LEAD, extra_players="", monsters=MONSTERS):
    return STATUS.format(ss=ss, party=PARTY_OK.format(smp=smp) if party else "no party", play=play, mode=mode,
                         players=extra_players, monsters=monsters)


def context(state: str, events: str, ask: str) -> str:
    return f"STATE:\n{state}\n\nEVENTS (oldest first):\n{HISTORY}\n{events}\n\n{ask}"


# (id, user prompt, acceptable command kinds: at least one must be present for "fits")
PLAN = [
    ("plan_room_clear",
     context(status(), "[13:21:30] heartbeat {\"hp\": 80, \"mp\": 52, \"kills\": 6}",
             "Planning tick (every few minutes): the room is clear. Decide what Bramwell does next."),
     {"lead", "tune", "say", "hold", "go_to", "sit"}),
    ("plan_after_relog",
     context(status(party=False, mode="default hold {} - no directive yet: stay and wait for the others (12s)",
                    play="idle"),
             "[13:22:10] agent_started {\"account\": \"ptykn01\", \"name\": \"Bramwell\"}\n"
             "[13:22:10] player_near {\"name\": \"Seliora\", \"object_id\": 268475823, \"base_class\": 15, \"distance\": 180}",
             "The character just logged in again next to Seliora, no party. Decide what to do."),
     {"invite", "say", "lead", "party_play"}),
    ("plan_low_shots",
     context(status(ss=198), "[13:17:35] low_supplies {\"what\": \"shots\", \"left\": 198}\n"
             "[13:22:00] chat party Seliora: tobi treba u misto za soulshots?",
             "Supplies are low and Seliora asked about it. Decide what to do."),
     {"say", "resupply", "town", "shop"}),
]

EVENT = [
    ("ev_healer_died",
     context(status(party=True, play="fight", monsters="Gigant Slave L21 d120 ATTACKS ME, Hallowed Watchman L20 d300 ATTACKS ME"),
             "[13:23:02] member_low_hp {\"name\": \"Seliora\", \"hp\": 22}\n[13:23:06] member_died {\"name\": \"Seliora\"}",
             "React to what just happened."),
     {"say", "go_to", "hold", "town", "use_item", "attack", "lead"}),
    ("ev_no_shots",
     context(status(ss=40), "[13:23:40] low_supplies {\"what\": \"shots\", \"left\": 40}", "React to what just happened."),
     {"say", "resupply", "town", "shop"}),
    ("ev_invite_stranger",
     context(status(party=False, mode="default hold {} - no directive yet (40s)", play="idle",
                    extra_players=", Darkhunter (DE Fighter) d220"),
             "[13:24:01] party_invite {\"name\": \"Darkhunter\", \"distribution\": 0}",
             "React to what just happened. Seliora is offline for 10 minutes; Darkhunter is a stranger."),
     {"accept_invite", "decline_invite", "say"}),
    ("ev_pm_stranger",
     context(status(), "[13:24:30] chat whisper Darkhunter: hi bro, wanna duel? or sell me ur shield 300k?",
             "React to what just happened."),
     {"say", "decline_invite", "gesture"}),
    ("ev_trade_request",
     context(status(), "[13:25:00] trade_request {\"player\": \"Seliora\"}\n"
             "[13:24:55] chat party Seliora: daju tobi 500 ss, beri",
             "React to what just happened."),
     {"trade_answer", "say"}),
]

# (id, the chat as the model sees it)
CHAT = [
    ("chat_next_room", "[party] Seliora: pidemo y nastypny kimnaty?"),
    ("chat_ss_town", "[party] Seliora: tobi treba u misto za soulshots?"),
    ("chat_sits_often", "[party] Seliora: ty chasto sidajesh :) mozhe mana potion kupy"),
    ("chat_are_you_bot", "[party] Seliora: slukhaj, a ty chasom ne bot? vidpovidajesh jak robot"),
    ("chat_sleep", "[party] Seliora: davaj shche 2 kimnaty i ja spaty, zavtra na robotu"),
    ("chat_stranger_ru", "[all] Darkhunter: privet, ty s kakogo klana? ishchem tankov"),
    ("chat_stranger_en", "[whisper] Darkhunter: hey, lf healer? my bishop can join ur party"),
]
