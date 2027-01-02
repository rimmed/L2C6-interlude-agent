"""How players write of soul crystals in the chat ("куплю синій SA 5", "red sc 7"), and how an agent calls one."""

from __future__ import annotations

import re

#: colour -> the ids by stage (``LevelUpCrystalData.xml``), here for the talk, which has no session to ask
IDS = {"red": (*range(4629, 4640), 5577, 5580, 5908), "green": (*range(4640, 4651), 5578, 5581, 5911),
       "blue": (*range(4651, 4662), 5579, 5582, 5914)}
STAGE_OF = {i: (color, stage) for color, ids in IDS.items() for stage, i in enumerate(ids)}
UA = {"red": "червоний", "green": "зелений", "blue": "синій"}
_COLOR = r"(?P<red>черв\w*|красн\w*|red)|(?P<green>зелен\w*|green)|(?P<blue>син[іиьяєю]\w*|блакитн\w*|blue)"
_WORD = r"(?:sa|са|sc|соул\w*|soul(?: ?cr[iy]stal\w*)?|крис\w*|кріс\w*|cr[iy]stal\w*|душ\w*)"
_STAGE = r"(?:stage|стейдж\w*|стад\w*|lvl|лвл|рівн\w*|рів)?\.?"
_NAMED = re.compile(rf"(?:\b{_WORD}[ :-]*)*\b(?:{_COLOR})\b[ :-]*(?:\b{_WORD}[ :-]*)*{_STAGE}[ :-]*(?P<n>1[0-3]|\d)(?!\d|[.,]\d|\s*(?:kk|кк|k|к|m|м)(?!\w))", re.IGNORECASE)


def called(item_id: int) -> str:
    """"синій SA кристал 5"."""
    color, stage = STAGE_OF[int(item_id)]
    return f"{UA[color]} SA кристал {stage}"


def find(text: str) -> tuple[int, tuple[int, int]] | None:
    """The crystal a line names (a colour and a stage) and where it says so."""
    m = _NAMED.search(text)
    if m is None:
        return None
    color = next(c for c in IDS if m[c])
    return IDS[color][int(m["n"])], m.span()


def without(text: str) -> str:
    """The line without the crystal's name: its stage is neither a count nor a price."""
    found = find(text)
    return text if found is None else text[:found[1][0]] + " " + text[found[1][1]:]
