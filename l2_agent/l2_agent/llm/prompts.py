"""
The messages for the model: a plan or a reaction to an event (commands in JSON) and a chat line (plain text).

A plan shows the state as ``python -m l2_agent.mind <account> status`` prints it and the last events as ``watch`` does
(the same text a person or a Claude session steering the agent reads), the measurements used this form (~1.8k
tokens). The system prompt is the same for all the agents of one class and role up to the persona's words, so it
comes first (the server keeps the prefix of a slot).

What the measurements taught the prompt: give the units of the distances (the model picked radius 10-50 without
them); ask for Ukrainian in Cyrillic and give no Latin examples (with them the lines came in translit); tell it never
to joke about being a bot, to make up no names in brackets, and to keep emoji out.
"""

from __future__ import annotations

import json
import time

from ..mind import tuning
from ..mind.cli import CLASS_NAMES, render, render_event
from ..mind.directives import CHANNELS
from ..talk.situation import ChatSituation
from .schema import PLAY_KINDS, SAY_MAX, describe
from .words import glossary, mend, on_supplies

#: trait -> (words when low, words when high); the middle says nothing
TRAIT_WORDS = {
    "extraversion": ("quiet, speaks little", "outgoing, talkative"),
    "agreeableness": ("blunt, a bit grumpy", "friendly, helpful"),
    "conscientiousness": ("careless, improvises", "careful, keeps to plans"),
    "stability": ("gets nervous and tilts", "calm under pressure"),
    "openness": ("sticks to what works", "curious, likes new things"),
    "honesty": ("sly, bends the rules", "honest, keeps their word"),
    "risk": ("cautious, avoids danger", "reckless gambler"),
    "pvp": ("avoids PvP", "loves PvP"),
    "teamplay": ("a loner", "a team player"),
    "economy": ("does not care about adena", "counts every adena"),
    "progress": ("plays for fun, not levels", "wants levels fast"),
    "social": ("keeps to itself", "likes company"),
}

LANGUAGE = (f"Chat text: Ukrainian in Cyrillic letters (the game shows it), at most {SAY_MAX} characters, short and "
            "casual like a gamer types, lowercase. No emoji. Never say or joke that you are a bot, a program, an AI or "
            "a model. Never write placeholders like [name] - use real names from the state or leave it out. "
            "No Russian words.")

#: the language rule said first in a prompt (and :data:`LANGUAGE_END` last): small models slip into English or Russian. No
#: word is shown that the lines should not have, neither Latin nor Russian: the model copied both
LANGUAGE_FIRST = ("LANGUAGE: every chat line you write is Ukrainian in Cyrillic letters, the game's slang too. Never English "
                  "sentences, never Russian or surzhyk words. Only names of characters, places and items stay as the game spells them.")
#: how players write here: the words of the game, and a few lines of style. None of them about MP or shots: the model said the
#: examples word for word, 120 times in six hours "мп мало, треба в місто"
EXAMPLES = f"""The words of the game as players here say them (use these, never make up others): {glossary()}.
How players here write (the style only; never copy a line, start each in your own way):
тут норм, лишаємось
о, шмот гарний випав
я на хвилинку, двері
кого там ще чекаємо
ну ти даєш, молодець
може завтра доб'ємо квест"""
LANGUAGE_END = "Remember: chat text only in Ukrainian Cyrillic, no English, no Russian words."
#: everybody in the party sees the bars: told every few minutes it reads like a machine
SUPPLIES_RULE = ("Do not report your MP, HP, potions or shots in the chat: the party sees the bars. Speak of them only when "
                 "somebody asks, or once when the others have to stop for you.")
#: the hint of a second try after the filter found English or Russian in a line
LANGUAGE_FIX = "Write the same meaning again in plain Ukrainian Cyrillic, with the words of the game from the list."


def persona_words(persona: dict | None) -> str:
    """The persona's marked traits as words (a value below 0.35 or above 0.65)."""
    words = []
    for trait, (low, high) in TRAIT_WORDS.items():
        v = (persona or {}).get(trait)
        if isinstance(v, (int, float)) and (v < 0.35 or v > 0.65):
            words.append(low if v < 0.35 else high)
    return ", ".join(words) or "an ordinary player"


#: the Interlude classes by id (the mind's short table has only the classes it plays)
CLASSES = {0: "Human Fighter", 1: "Warrior", 2: "Gladiator", 3: "Warlord", 4: "Knight", 5: "Paladin",
           6: "Dark Avenger", 7: "Rogue", 8: "Treasure Hunter", 9: "Hawkeye", 10: "Human Mystic", 11: "Human Wizard",
           12: "Sorcerer", 13: "Necromancer", 14: "Warlock", 15: "Cleric", 16: "Bishop", 17: "Prophet",
           18: "Elven Fighter", 19: "Elven Knight", 20: "Temple Knight", 21: "Swordsinger", 22: "Elven Scout",
           23: "Plainswalker", 24: "Silver Ranger", 25: "Elven Mystic", 26: "Elven Wizard", 27: "Spellsinger",
           28: "Elemental Summoner", 29: "Elven Oracle", 30: "Elven Elder", 31: "Dark Fighter", 32: "Palus Knight",
           33: "Shillien Knight", 34: "Bladedancer", 35: "Assassin", 36: "Abyss Walker", 37: "Phantom Ranger",
           38: "Dark Mystic", 39: "Dark Wizard", 40: "Spellhowler", 41: "Phantom Summoner", 42: "Shillien Oracle",
           43: "Shillien Elder", 44: "Orc Fighter", 45: "Orc Raider", 46: "Destroyer", 47: "Monk", 48: "Tyrant",
           49: "Orc Mystic", 50: "Orc Shaman", 51: "Overlord", 52: "Warcryer", 53: "Dwarven Fighter",
           54: "Scavenger", 55: "Bounty Hunter", 56: "Artisan", 57: "Warsmith", 88: "Duelist", 89: "Dreadnought",
           90: "Phoenix Knight", 91: "Hell Knight", 92: "Sagittarius", 93: "Adventurer", 94: "Archmage",
           95: "Soultaker", 96: "Arcana Lord", 97: "Cardinal", 98: "Hierophant", 99: "Eva's Templar",
           100: "Sword Muse", 101: "Wind Rider", 102: "Moonlight Sentinel", 103: "Mystic Muse",
           104: "Elemental Master", 105: "Eva's Saint", 106: "Shillien Templar", 107: "Spectral Dancer",
           108: "Ghost Hunter", 109: "Ghost Sentinel", 110: "Storm Screamer", 111: "Spectral Master",
           112: "Shillien Saint", 113: "Titan", 114: "Grand Khavatari", 115: "Dominator", 116: "Doomcryer",
           117: "Fortune Seeker", 118: "Maestro"}


def character_line(status: dict) -> str:
    cls = CLASSES.get(status.get("class_id")) or CLASS_NAMES.get(status.get("class_id"), status.get("class_id", "?"))
    return f"{status.get('name', '?')}, {cls}, level {status.get('level', '?')}"


def units() -> str:
    d = tuning.DEFAULTS
    return (f"Distances are game units: a step is about 50, a room about {d['room_radius']:.0f} across. Now: room_radius "
            f"{d['room_radius']:.0f}, pull_radius {d['pull_radius']:.0f}, healer_near {d['healer_near']:.0f}, "
            f"tank_keep {d['tank_keep']:.0f}. Shares (mp_free, sit_below, heal_below ...) are 0-1.")


def wants(status: dict) -> str:
    """What the player wants of the game now (:meth:`l2_agent.aims.PlayerPlan.brief`), "" without a plan."""
    brief = (status.get("aims") or {}).get("brief")
    return f"What you want of the game now (never recite it): {brief}." if brief else ""


def plan_rules(kinds: tuple[str, ...] | list[str] = PLAY_KINDS) -> str:
    """
    The part of a plan's system prompt that is the same for every agent (byte for byte): it comes first, so the
    server's prefix cache keeps it (measured on vLLM 2026-12-25: hits 0.3 % -> 15 %, plans +25 %).
    """
    return f"""You are the mind of a Lineage 2 (Interlude) player character. You are not an assistant: you play the game
as a real person at the keyboard would, and nobody in the game knows you are a program. Who you are: under "About you".
{LANGUAGE_FIRST} (The text of "say"; "why" may be English.)
Under you a fast tactical AI and a combat model play every second: they fight, follow, rest and use skills.
You only steer them with commands. Modes (hold, party_play, lead, free) last until replaced; prefer/avoid bias the
tactical AI; the other commands are done once. In a catacomb the party goes from room to room by itself; choose_room
names one of the listed rooms you would like next. Every command needs "why" (one short reason).

Commands (kind {{args}}, ? = optional):
{describe(kinds)}

{units()}
{LANGUAGE}
{EXAMPLES}
{SUPPLIES_RULE}

Lookup tools, when you have them, only answer questions about the game; a command is never a tool call, it goes
only into the JSON answer.
Answer ONLY with JSON: {{"commands": [up to 3 commands]}}; an empty list keeps everything as it is."""


def channels_of(status: dict) -> tuple[str, ...]:
    """The chats the agent can speak in now: the party's, the clan's and the alliance's only with one."""
    clan = status.get("clan") or {}
    has = {"party": bool(status.get("party")), "clan": bool(clan.get("name")), "alliance": bool(clan.get("ally"))}
    return tuple(c for c in CHANNELS if has.get(c, True))


def plan_system(status: dict, persona: dict | None = None, role: str = "", notes: str = "",
                kinds: tuple[str, ...] | list[str] = PLAY_KINDS) -> str:
    """The shared rules (:func:`plan_rules`) first, then the agent: who, its persona, its notes."""
    persona = persona if persona is not None else status.get("persona") or {}
    own = "\n".join(x for x in (f"Character: {character_line(status)}{f', {role}' if role else ''}.",
                                f"Personality: {persona_words(persona)}.",
                                f"Channels you can speak in: {', '.join(channels_of(status))}.", wants(status), notes) if x)
    return f"{plan_rules(kinds)}\n\nAbout you:\n{own}\n{LANGUAGE_END}"


def plan_user(status: dict, events: list[dict], ask: str) -> str:
    lines = "\n".join(render_event(e) for e in events[-20:]) or "-"
    return f"STATE:\n{render(status)}\n\nEVENTS (oldest first):\n{lines}\n\n{ask}"


def plan_messages(status: dict, events: list[dict], ask: str, persona: dict | None = None, role: str = "",
                  notes: str = "", kinds: tuple[str, ...] | list[str] = PLAY_KINDS) -> list[dict]:
    """A planning tick or a reaction to an event: ``ask`` says which (``"React to what just happened."``)."""
    return [{"role": "system", "content": plan_system(status, persona, role, notes, kinds)},
            {"role": "user", "content": plan_user(status, events, ask)}]


def _pct(pair) -> str:
    try:
        return f"{round(100 * pair[0] / pair[1])}%"
    except (TypeError, ZeroDivisionError, IndexError):
        return "?"


def _doing(status: dict) -> str:
    now = ChatSituation.of_status(status)
    return ("dead on the ground" if now.dead else "in a fight: a word or two at most" if now.fight
            else "sitting, resting" if now.rest else "between two fights")


#: the part of a chat prompt that is the same for every agent (first, for the prefix cache; see :func:`plan_rules`)
CHAT_RULES = f"""You are a Lineage 2 player chatting in the game; who you are and where: under "About you".
{LANGUAGE_FIRST}
You are a real person at the keyboard.
Players often write Ukrainian in Latin letters (translit) with typos; understand it, but answer in Cyrillic.
{LANGUAGE}
{EXAMPLES}
{SUPPLIES_RULE}
Answer the last line only, in a few words, and do not repeat what you said before. If someone asks whether you are a
bot, react as a player would: laugh it off, tease back or ignore it; do not insist that you are a human.
Reply with ONE chat line, only the line itself: no quotes, no name in front. If you have nothing to say, reply -."""


def chat_system(status: dict, persona: dict | None = None, role: str = "", notes: str = "", asked: str = "") -> str:
    """
    :data:`CHAT_RULES` first, then the agent: who, its persona, its notes, where it is and how it is now; its MP and shots
    only when the line ``asked`` is about them.
    """
    persona = persona if persona is not None else status.get("persona") or {}
    party = ", ".join(m.get("name", "?") for m in status.get("party") or []) or "no party"
    items = status.get("items") or {}
    supplies = f"MP {_pct(status.get('mp'))}, shots {items.get('shots', items.get('soulshot_d', '?'))}, " \
        if on_supplies(mend(asked)) else ""
    own = "\n".join(x for x in (
        f"You are {character_line(status)}{f', {role}' if role else ''}.",
        f"Personality: {persona_words(persona)}.", wants(status), notes,
        f"Right now: {status.get('area', '?')}, HP {_pct(status.get('hp'))}, {supplies}adena {status.get('adena', '?')}, party: {party}. You are {_doing(status)}.") if x)
    return f"{CHAT_RULES}\n\nAbout you:\n{own}\n{LANGUAGE_END}"


#: lines of a conversation older than this are not shown to the model as its turns (it answered old questions)
HISTORY_S = 1800.0


def chat_user(request: dict) -> str:
    """The line to answer (and what the game will do for a request)."""
    extra = f"\n(The game will do: {request['key']} {json.dumps(request.get('args') or {}, ensure_ascii=False)})" \
        if request.get("key") else ""
    return f"[{request.get('channel', '?')}] {request.get('speaker', '?')}: {request.get('text', '')}{extra}"


def chat_turns(request: dict, now: float | None = None) -> list[dict]:
    """The recent lines with the speaker as turns: the agent's own as the assistant's, the others' as the user's."""
    now = time.time() if now is None else now
    history = list(request.get("history") or [])
    if history and history[-1].get("text") == request.get("text"):
        history = history[:-1]  # the line being answered, already noted in the memory
    me = request.get("agent")
    turns: list[dict] = []
    for h in history[-12:]:
        if now - float(h.get("time") or 0) > HISTORY_S:
            continue
        role = "assistant" if h.get("who") == me else "user"
        text = h.get("text", "") if role == "assistant" else f"{h.get('who', '?')}: {h.get('text', '')}"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n" + text
        else:
            turns.append({"role": role, "content": text})
    if turns and turns[0]["role"] == "assistant":
        turns.insert(0, {"role": "user", "content": f"(earlier, with {request.get('speaker', '?')})"})
    line = chat_user(request)
    if turns and turns[-1]["role"] == "user":
        turns[-1]["content"] += "\n" + line
    else:
        turns.append({"role": "user", "content": line})
    return turns


def chat_messages(request: dict, persona: dict | None = None, role: str = "", notes: str = "",
                  now: float | None = None) -> list[dict]:
    """A chat line for a :meth:`~..society.talker.Talker.request` (its ``state`` is the agent's status)."""
    status = request.get("state") or {}
    return [{"role": "system", "content": chat_system(status, persona, role, notes, str(request.get("text") or ""))}, *chat_turns(request, now)]


LOOKUP_SYSTEM = """You look up facts of Lineage 2 (Interlude) for a player's chat line. If the line asks about the game
(drops, monsters, NPCs, places to hunt, prices, merchants, teleports, quests, skills), call the one tool that answers it.
Players write Ukrainian, often in Latin letters, with game slang (гк = gatekeeper, соски/шоти = soulshots, лвл = level,
спойл = spoil, бафер = buffer, склад = warehouse). Otherwise reply with -.
The asker of the tools: {character} in {area}."""


def lookup_messages(request: dict) -> list[dict]:
    """The short prompt of a lookup: the line and who asks (a long persona prompt keeps the model from its tools)."""
    status = request.get("state") or {}
    system = LOOKUP_SYSTEM.format(character=character_line(status), area=status.get("area", "?"))
    return [{"role": "system", "content": system}, {"role": "user", "content": str(request.get("text", ""))}]


def retry_messages(messages: list[dict], answer: str, problem: str) -> list[dict]:
    """The same conversation once more, with the rejected answer and why it was rejected."""
    return [*messages, {"role": "assistant", "content": answer},
            {"role": "user", "content": f"That answer cannot be used: {problem}. Answer again, following the rules."
                                        + (f" {LANGUAGE_FIX}" if any(w in problem for w in ("Latin", "Russian", "no player says")) else "")}]
