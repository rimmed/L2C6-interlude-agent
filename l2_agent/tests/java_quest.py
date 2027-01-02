"""
The server's quest scripts run without the server: a small interpreter for the part of Java they are written in, and a
world of one player, the NPCs the script puts there and a clock. ``test_second_quests.py`` plays the plans through it.
"""

from __future__ import annotations

import random
import re
from pathlib import Path

GAME = Path(__file__).resolve().parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game"
SCRIPTS = GAME / "data/scripts"
CLASSES = Path(__file__).resolve().parents[2] / ("L2J_Mobius/L2J_Mobius_CT_0_Interlude/java/org/l2jmobius/gameserver/"
                                                 "model/actor/enums/player/PlayerClass.java")

_TOKEN = re.compile(r'\s+|//[^\n]*|/\*.*?\*/|(?P<str>"(?:\\.|[^"\\])*")|(?P<num>0[xX][0-9a-fA-F]+|\d[\d_]*(?:\.\d+)?[LlFfDd]?)'
                    r"|(?P<name>[A-Za-z_]\w*)|(?P<op>->|\+\+|--|&&|\|\||[=!<>+\-*/%&|]=|::|[^\s\w])", re.S)
_BINARY = {"||": 1, "&&": 2, "|": 3, "&": 4, "==": 5, "!=": 5, "<": 6, ">": 6, "<=": 6, ">=": 6, "instanceof": 6,
           "+": 7, "-": 7, "*": 8, "/": 8, "%": 8}
_PRIMITIVES = {"int", "long", "double", "float", "boolean", "byte", "short", "char"}


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Return(Exception):
    def __init__(self, value):
        self.value = value


class Anything:
    """An object of the server that the quests only pass on: every call gives another one."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self

    def __call__(self, *args):
        return self


class Parser:
    """Java source -> nested tuples; expressions and statements as far as the quests go."""

    def __init__(self, source: str):
        self.tokens = [(m.lastgroup, m.group()) for m in _TOKEN.finditer(source) if m.lastgroup]
        self.at = 0

    def peek(self, ahead: int = 0) -> str:
        return self.tokens[self.at + ahead][1] if self.at + ahead < len(self.tokens) else ""

    def kind(self, ahead: int = 0) -> str:
        return self.tokens[self.at + ahead][0] if self.at + ahead < len(self.tokens) else ""

    def take(self, expected: str = "") -> str:
        token = self.peek()
        if expected and token != expected:
            raise SyntaxError(f"{expected!r} expected, not {token!r}: {' '.join(t for _, t in self.tokens[self.at - 8:self.at + 8])}")
        self.at += 1
        return token

    def accept(self, token: str) -> bool:
        if self.peek() == token:
            self.at += 1
            return True
        return False

    # -- the class --------------------------------------------------------------------------------------------------

    def script(self) -> tuple[list, dict, list]:
        """The class's (fields and static blocks, methods, constructor's body)."""
        while self.peek() != "class":
            self.at += 1
        self.take()
        name = self.take()
        while self.peek() != "{":
            self.at += 1
        self.take("{")
        fields, methods = [], {}
        while not self.accept("}"):
            while self.accept("@"):
                self.take()
            while self.peek() in ("public", "private", "protected", "static", "final"):
                self.at += 1
            if self.peek() == "class":  # an inner class: its fields are set by its constructor
                self.take()
                inner = self.take()
                methods[inner] = ("inner", *self._inner())
            elif self.peek() == "{":
                fields.append(self.block())
            elif self.peek() == name and self.peek(1) == "(":
                self.take()
                methods["<init>"] = (self._parameters(), self.block())
            else:
                nothing = {"boolean": False}.get(self.peek(), 0 if self.peek() in _PRIMITIVES else None)
                self._type()
                member = self.take()
                if self.peek() == "(":
                    methods[member] = (self._parameters(), self.block())
                else:
                    fields.append(("declare", member, ("value", nothing) if self.peek() == ";" else self._initial()))
                    self.take(";")
        return fields, methods, methods.pop("<init>")[1]

    def _inner(self) -> tuple[list[str], dict]:
        self.take("{")
        parameters, body, getters = [], None, {}
        while not self.accept("}"):
            while self.peek() in ("public", "private", "protected", "static", "final"):
                self.at += 1
            if self.kind() == "name" and self.peek(1) == "(":
                self.take()
                parameters, body = self._parameters(), self.block()
                continue
            self._type()
            member = self.take()
            if self.peek() == "(":
                getters[member] = (self._parameters(), self.block())
            else:
                self.take(";")
        return parameters, body, getters

    def _parameters(self) -> list[str]:
        self.take("(")
        names = []
        while not self.accept(")"):
            self.accept("final")
            self._type()
            names.append(self.take())
            self.accept(",")
        return names

    def _type(self) -> None:
        self.take()
        while self.accept("."):
            self.take()
        if self.accept("<"):
            depth = 1
            while depth:
                token = self.take()
                depth += (token == "<") - (token == ">")
        while self.peek() == "[" and self.peek(1) == "]":
            self.at += 2

    def _initial(self):
        return self._array() if self.accept("=") and self.peek() == "{" else \
            self.expression() if self.tokens[self.at - 1][1] == "=" else ("value", None)

    def _array(self):
        self.take("{")
        items = []
        while not self.accept("}"):
            items.append(self._array() if self.peek() == "{" else self.expression())
            self.accept(",")
        return "array", items

    # -- statements -------------------------------------------------------------------------------------------------

    def block(self):
        self.take("{")
        body = []
        while not self.accept("}"):
            body.append(self.statement())
        return "block", body

    def statement(self):
        token = self.peek()
        if token == "{":
            return self.block()
        if self.accept("if"):
            test = self._bracketed()
            then = self.statement()
            return "if", test, then, self.statement() if self.accept("else") else None
        if self.accept("switch"):
            return self._switch()
        if self.accept("for"):
            return self._for()
        if self.accept("while"):
            return "while", self._bracketed(), self.statement()
        if self.accept("return"):
            value = ("value", None) if self.peek() == ";" else self.expression()
            self.take(";")
            return "return", value
        if token in ("break", "continue"):
            self.take()
            self.take(";")
            return (token,)
        statement = self._declaration() or ("expression", self.expression())
        self.take(";")
        return statement

    def _declaration(self):
        final, start = self.accept("final"), self.at
        if self.kind() == "name":
            try:
                self._type()
                if self.kind() == "name" and self.peek(1) in ("=", ";", ":"):
                    name = self.take()
                    return "declare", name, self._initial() if self.peek() != ":" else None
            except IndexError:
                pass
        self.at = start
        if final:
            raise SyntaxError("a declaration was expected")
        return None

    def _bracketed(self):
        self.take("(")
        value = self.expression()
        self.take(")")
        return value

    def _switch(self):
        subject, cases = self._bracketed(), []
        self.take("{")
        while not self.accept("}"):
            labels = []
            while self.peek() in ("case", "default"):
                if self.accept("default"):
                    labels.append(None)
                else:
                    self.take()
                    labels.append(self.expression())
                self.take(":")
            body = []
            while self.peek() not in ("case", "default", "}"):
                body.append(self.statement())
            cases.append((labels, body))
        return "switch", subject, cases

    def _for(self):
        self.take("(")
        first = self._declaration()
        if first and self.accept(":"):
            items = self.expression()
            self.take(")")
            return "each", first[1], items, self.statement()
        self.take(";")
        test = self.expression()
        self.take(";")
        step = self.expression()
        self.take(")")
        return "for", first, test, step, self.statement()

    # -- expressions ------------------------------------------------------------------------------------------------

    def expression(self):
        value = self._binary(0)
        if self.accept("?"):
            then = self.expression()
            self.take(":")
            return "choose", value, then, self.expression()
        if self.peek() in ("=", "+=", "-="):
            return "assign", self.take(), value, self.expression()
        return value

    def _binary(self, least: int):
        left = self._unary()
        while _BINARY.get(self.peek(), 0) > least:
            operator = self.take()
            left = "binary", operator, left, self._binary(_BINARY[operator])
        return left

    def _unary(self):
        if self.peek() in ("!", "-"):
            return "unary", self.take(), self._unary()
        if self.peek() == "(" and self.peek(1) in _PRIMITIVES and self.peek(2) == ")":
            kind = self.peek(1)
            self.at += 3
            return "cast", kind, self._unary()
        return self._postfix(self._primary())

    def _primary(self):
        kind, token = self.tokens[self.at]
        if token == "(":
            return self._bracketed()
        self.at += 1
        if kind == "str":
            return "value", token[1:-1].encode().decode("unicode_escape") if "\\" in token else token[1:-1]
        if kind == "num":
            if token[:2] in ("0x", "0X"):
                return "value", int(token, 16)
            digits = token.rstrip("LlFfDd").replace("_", "")
            return "value", float(digits) if "." in digits else int(digits)
        if token in ("true", "false", "null"):
            return "value", {"true": True, "false": False, "null": None}[token]
        if token == "new":
            name = self.take()
            if self.peek() == "<":
                self.at -= 1
                self._type()
            while self.peek() == "[" and self.peek(1) == "]":
                self.at += 2
            return self._array() if self.peek() == "{" else ("new", name, self._arguments())
        return "name", token

    def _postfix(self, value):
        while True:
            if self.accept("."):
                value = "member", value, self.take()
            elif self.peek() == "(":
                value = "call", value, self._arguments()
            elif self.accept("["):
                value = "index", value, self.expression()
                self.take("]")
            elif self.peek() in ("++", "--"):
                value = "assign", self.take()[0] + "=", value, ("value", 1)
            else:
                return value

    def _arguments(self) -> list:
        self.take("(")
        arguments = []
        while not self.accept(")"):
            arguments.append(self.expression())
            self.accept(",")
        return arguments


class Script:
    """One script of the server: ``call("onTalk", npc, player)``. What it does not define itself is asked of ``host``."""

    _CACHE: dict[Path, tuple] = {}

    def __init__(self, path: Path, host):
        self.path = path
        self.source = path.read_text(encoding="utf-8")
        self.host = host
        if path not in self._CACHE:
            self._CACHE[path] = Parser(self.source).script()
        fields, self.methods, init = self._CACHE[path]
        self.fields: dict[str, object] = {}
        for field in fields:
            if field[0] == "declare":
                self.fields[field[1]] = self._value(field[2], self.fields)
            else:
                self._run(field, self.fields)
        self._run(init, {})

    def call(self, name: str, *arguments):
        parameters, body = self.methods[name]
        try:
            self._run(body, dict(zip(parameters, arguments)))
        except _Return as result:
            return result.value
        return None

    # -- running ----------------------------------------------------------------------------------------------------

    def _run(self, node, names: dict) -> None:
        match node:
            case ("block", body):
                for statement in body:
                    self._run(statement, names)
            case ("expression", value):
                self._value(value, names)
            case ("declare", name, value):
                names[name] = self._value(value, names)
            case ("if", test, then, otherwise):
                if self._value(test, names):
                    self._run(then, names)
                elif otherwise is not None:
                    self._run(otherwise, names)
            case ("switch", subject, cases):
                self._switch(self._value(subject, names), cases, names)
            case ("return", value):
                raise _Return(self._value(value, names))
            case ("break",):
                raise _Break
            case ("continue",):
                raise _Continue
            case ("while", test, body):
                self._loop(lambda: self._value(test, names), lambda: None, body, names)
            case ("for", first, test, step, body):
                self._run(first, names)
                self._loop(lambda: self._value(test, names), lambda: self._value(step, names), body, names)
            case ("each", name, items, body):
                left = list(self._value(items, names))

                def more() -> bool:
                    if left:
                        names[name] = left.pop(0)
                        return True
                    return False

                self._loop(more, lambda: None, body, names)
            case _:
                raise NotImplementedError(node)

    def _loop(self, test, step, body, names: dict) -> None:
        while test():
            try:
                self._run(body, names)
            except _Break:
                break
            except _Continue:
                pass
            step()

    def _switch(self, subject, cases: list, names: dict) -> None:
        fits = next((n for n, (labels, _) in enumerate(cases)
                     if any(lb is not None and self._label(lb, names) == subject for lb in labels)), None)
        if fits is None:
            fits = next((n for n, (labels, _) in enumerate(cases) if None in labels), None)
        if fits is None:
            return
        try:
            for _, body in cases[fits:]:
                for statement in body:
                    self._run(statement, names)
        except _Break:
            pass

    def _label(self, node, names: dict):
        if node[0] == "name" and node[1] not in names and node[1] not in self.fields:
            return self.host.enum(node[1])  # a bare constant of the enum that is switched on
        return self._value(node, names)

    def _value(self, node, names: dict):
        match node:
            case ("value", value):
                return value
            case ("array", items):
                return [self._value(i, names) for i in items]
            case ("name", name):
                if name in names:
                    return names[name]
                return self.fields[name] if name in self.fields else self.host.name(name)
            case ("member", owner, name):
                it = self._value(owner, names)
                return len(it) if name == "length" and isinstance(it, list) else getattr(it, name)
            case ("index", owner, at):
                return self._value(owner, names)[self._value(at, names)]
            case ("call", ("name", name), arguments):
                values = [self._value(a, names) for a in arguments]
                return self.call(name, *values) if name in self.methods else getattr(self.host, name)(*values)
            case ("call", ("member", owner, "equals"), (argument,)):
                return self._value(owner, names) == self._value(argument, names)
            case ("call", function, arguments):
                return self._value(function, names)(*(self._value(a, names) for a in arguments))
            case ("new", name, arguments):
                values = [self._value(a, names) for a in arguments]
                if name in self.methods:
                    return self._instance(*self.methods[name][1:], values)
                return self.host.new(name, values)
            case ("choose", test, then, otherwise):
                return self._value(then if self._value(test, names) else otherwise, names)
            case ("cast", kind, value):
                return self._value(value, names) if kind in ("double", "float") else int(self._value(value, names))
            case ("unary", "!", value):
                return not self._value(value, names)
            case ("unary", "-", value):
                return -self._value(value, names)
            case ("assign", operator, target, value):
                return self._assign(operator, target, self._value(value, names), names)
            case ("binary", operator, left, right):
                return self._binary(operator, left, right, names)
        raise NotImplementedError(node)

    def _binary(self, operator: str, left, right, names: dict):
        a = self._value(left, names)
        if operator == "&&":
            return bool(a) and bool(self._value(right, names))
        if operator == "||":
            return bool(a) or bool(self._value(right, names))
        if operator == "instanceof":
            return self.host.is_a(a, right[1])
        b = self._value(right, names)
        match operator:
            case "+":
                return f"{a}{b}" if isinstance(a, str) or isinstance(b, str) else a + b
            case "-":
                return a - b
            case "*":
                return a * b
            case "/":
                return a // b if isinstance(a, int) and isinstance(b, int) else a / b
            case "%":
                return a % b
            case "|":
                return a | b
            case "==":
                return a is b if a is None or b is None else a == b
            case "!=":
                return a is not b if a is None or b is None else a != b
            case "<":
                return a < b
            case ">":
                return a > b
            case "<=":
                return a <= b
            case ">=":
                return a >= b
        raise NotImplementedError(operator)

    def _assign(self, operator: str, target, value, names: dict):
        if operator != "=":
            value = self._value(target, names) + (value if operator == "+=" else -value)
        match target:
            case ("name", name) if name in names or name not in self.fields:
                names[name] = value
            case ("name", name):
                self.fields[name] = value
            case ("index", owner, at):
                self._value(owner, names)[self._value(at, names)] = value
            case ("member", ("name", "this"), name):
                setattr(names["this"], name, value)
            case _:
                raise NotImplementedError(target)
        return value

    def _instance(self, parameters: list[str], body, getters: dict, values: list):
        it = type("Instance", (), {})()
        names = {"this": it, **dict(zip(parameters, values))}
        self._run(body, names)
        it.__dict__.update({k: v for k, v in names.items() if k not in ("this", *parameters)})

        def getter(code):
            def call(*arguments):
                try:
                    self._run(code[1], {**it.__dict__, **dict(zip(code[0], arguments))})
                except _Return as result:
                    return result.value
            return call

        for name, code in getters.items():
            setattr(it, name, getter(code))
        return it


# ----------------------------------------------------------------------
# The world of one player
# ----------------------------------------------------------------------


class Race:
    """A race of the server's enum."""

    def __init__(self, number: int):
        self.number = number

    def ordinal(self) -> int:
        return self.number


RACES = {name: Race(n) for n, name in enumerate(("HUMAN", "ELF", "DARK_ELF", "ORC", "DWARF"))}


class PlayerClass:
    """A class of the server's enum."""

    def __init__(self, name: str, class_id: int, race: Race, parent: "PlayerClass | None"):
        self.name, self.class_id, self.race, self.parent = name, class_id, race, parent

    def getId(self) -> int:
        return self.class_id

    def ordinal(self) -> int:
        return self.class_id

    def level(self) -> int:
        return 0 if self.parent is None else self.parent.level() + 1

    def getRace(self) -> Race:
        return self.race


def _player_classes() -> dict[str, PlayerClass]:
    out: dict[str, PlayerClass] = {}
    for name, class_id, race, parent in re.findall(
            r"^\s+([A-Z_]+)\((\d+),.*?Race\.(HUMAN|ELF|DARK_ELF|ORC|DWARF), (\w+)\)", CLASSES.read_text(encoding="utf-8"), re.M):
        out[name] = PlayerClass(name, int(class_id), RACES[race], out.get(parent))
    return out


PLAYER_CLASSES = _player_classes()
CATEGORIES = {name: {int(i) for i in re.findall(r"<id>(\d+)</id>", ids)} for name, ids in re.findall(
    r'<category name="(\w+)">(.*?)</category>', (GAME / "data/CategoryData.xml").read_text(encoding="utf-8"), re.S)}


def npc_places() -> dict[int, tuple[int, int, int]]:
    """Where the NPCs to talk to stand (the first place of each)."""
    out: dict[int, tuple[int, int, int]] = {}
    for file in (GAME / "data/spawns").rglob("*.xml"):
        for npc, x, y, z in re.findall(r'<npc id="(3\d{4})" x="(-?\d+)" y="(-?\d+)" z="(-?\d+)"', file.read_text(encoding="utf-8")):
            out.setdefault(int(npc), (int(x), int(y), int(z)))
    return out


class Body(Anything):
    """An NPC, a monster or a servitor. ``gone``: when it leaves by itself."""

    def __init__(self, npc_id: int, place: tuple, gone: float = float("inf")):
        self.npc_id, self.place, self.gone = npc_id, place, gone
        self.alive, self.script_value, self.hp = True, 0, 1000.0

    def getId(self) -> int:
        return self.npc_id

    def isScriptValue(self, value: int) -> bool:
        return self.script_value == value

    def setScriptValue(self, value: int) -> None:
        self.script_value = value

    def getMaxHp(self) -> float:
        return 1000.0

    def getCurrentHp(self) -> float:
        return self.hp

    def isDead(self) -> bool:
        return not self.alive

    def isDecayed(self) -> bool:
        return not self.alive

    def isSpawned(self) -> bool:
        return self.alive

    def decayMe(self) -> None:
        self.alive = False

    def deleteMe(self) -> None:
        self.alive = False

    def doDie(self, killer) -> None:
        self.alive = False

    def asMonster(self) -> "Body":
        return self

    def hasMinions(self) -> bool:
        return False

    def getControlObjectId(self) -> int:
        """Of a pet: the item that called it."""
        return self.script_value

    def isSweepActive(self) -> bool:
        return False


class Variables:
    """The player's own variables, or a quest's."""

    def __init__(self):
        self.values: dict[str, object] = {}

    def getBoolean(self, name: str, default: bool = False) -> bool:
        return bool(self.values.get(name, default))

    def set(self, name: str, value) -> None:
        self.values[name] = value


class QuestState:
    """The player's state in one quest."""

    CREATED, STARTED, COMPLETED = 0, 1, 2

    def __init__(self, player: "Player", quest: "QuestWorld"):
        self.player, self.quest = player, quest
        self.state, self.vars = self.CREATED, {}

    def getState(self) -> int:
        return self.state

    def isStarted(self) -> bool:
        return self.state == self.STARTED

    def getPlayer(self) -> "Player":
        return self.player

    def getCond(self) -> int:
        return self.getInt("cond")

    def isCond(self, cond: int) -> bool:
        return self.getCond() == cond

    def setCond(self, cond: int, sound: bool = False) -> None:
        if self.isStarted():
            self.vars["cond"] = str(cond)

    def getInt(self, name: str) -> int:
        return int(self.vars.get(name, 0))

    def get(self, name: str):
        return self.vars.get(name)

    def set(self, name: str, value) -> None:
        self.vars[name] = str(value)

    def unset(self, name: str) -> None:
        self.vars.pop(name, None)

    def addNotifyOfDeath(self, *who) -> None:
        pass

    def startQuest(self) -> None:
        self.state = self.STARTED
        self.vars["cond"] = "1"

    def exitQuest(self, repeatable: bool, sound: bool = False) -> None:
        for item in self.quest.items:
            self.player.bag.pop(item, None)
        self.state, self.vars = self.CREATED if repeatable else self.COMPLETED, {}


class Item:
    """An item of the bag; its kind is its object id as well."""

    def __init__(self, item_id: int, enchant: int):
        self.item_id, self.enchant = item_id, enchant

    def getObjectId(self) -> int:
        return self.item_id

    def getEnchantLevel(self) -> int:
        return self.enchant


class Player(Anything):
    """The player: class, level, bag and the weapon in hand."""

    def __init__(self, class_id: int, level: int, bag: dict[int, int]):
        self.player_class = next(c for c in PLAYER_CLASSES.values() if c.class_id == class_id)
        self.level, self.bag, self.weapon = level, dict(bag), 0
        self.variables, self.summon = Variables(), None
        #: item id -> its enchantment
        self.enchants: dict[int, int] = {}
        self.place = (0, 0, 0)

    def getPlayerClass(self) -> PlayerClass:
        return self.player_class

    def getRace(self) -> Race:
        return self.player_class.race

    def setPlayerClass(self, class_id: int) -> None:
        self.player_class = next(c for c in PLAYER_CLASSES.values() if c.class_id == class_id)

    def isInCategory(self, category: str) -> bool:
        return self.player_class.class_id in CATEGORIES[category]

    def getLevel(self) -> int:
        return self.level

    def getVariables(self) -> Variables:
        return self.variables

    def isSubClassActive(self) -> bool:
        return False

    def getSummon(self):
        return self.summon

    def getInventory(self) -> "Player":
        return self

    def getItemByItemId(self, item: int) -> Item | None:
        return Item(item, self.enchants.get(item, 0)) if self.bag.get(item) else None

    def getPaperdollItemId(self, slot: int) -> int:
        return self.weapon if self.bag.get(self.weapon) else 0

    def getQuestState(self, name: str) -> QuestState | None:
        return self.states.get(name)

    states: dict[str, QuestState]


class World:
    """What the quests share: the player, the monsters and NPCs the scripts put there, the clock."""

    def __init__(self, player: Player, rng: random.Random):
        self.player, self.rng = player, rng
        player.states = {}
        self.now = 0.0
        self.bodies: list[Body] = []
        self.timers: list[tuple[float, "QuestWorld", str, Body | None]] = []

    def pass_time(self, seconds: float) -> None:
        end = self.now + seconds
        while self.timers and (due := min(self.timers, key=lambda t: t[0]))[0] <= end:
            self.timers.remove(due)
            self.now = due[0]
            due[1].script.call("onEvent", due[2], due[3], self.player)
        self.now = end
        self.bodies = [b for b in self.bodies if b.alive and b.gone > self.now]

    def find(self, npc_id: int, within: float = 2500.0) -> Body | None:
        x, y, _ = self.player.place
        return next((b for b in self.bodies if b.npc_id == npc_id and b.alive and b.gone > self.now
                     and abs(b.place[0] - x) + abs(b.place[1] - y) < within), None)


class QuestWorld:
    """A quest script with the helpers of the server's ``Quest`` class around it."""

    def __init__(self, path: Path, world: World):
        self.world, self.player = world, world.player
        self.id, self.title, self.name_ = 0, "", path.stem
        self.items: list[int] = []
        self.start_npcs: list[int] = []
        self.talk_npcs: list[int] = []
        self.kill_npcs: list[int] = []
        self.attack_npcs: list[int] = []
        self.script = Script(path, self)
        self.pages = path.parent
        #: the NPCs and monsters that only the script itself brings into the world
        self.brought = {self.script.fields.get(n, 0) or int(n) for n in re.findall(
            r"addSpawn\((\w+),", self.script.source) if n in self.script.fields or n.isdigit()}
        self.brought |= {self.script.fields[n] for n in re.findall(r"checkSpawn\(([A-Z]\w+),", self.script.source)}

    # -- what the test asks -----------------------------------------------------------------------------------------

    def row(self) -> dict:
        """The quest as the knowledge service gives it."""
        return {"id": self.id, "name": self.title, "script": self.name_, "source": self.script.source,
                "start_npcs": self.start_npcs, "talk_npcs": self.talk_npcs, "kill_npcs": self.kill_npcs,
                "quest_items": self.items, "min_level": 35, "repeatable": False}

    @property
    def state(self) -> QuestState | None:
        return self.player.states.get(self.name_)

    def talk(self, npc: Body) -> str | None:
        """The html of the quest's page of ``npc``."""
        return self._page(self.script.call("onTalk", npc, self.player))

    def event(self, event: str, npc: Body) -> str | None:
        return self._page(self.script.call("onEvent", event, npc, self.player))

    def _page(self, answer: str | None) -> str | None:
        if answer and re.search(r"\.html?$", answer):
            return (self.pages / answer).read_text(encoding="utf-8")
        return answer or None

    def attacked(self, npc: Body, by_servitor: bool = False) -> None:
        if npc.npc_id in self.attack_npcs:
            npc.hp -= 10.0  # the server tells the script on another thread: mostly after the blow
            self.script.call("onAttack", npc, self.player, 10, by_servitor)

    def killed(self, npc: Body, by_servitor: bool = False) -> None:
        npc.alive = False
        if npc.npc_id in self.kill_npcs:
            self.script.call("onKill", npc, self.player, by_servitor)

    # -- names of the server's classes ------------------------------------------------------------------------------

    def name(self, name: str):
        match name:
            case "PlayerClass":
                return type("Classes", (), PLAYER_CLASSES)
            case "Race":
                return type("Races", (), RACES)
            case "CategoryType":
                return type("Categories", (), {c: c for c in CATEGORIES})
            case "State":
                return QuestState
            case "WeaponType":
                return type("WeaponTypes", (), {"FIST": "FIST", "DUALFIST": "DUALFIST"})
            case "Inventory":
                return type("Inventory", (), {"PAPERDOLL_RHAND": 7})
            case "World":
                return type("Visible", (), {"getInstance": lambda: type("Visible", (), {
                    "getVisibleObjects": lambda player, kind: list(self.world.bodies)})})
            case "String":
                return type("String", (), {"valueOf": str, "join": lambda by, parts: by.join(parts)})
            case "Arrays":
                return type("Arrays", (), {"copyOf": lambda items, count: items[:count]})
            case "Math":
                return type("Math", (), {"pow": pow})
            case "StringUtil":
                return type("StringUtil", (), {"isNumeric": str.isdigit})
            case "Integer":
                return type("Integer", (), {"parseInt": int})
            case "ArraysUtil":
                return type("ArraysUtil", (), {"contains": lambda items, item: item in items})
        if name[0].isupper():
            return Anything()
        raise NameError(name)

    def enum(self, name: str):
        return PLAYER_CLASSES.get(name, name)

    def new(self, name: str, values: list):
        if name.endswith("Map"):
            return _Map()
        return Anything()

    def is_a(self, it, name: str) -> bool:
        return isinstance(it, Body)

    # -- the helpers of Quest ---------------------------------------------------------------------------------------

    def super(self, quest_id: int, title: str) -> None:
        self.id, self.title = quest_id, title

    def registerQuestItems(self, *items: int) -> None:
        self.items += items

    def addStartNpc(self, *npcs) -> None:
        self.start_npcs += self._each(npcs)

    def addTalkId(self, *npcs) -> None:
        self.talk_npcs += self._each(npcs)

    def addKillId(self, *npcs: int) -> None:
        self.kill_npcs += self._each(npcs)

    def addAttackId(self, *npcs: int) -> None:
        self.attack_npcs += npcs

    def getName(self) -> str:
        return self.name_

    def getQuestState(self, player: Player, create: bool) -> QuestState | None:
        if create and self.name_ not in player.states:
            player.states[self.name_] = QuestState(player, self)
        return player.states.get(self.name_)

    def getNoQuestMsg(self, player: Player) -> str:
        return "<html><body>You are either not on a quest that involves this NPC.</body></html>"

    def getAlreadyCompletedMsg(self, player: Player) -> str:
        return "<html><body>This quest has already been completed.</body></html>"

    @staticmethod
    def _each(items: tuple) -> list[int]:
        """Items named one by one or as an array."""
        return items[0] if items and isinstance(items[0], list) else list(items)

    def getQuestItemsCount(self, player: Player, *items) -> int:
        return sum(player.bag.get(i, 0) for i in self._each(items))

    def hasQuestItems(self, player: Player, *items) -> bool:
        return all(player.bag.get(i, 0) for i in self._each(items))

    def hasAtLeastOneQuestItem(self, player: Player, *items) -> bool:
        return any(player.bag.get(i, 0) for i in self._each(items))

    def giveItems(self, player: Player, item: int, count: int, enchant: int = 0) -> None:
        if isinstance(count, int) and count > 0:
            player.bag[item] = player.bag.get(item, 0) + count
            player.enchants[item] = enchant

    rewardItems = giveItems

    def giveAdena(self, player: Player, count: int, multiplied: bool) -> None:
        self.giveItems(player, 57, count)

    def takeItems(self, player: Player, item: int, count, *more: int) -> None:
        if isinstance(count, list) or more or item < 0:  # the other order: how many, of which items
            for one in self._each((count, *more)):
                self.takeItems(player, one, item)
            return
        left = 0 if count < 0 else max(player.bag.get(item, 0) - count, 0)
        if left:
            player.bag[item] = left
        else:
            player.bag.pop(item, None)

    def giveItemRandomly(self, player: Player, npc, item: int, count: int, limit: int, chance: float, sound: bool) -> bool:
        have = player.bag.get(item, 0)
        if have < limit and self.world.rng.random() < chance:
            self.giveItems(player, item, min(count, limit - have))
        return player.bag.get(item, 0) >= limit

    def getRandom(self, *bounds: int) -> int:
        return self.world.rng.randrange(bounds[0]) if len(bounds) == 1 else self.world.rng.randint(*bounds)

    def getRandomBoolean(self) -> bool:
        return self.world.rng.random() < 0.5

    def addSpawn(self, npc_id: int, *where) -> Body:
        """``x, y, z, heading, random, despawn`` or ``beside whom, random, despawn``."""
        if isinstance(where[0], int):
            place, rest = where[:3], where[4:]
        else:
            place, rest = where[0].place, where[1:]
        despawn = next((w for w in reversed(rest) if not isinstance(w, bool)), 0)
        body = Body(npc_id, place, self.world.now + despawn / 1000.0 if despawn else float("inf"))
        self.world.bodies.append(body)
        return body

    def startQuestTimer(self, name: str, delay: int, npc, player, repeat: bool = False) -> None:
        self.world.timers.append((self.world.now + delay / 1000.0, self, name, npc))

    def cancelQuestTimer(self, name: str, npc, player) -> None:
        self.world.timers = [t for t in self.world.timers if (t[1], t[2]) != (self, name)]

    def _nothing(self, *args) -> None:
        """Sounds, radar marks, experience: nothing the way through a quest depends on."""

    playSound = addExpAndSp = addRadar = removeRadar = addNotifyQuestOfDeath = _nothing

    def __getattr__(self, name: str):
        if name == "DF_REWARD_39" or name.startswith("DF_REWARD"):
            return _Map()
        raise AttributeError(f"{name}: not known to the test's quest world")


class _Map(dict):
    """``java.util.Map``."""

    def put(self, key, value) -> None:
        self[key] = value

    def keySet(self) -> list:
        return list(self)

    def containsKey(self, key) -> bool:
        return key in self

    def remove(self, key) -> None:
        self.pop(key, None)
