"""
Who a chat line is for and what kind of line it is, by rules (no language model): a whisper or the character's name is
for the character, a party line for the whole party, the open channels for everyone around. Frequent requests
("йди за мною", "сідай", "пул", "дай шоти", ...) become an :class:`Intent` here already, in Ukrainian Cyrillic and in
the Latin letters a player without a Cyrillic keyboard types ("idy za mnoju", "sidaj").

The lines are matched on a *skeleton*: Cyrillic written in Latin letters, lower case, the many spellings of one sound
made one (``ju``/``yu``/``iu`` -> ``u``, ``y``/``j`` -> ``i``, ``ch`` -> ``c``, ...), doubled letters single.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from ..mind.chat import latin

#: kinds of lines
COMMAND, QUESTION, SMALLTALK, TRADE, PARTY_SEARCH, GREETING, FAREWELL, THANKS, YES, NO, INSULT = (
    "command", "question", "smalltalk", "trade", "party_search", "greeting", "farewell", "thanks", "yes", "no", "insult")
#: somebody of the party tells how it is with it: nothing is asked, but it matters what we do next
TELLING = "telling"
#: whom a line is for
ME, PARTY, ALL, NOBODY = "me", "party", "all", "none"


def skeleton(text: str) -> str:
    """The text reduced for matching: Latin, lower case, one spelling per sound, single letters, single spaces."""
    s = latin(text).lower().replace("'", "").replace("`", "").replace("’", "")
    for a, b in (("shch", "sh"), ("sch", "sh"), ("kh", "h"), ("zh", "z"), ("ch", "c"), ("ts", "c"),
                 ("ju", "u"), ("yu", "u"), ("iu", "u"), ("ja", "a"), ("ya", "a"), ("ia", "a"),
                 ("je", "e"), ("ye", "e"), ("ji", "i"), ("yi", "i"), ("y", "i"), ("j", "i"), ("w", "v")):
        s = s.replace(a, b)
    s = re.sub(r"([a-z])\1+", r"\1", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9?!+\- ]", " ", s)).strip()


@dataclass
class Intent:
    """A request the character can act on: ``name`` and its arguments."""

    name: str
    args: dict = field(default_factory=dict)


@dataclass
class Routed:
    """One chat line, routed."""

    speaker: str
    channel: str
    text: str
    to: str  # ME, PARTY, ALL or NOBODY
    kind: str
    intent: Intent | None = None
    own: bool = False


#: "that is all for today": a goodbye before "all" and "today" can mean anything else
DONE_FOR_TODAY = r"\b(na s\w*hodni (vs[eo]|dosit|hvatit)|vs[eo] na s\w*hodni|dosit na s\w*hodni|ide?u spati|pidu spati)\b"
#: what a member tells of itself: name -> patterns on the skeleton (no question; the first that matches wins)
TELLINGS: list[tuple[str, tuple[str, ...]]] = [
    ("afk", (r"\bafk\b", r"\bvid(ii|i)?du na\b.*\b(hv\w*|sek\w*)", r"\bzaraz povernus\w*", r"\b(brb|minutu|hvilinku)$")),
    ("low_mana", (r"\b(nema\w*|malo|ne ?dosta\w*|ne vistaca\w*|ne hvata\w*|zakincil\w*|bez|nul)\b.*\b(man[aiu]?|mp)\b",
                  r"\b(man[aiu]|mp)\b.*\b(nema\w*|malo|zakinc\w*|nul\w*|vse|skincil\w*)\b", r"^om$")),
    ("rests", (r"^(ia |a )?(sidau|siv|sila|vidpocivau|na rehen\w*|na manu)\b(?!.*\b(vedi|bi|bite)\b)",)),
    ("back", (r"^(vse )?(ia |a )?(vse )?(povernuvs\w*|povernulas\w*|tut|v strou|bek|back|re)( vzhe| uze| vze)?$",)),
    ("ready", (r"^(ia |a )?(vzhe |vze |uze |vse )?(hotov\w*|gotov\w*|redi|ready|rdi|full|fulka?|ful mp|polnii?)( vzhe| vze| vse)?$",
               r"^(ia |a )vse$")),
    ("gave", (r"\b(vidav|vidala|peredav|peredala)\b",)),
    ("place", (r"^(os|ocia|tut|onde|cia)\b.*\bkimnat\w*$",)),
]

#: the requests: intent -> patterns on the skeleton (the first that matches wins, in this order)
INTENTS: list[tuple[str, tuple[str, ...]]] = [
    ("leave", (r"\b(vi(h|i)od\w*|vii?di|livai)\b.* pati", r"\bleave\b")),
    ("invite", (r"\b(kin|dai|davai|pri?mi)\w* (v )?(inv|invait|pati)\w*", r"\binv(ite|ai?t)?\b", r"\bpri?mi v pati")),
    ("follow", (r"\b(i?di|idit|idem|hodi|hodit|go|davai|bizi)\w* za mn", r"^za mn(o|ou|oi)\b", r"\bfollow\b")),
    # "реген та баф", "ребаф": all of us together, sit, the buffs come
    ("gather", (r"\b(rehen\w*|vidpocin\w*|sidai\w*|sidaem\w*)\b.*\b(re)?baf\w*$", r"\b(re)?baf\w*\b.*\brehen\w*",
                r"\bdo mene\b.*\b(re)?baf\w*", r"\bdo mene\b.*\b(sidai\w*|sidaem\w*|rehen\w*)")),
    ("come", (r"\b(hodi|i?di|pidi|bizi|davai|go)\w* (su?d|do mene)", r"^sud[ia]\b", r"\bcome( here)?\b",
              r"^(vsi )?do mene\b", r"\b(pidhod|pidii?d|pidtah|vii?d|idit|idem)\w* (vsi )?do mene\b")),
    ("give_shots", (r"\b(dai|kin|podili|skin)\w*\b.*\b(shot\w*|soulshot\w*|s|sotiv|soti)\b", r"^s (pls|plz|please)\b")),
    ("buff", (r"\b(re)?(bafni|bafai|bafi|buf|baf|bafani|bafaite|bafnit)\b",)),
    ("heal", (r"\b(hil|hilni|hilai|heal|likui|polikui)\b",)),
    # "ходімо глибше?", "го далі", "пішли в наступну кімнату", "go deeper": on to the next room (a question too)
    ("deeper", (r"\b(hodim\w*|p?idem\w*|pishli|ho|go|davai\w*|i?dit\w*|bizim\w*)\b.*\b(hlib\w*|dali|dalse|nastupn\w*"
                r"|deper|next)\b",)),
    # "до катакомб", "на спот": to the hunting place with the party, which is following the one who asks
    ("follow", (r"\b(bizit\w*|bizim\w*|bihom|bezit\w*|bizi|i?dit\w*|idem\w*|hodim\w*|go|davai\w*)\b.*\b(u|v|do|na) "
                r"(kat\w*|spot\w*|kimnat\w*|lokac\w*)",)),
    # an order, not "телепорта немає" or "нащо вам у місто?"
    ("to_town", (r"\b(v|u|do) (misto|gorod|town)\b", r"\bsoe\b", r"\b(to town|portani\w*|portui\w*)\b")),
    ("pull", (r"\b(pul|pull|tagni|tahni|tani|beri|vedi|vedit)\b",
              # "бийте мобів": the party is where it is to fight
              r"(?<!ne )\b(bi|bii|bite|bemo)\b.* mob\w*", r"^bite\b", r"\bmozete (biti|pocinati)\b")),
    # "будемо у цій кімнаті", "качаємось тут": where, and to fight there
    ("stay", (
              r"(?<!ne )\b(budemo|kacaemo?s?|farmimo?|zalishaemos|zalishaemosa)\b.*\b(tut|cii?|kimnat\w*)\b",
              r"(?<!ne )\b(zaimaemo?|trimaemo?|staemo|stoimo|budemo)\b.* (cu|ci|cii) kimnat\w*", r"\b(cu|ci|cii) kimnat\w* (budemo|zaimaemo?|trimaemo?|staemo)\b",
              r"\btut (budemo|staemo|zalishaemos\w*)\b", r"\bstaemo tut\b")),
    ("assist", (r"\b(bi|bei|atakui\w*|asist|bemo)\b",)),
    ("sit", (r"\b(sidai|sidaite|sadi|sit|rest|vidpocin\w*|sidaemo?|siadmo|sadmo)\b", r"^(vsi )?na rehen\b",)),
    ("stand", (r"\b(vstavai\w*|vstan\w*|vstaem\w*|stand)\b",)),
    ("wait", (r"^(stop|sti|stoi|stite|cekai|cekaite|pocekai\w*|zacekai\w*|zdi|wait|tormozi)\b", r"\b(cekai\w*|pocekai\w*|wait)\b",
              r"\bstop\b")),
]
#: "який баф спав?", "чого не вистачає з бафів?": the support asks what to give, it does not call for a round
WHICH_BUFF = (r"\b(aki\w*|aka|aku|ake|akoho|akih|sho za|coho)\b.*\b(re)?baf(?!n)\w*",
              r"\b(re)?baf(?!n)\w*\b.*\b(aki\w*|akoho|akih)\b.*\?")
#: "у тебе є баф", "баф ще висить": what is on us; with a question mark a support's question, another's request
HAS_BUFF = (r"\b(tebe|vas|maesh|maes|maete)\b.*\bbaf\w*", r"\bbaf\w* (use |vze |she |sce |se )*(e|visit\w*)\b",
            r"\b(e|visit\w*) (use |vze |she |sce |se )*baf\w*")
#: "випий банку на хасту": the verb of drinking, then what for (the first that matches); a potion without a "for" is a
#: haste one when the line names a bottle ("банку", "пляшку"), else the character asks which
DRINK = r"\b(vipi\w*|pi|pii|uzni|uzai|hilni|bahni|drink|ipii)\b"
DRINK_WHAT: list[tuple[str, str]] = [
    ("haste", r"\b(hast\w*|haste|shvid\w*|svid\w*|atak\w*|aspd|spid|speed|alacr\w*|swift)\b"),
    ("heal", r"\b(hil(k|ok|c)\w*|hp|zdorov\w*|lik\w*)\b"),
    ("mana", r"\b(man\w*|mp)\b"),
]
BOTTLE = r"\b(bank\w*|butil\w*|plash\w*|plas\w*|zila|pot\w*|bot\w*)\b"
#: imperatives the rules do not know as a request: the character asks again instead of a "ну" or a "хз"
REQUEST_VERBS = (r"\b(zrobi|kupi|prodai|podivis\w*|hlan\w*|glan\w*|skazi|napisi|perevir\w*|vikoristai|uzni|dopomozi"
                 r"|tri?mai\w*|vizmi|vozmi|kinu?|pobi|daviz|pocisti|zberi|pidberi|lutai|perezai\w*|stavai)\b")
#: a line about a request that asks why, or denies it, rather than asking it
NOT_AN_ORDER = r"\b(nasho|navisho|nawiso|comu|zacem|zachem|ne treba|ne nado|ne idit\w*|why)\b"
#: the other kinds: kind -> patterns
KINDS: list[tuple[str, tuple[str, ...]]] = [
    (INSULT, (r"\b(durak|durni|idiot|nub|nob|loh|lox|debil|tupi[ia]?|suk[ai]|nahui|bidlo|kretin|dibil)\b", r"\bpishov\s+(ti\s+)?(na\s*)?(hui|xui|nahui|nah)\b")),
    (TRADE, (r"^(wts|wtb|wtt)\b", r"\bhto\b.{0,30}\bs?kraft|\bs?krafcu\b|\bkraftera?\b.* na\b|^kraft\b", r"\bskup(au|ovuu?)\b", r"\b(prodam|prodau|kuplu|kupl|obmin)\w*",
             r"\bmin(au|aem)\b.*\b(sa|sc|soul\w*|krist\w*|dush\w*)\b")),
    (PARTY_SEARCH, (r"\b(lfp|lfm|lf\d|lfg)\b", r"\b(shukau|shukaem|ishu|shuka) (pati|hil\w*|tank\w*|dd|spoil\w*)\b", r"\bv pati\?", r"^pati ?\??( ?i?e)?\??$", r"\bi?e pati\b")),
    (GREETING, (r"^(privit|privet|pri|hi|helo|hai|hei|zdorov\w*|dobri (den|vecir|ranok)|ku|q|salut|vitau)\b",)),
    (FAREWELL, (r"^(vsim |usim )?(b|bai|bye|buvai|bivai|poka|do zustr\w*|pa|gn|dobranic\w*|bvai|ciao)\b", r"\b(viho[dz]u|ide spati)\b")),
    (THANKS, (r"\b(daku|dakui|spasibi|spasibo|thx|thanks|tnx|sps|merci|dzenkui)\b",)),
    (YES, (r"^(ia |a )?(bacu|zrozumi\w*|ponav|panal|asno)[!. ]*$", r"^(tak|ok|oki|okei|da|ag[ao]|\+|go|davai|ugu|zgoden|zgodna|iep|yes|es|ladno)[!. ]*$",)),
    (NO, (r"^(ni|ne|no|nope|-|nea|ne treba)[!. ]*$",)),
]
#: trade lines by their English marks, matched before the skeleton (which spells "wts" as "vc")
RAW_TRADE = r"^\s*(wts|wtb|wtt|selling|buying)\b|\b(wts|wtb)\b"
#: questions: a question mark or a question word first
QUESTION_WORDS = r"^(de|kudi|hto|sho|so|ak|iak|comu|nasho|koli|skilki|ci|where|what|how|why|when|who)\b"


#: the forms of "to buff" a request takes, on the skeleton ("баффни", "підбафуй", "бафніть", "бафнеш", "бафнути")
_VERB = r"(re|pid|za|po)?baf(n?i|nite?|ani|anite?|n?a?ite?|n?ai|ui|uite?)"
_WOULD = r"(re|pid|za|po)?baf(ne|nesh|nete|nut|nuti|ati|iti|it|aesh|aete|uesh|ue|ae)"
_NOUN = r"(re)?baf(i|u|a|iv|ik|ika|iki|ikiv|cik|cika|ciki)?"
_PLEASE = r"(pls|plz|plis|pliz|please|pliz|bud laska|pozaluista|pz|pzh)"
#: a line of somebody who wants buffs, on the skeleton
ASKS_BUFF = (
    rf"\b{_VERB}\b",
    rf"\b(hto|htos|htoc|mozesh|mozete|mozet|zmozesh|zmozete|mozna|mozhe|moze|mozhesh|mozhete|mozhna|proshu|dasi|dasish)\b.*\b({_WOULD}|{_NOUN})\b",
    rf"\b(re|pid)?baf(nesh|nete)\b.*\?", rf"\b{_WOULD} (hto|htos)\b",
    rf"\b(dai|daite|dasi|daste|kin|kinte|nakin|nakinte|potriben|potribni|treba|hocu|need)\b.*\b{_NOUN}\b",
    rf"\b(e|ie|mae|maesh|maete)\b.*\b{_NOUN}\b.*\?",
    rf"\b{_NOUN}\b.*\b{_PLEASE}\b", rf"\b{_PLEASE}\b.*\b{_NOUN}\b",
    rf"^([a-z0-9]+ )?{_NOUN}\b ?(me|mene|meni)?\W*$", r"\bbaf me\b")
#: ... and of somebody who offers them, thanks for them, goes for them or tells about them
TELLS_BUFF = (rf"\b(komu|hoce|hocesh|hocete|daku|dakui|dakuu|spasibi|spasibo|daks|za|sam|sama) .*\b({_NOUN}|{_WOULD}|{_VERB})\b",
              rf"\b(treba|potriben|potribni)\b.*\b{_NOUN}\b.*\?",
              rf"\b(idu|idemo|idem|ide|poidu|cekau|cekaemo|lovi|trimai|bez|nema|ne)\b.*\b({_NOUN}|bafnut|bafnuti)\b",
              rf"\b(ia|a) .*\b{_NOUN}\b.*\b(dam|dau|kinu)\b")
#: what a slip of the keys may have been meant for
MEANT = ("bafni", "bafnit", "bafnite", "bafnuti", "bafnesh", "rebaf")


def _slip(word: str) -> str:
    """The word, or the request for a buff it misses by one key: "блафні", "бфани", "бавни"."""
    if word in MEANT or len(word) < 4 or not re.search(r"[fvp]", word) or word[0] not in "br":
        return word
    for meant in MEANT:
        a, b = (word, meant) if len(word) >= len(meant) else (meant, word)
        if len(a) == len(b) + 1 and "f" in word and any(a[:i] + a[i + 1:] == b for i in range(len(a))):
            return meant
        if len(a) == len(b) and ("f" in word and any(
                a[:i] + a[i + 1] + a[i] + a[i + 2:] == b for i in range(len(a) - 1)) or re.sub("[vp]", "f", word) == meant):
            return meant
    return word


@lru_cache(maxsize=512)  # three hundred hear the same line
def asks_buff(text: str) -> bool:
    """Whether the line asks for buffs, also with a slip of the keys in it or as a question ("хтось бафне?")."""
    for sentence in re.findall(r"[^.!;?]+\??", text):
        words = re.findall(r"[a-z0-9]+|\?", skeleton(sentence))
        s = " ".join(_slip("baf" + w[3:] if w.startswith("buf") else w) for w in words)
        if any(re.search(p, s) for p in ASKS_BUFF) and not any(re.search(p, s) for p in TELLS_BUFF):
            return True
    return False


#: a recommendation, on the skeleton: "рек", "реки", "рекомендацію", "rec"; what one does to give it
_REC = r"re[kc](i|a|u|iv|om\w*)?"
_GIVE_REC = r"(re[kc]n(i|ite?|e|esh|ete|ut|uti)|rekomendui(te)?|recomend)"
#: a line of somebody who wants a recommendation ...
ASKS_REC = (rf"\b{_GIVE_REC}\b( me\w*)?( {_PLEASE})?\W*$", rf"\b{_GIVE_REC} (me|mene|meni)\b", rf"\b(hto|htos|mozesh|mozete|mozet|mozna) .*{_GIVE_REC}\b",
            rf"\b(dai|daite|dasi|daste|kin|kinte|kinu?t|kinesh|dasish|postav|postavte|proshu|treba|hocu|need|give)\b.*\b{_REC}\b",
            rf"\b{_REC}\b.*\b(dasi|dasish|daste|kinesh|kin)\b",
            rf"^([a-z0-9]+ )?{_REC}( me| mene| meni)? {_PLEASE}\W*$", rf"^([a-z0-9]+ )?{_PLEASE} {_REC}\W*$")
#: ... who offers one for one ...
SWAPS_REC = (rf"\b{_REC} (za|na|for|4) {_REC}\b", rf"\b(vza[ie]mn\w*|obmin\w*|sv[ao]p)\b.*\b{_REC}\b", r"\brek4rek\b|\brec4rec\b")
#: ... and of one who gave, has, thanks or recommends a place
TELLS_REC = (rf"\b(daku|dakui|dakuu|daks|dak|spasibi|spasibo|thx|ty|lovi|trimai|dav|dala|kinuv|kinula|nema|bez|komu|sam|sama)\b.*\b({_REC}|{_GIVE_REC})\b",
             rf"\b{_REC}\b.*\b(dav|dala|kinuv|kinula|tobi|nema|zakinc\w*|skincil\w*)\b", r"\bne re[kc]")


@lru_cache(maxsize=512)
def asks_recommend(text: str) -> str:
    """``ask`` ("рекніть плз"), ``exchange`` ("рек за рек") or ``""``: the line asks for no recommendation."""
    s = skeleton(text)
    if "re" not in s or any(re.search(p, s) for p in TELLS_REC):
        return ""
    if any(re.search(p, s) for p in SWAPS_REC):
        return "exchange"
    return "ask" if any(re.search(p, s) for p in ASKS_REC) else ""


def called(text: str, me: str, others: set[str]) -> str | None:
    """Which of these players the line names (whole, or by its first letters); ``None``: nobody."""
    words = set(re.findall(r"[a-z0-9]+", skeleton(text)))
    names = {name: skeleton(name) for name in (me, *sorted(others - {me})) if name}
    whole = next((name for name, low in names.items() if low in words), None)
    return whole or next((name for name, low in names.items()
                          if any(len(w) >= 4 and low.startswith(w) for w in words)), None)


class ChatRouter:
    """Routes the chat lines of one character: its own name, its party (names) and its friends (names)."""

    def __init__(self, me: str, party: set[str] | None = None, friends: set[str] | None = None):
        self.me = me
        self.party = set(party or ())
        self.friends = set(friends or ())

    def names(self, text: str) -> set[str]:
        """The party members, friends and the character itself named in the line (by the name or its first letters)."""
        words = set(re.findall(r"[a-z0-9]+", skeleton(text)))
        out = set()
        for name in {self.me, *self.party, *self.friends}:
            low = skeleton(name)
            if low and any(w == low or len(w) >= 4 and low.startswith(w) for w in words):
                out.add(name)
        return out

    def route(self, event: dict) -> Routed:
        """A ``chat`` event of the port, routed."""
        speaker, channel, text = str(event.get("name", "")), str(event.get("channel", "")), str(event.get("text", ""))
        own = bool(event.get("own")) or speaker == self.me
        named = self.names(text) - {speaker}
        if own or channel == "announce" or not speaker:
            to = NOBODY
        elif channel == "whisper" or self.me in named:
            to = ME
        elif named:
            to = NOBODY  # a line for someone else
        elif channel in ("party", "clan", "alliance") or channel == "all" and speaker in self.party:
            to = PARTY  # a member that types in the open chat means us as well
        elif channel in ("all", "shout", "trade", "hero"):
            to = ALL
        else:
            to = NOBODY
        kind, intent = classify(text)
        return Routed(speaker, channel, text, to, kind, intent, own)


def intent_of(text: str) -> Intent | None:
    """The request in the line, if it is one of the frequent ones."""
    s = skeleton(text)
    drink = drink_of(s)
    if drink is not None:
        return drink
    for name, patterns in INTENTS:
        if any(re.search(p, s) for p in patterns):
            if name == "to_town" and re.search(NOT_AN_ORDER, s):
                return None  # "а вам нащо у місто?": asks why, does not send
            return Intent(name, {"buff": True} if name == "gather" and re.search(r"\b(re)?baf", s) else {})
    return None


def drink_of(s: str) -> Intent | None:
    """``drink`` with ``what`` (haste / heal / mana, ``""`` when not said) when the skeleton asks to drink a potion."""
    if not re.search(DRINK, s):
        return None
    what = next((w for w, p in DRINK_WHAT if re.search(p, s)), "")
    if not what and not re.search(BOTTLE, s):
        return None  # "пий" alone is no potion
    return Intent("drink", {"what": what})


def asks_something(text: str) -> bool:
    """A request in a form the rules do not know (an imperative): to be asked again, not shrugged off."""
    return bool(re.search(REQUEST_VERBS, skeleton(text)))


def classify(text: str) -> tuple[str, Intent | None]:
    """The kind of the line, and its request when it is a command."""
    s = skeleton(text)
    if re.search(RAW_TRADE, text.lower()):
        return TRADE, None
    if "?" not in text:
        if re.search(DONE_FOR_TODAY, s):
            return FAREWELL, None
        told = next((name for name, patterns in TELLINGS if any(re.search(p, s) for p in patterns)), None)
        asked = intent_of(text) if told is not None else None
        if told is not None and (asked is None or asked.name in ("buff", "heal")):  # "мало мп, сідаємо" asks
            return TELLING, Intent(told)
    for kind in (INSULT, TRADE, PARTY_SEARCH):
        if any(re.search(p, s) for p in dict(KINDS)[kind]):
            return kind, None
    if any(re.search(p, s) for p in WHICH_BUFF + (() if "?" in text else HAS_BUFF)):
        return QUESTION, Intent("which_buff")
    intent = intent_of(text)
    if intent is not None:
        return COMMAND, intent
    if asks_buff(text):
        return COMMAND, Intent("buff")
    if asks_something(text):
        return COMMAND, Intent("unknown")  # a request the rules do not know: asked again, not "ну" / "хз"
    if "?" in text or re.search(QUESTION_WORDS, s) and len(s.split()) > 1:
        return QUESTION, None
    for kind, patterns in KINDS:
        if kind not in (INSULT, TRADE, PARTY_SEARCH) and any(re.search(p, s) for p in patterns):
            return kind, None
    return SMALLTALK, None
