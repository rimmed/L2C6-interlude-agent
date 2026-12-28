"""One picture of what a character sees and thinks: plain numbers and words, as the page gets them."""

from __future__ import annotations

import math
import time

from .verdict import TAKEN, Verdicts

#: lines of the chat, and how old at most
LINES, LINES_S = 8, 300.0


def _share(cur, most) -> float | None:
    return round(cur / most, 3) if most else None


def _party_play(character):
    """The party play under way, ``None``: the character is on its own."""
    mind = character.mind
    play = mind.play if mind is not None else None
    return play if play is not None and play.listen in character.session.listeners else None  # it listens while it runs


def _me(character) -> dict:
    s, c = character.session, character.session.char
    x, y, z = s.position
    return {"id": c.object_id, "name": s.conn.character_name, "class_id": c.class_id, "level": c.level, "x": x, "y": y, "z": z,
            "hp": _share(c.cur_hp, c.max_hp), "mp": _share(c.cur_mp, c.max_mp), "target": s.world.target_id or 0,
            "dead": s.world.dead, "sitting": s.world.sitting}


def _party(session) -> list[dict]:
    party, out = session.party, []
    for oid, m in (party.members.items() if party is not None else ()):
        z = (m.get("pos") or session.position)[2]
        at = session.players.get(oid) or (m.get("pos") or (None, None))[:2]
        target = session.player_targets.get(oid)
        out.append({"id": oid, "name": m.get("name"), "class_id": m.get("class_id"), "level": m.get("level"), "x": at[0], "y": at[1], "z": z,
                    "hp": _share(m.get("cur_hp") or 0, m.get("max_hp")), "mp": _share(m.get("cur_mp") or 0, m.get("max_mp")),
                    "leader": oid == party.leader_id, "sits": oid in session.players_sitting, "target": target[0] if target else 0})
    return out


def _mobs(session, play, verdicts: Verdicts, now: float) -> list[dict]:
    """The living monsters in sight, those kept off the model's radar as well, with the last verdict on each."""
    world, out = session.world, []
    radar = world.char.radar.entries
    on_us = play.on_party if play is not None else {}
    hit = play.party_hits if play is not None else {}
    for oid, npc in list(session.npcs.items()):
        if npc.dead or not npc.attackable:
            continue
        entry = radar.get(oid) or world._ignored_entries.get(oid) or {}
        line = {"id": oid, "npc": npc.npc_id, "name": entry.get("name"), "level": entry.get("level"),
                "x": entry.get("x", npc.x), "y": entry.get("y", npc.y), "z": entry.get("z", npc.z),
                "hp": _share(entry.get("cur_hp") or 0, entry.get("max_hp")), "hidden": oid not in radar,
                "on": on_us[oid][0] if oid in on_us else session.char.object_id if entry.get("attacking_me_until", 0.0) > now else 0,
                "fought": oid in hit}
        verdict = verdicts.of_mob.get(oid)
        if verdict is not None:
            line |= {"state": verdict.state, "why": verdict.why, "by": verdict.by, "age": round(now - verdict.at, 1),
                     "numbers": verdict.numbers}
        if oid == world.target_id:
            line["state"] = TAKEN
        out.append(line)
    return out


def _play(play) -> dict:
    """How the character plays with its party: what it waits for and the ground it keeps to."""
    out = {"way": play.way, "leader": play.leader, "note": play.note, "in_rooms": play.in_rooms, "front": play.fight.view.front if play.fight.view is not None else 0}
    if play.way == "lead" and not play.in_rooms:
        spot = play._party_spot()
        out["reach"] = {"x": spot.x, "y": spot.y, "r": round(play.reach)}
        if play.field is not None:
            out["field"] = {"x": play.field.x, "y": play.field.y, "r": round(play.radius)}
    chosen = play.tactics.choice if play.in_rooms else None
    if chosen is not None:
        out["tactic"] = chosen.journal()
    return out


def _rooms(rooms) -> dict | None:
    brief = rooms.brief()
    if brief is None:
        return None
    for line in brief["rooms"]:
        middle = rooms.map.rooms[line["room"]].middle
        line |= {"x": middle.x, "y": middle.y}
    return brief


def _going(character) -> list[list[int]]:
    """The way under the feet: the turns still ahead, or where the present move ends."""
    s, now = character.session, time.time()
    if s.motion is None or s.motion.arrived(now):
        return []
    end = s.motion.destination
    turns = [[p.x, p.y] for p in character.fighter.nav.going]
    if not turns:
        return [[end[0], end[1]]]
    # the turns behind are left out: from the one the present leg leads to, or lies on the way to
    at = min(range(len(turns)), key=lambda i: math.dist(turns[i], end[:2]))
    return turns[at:]


def _choice(choice, now: float) -> dict:
    return {"by": choice.by, "why": choice.why, "target": choice.target, "age": round(now - choice.at, 1), "unit": choice.unit,
            "ranked": [[m, round(v, 3)] for m, v in choice.ranked[:12]]}


def snapshot(character, now: float) -> dict:
    """The picture of a character now."""
    s = character.session
    verdicts = Verdicts.of(s)
    verdicts.keep_only(s.npcs)
    play, choice, pull = _party_play(character), verdicts.choice, verdicts.pull
    if pull is choice or pull is not None and (not pull.target or pull.target != s.world.target_id):
        pull = None  # told already, or of another monster
    return {
        "time": round(now, 2), "me": _me(character), "party": _party(s), "mobs": _mobs(s, play, verdicts, now),
        "going": _going(character), "step": list(character._step), "play": _play(play) if play is not None else None,
        "rooms": _rooms(character.fighter.rooms),
        "choice": None if choice is None else _choice(choice, now), "pull": None if pull is None else _choice(pull, now),
        "chat": [{"at": round(line["time"]), "channel": line["channel"], "name": line["name"], "text": line["text"], "own": line["own"]}
                 for line in list(s.chat)[-LINES:] if line["channel"] == "party" and now - line["time"] < LINES_S],
    }
