"""
The quests of the second class change (``Q00211`` - ``Q00233``): for each a plan, a function from its state (the cond
and what is in the bag) to the next thing to do, taken from the quest scripts, as those of the first classes in
:mod:`.profession`. ``tests/test_second_quests.py`` plays every plan through the scripts themselves.

A hunt goes on until the plan says something else: ``count`` of ``item`` are there, or without an ``item`` (0) the cond
moved on.

Three of the quests keep a part of their state in variables the client never sees (229, 230, 231): there the plan reads
it off the items, and where those do not tell, it asks both NPCs in question (:class:`Tour`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .profession import Has, Hunt, Talk


@dataclass(frozen=True)
class LastBlow(Hunt):
    """
    A hunt in which the kill of ``marked`` counts only with ``weapon`` in hand. These weapons hit like a newbie's, so
    the character fights with its own and changes for the end of the fight.
    """

    marked: tuple[int, ...] = ()


@dataclass(frozen=True)
class Meet:
    """Talk to an NPC that stands there for a few minutes only; when it is not in sight, ``by`` makes it appear."""

    npc_id: int
    by: "Talk | Hunt"
    prefer: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ambush:
    """
    Talk to ``npc_id``: that makes ``monsters`` appear at ``spot`` (none: around the character) for a few minutes. They
    are fought until the quest moves on: its cond, or an item of it. ``flees``: they run off at once and are soon gone.
    """

    npc_id: int
    monsters: tuple[int, ...]
    spot: tuple[int, int, int] = ()
    prefer: tuple[str, ...] = ()
    weapon: int = 0
    flees: bool = False


@dataclass(frozen=True)
class Craft:
    """Make ``count`` of ``product`` by the recipe that ``scroll`` teaches (the quest gives it)."""

    product: int
    count: int
    scroll: int


@dataclass(frozen=True)
class Tour:
    """Talk to one after the other: which of them has something to say only the server knows."""

    npc_ids: tuple[int, ...]


@dataclass(frozen=True)
class Duel:
    """
    The servitor alone against ``monster``, begun at the monster's full HP; one blow of the character loses it.
    ``won``: the crystal of the victory; ``under_way``: a duel begun before, lost or broken off: ``npc_id`` gives a new
    start for a lost one.
    """

    npc_id: int
    monster: int
    won: int
    under_way: bool = False
    prefer: tuple[str, ...] = ()


Step = Talk | Hunt | Meet | Ambush | Craft | Tour | Duel
Plan = Callable[[int, Has], Step]

ANTS = (20082, 20084, 20086, 20087, 20088)
STAKATOS = (20157, 20230, 20232, 20234)
LETO = (20577, 20578, 20579, 20580, 20581, 20582)
TIMAK = (20583, 20584, 20585, 20586, 20587, 20588)
TAMLIN = (20601, 20602)


def gather(has: Has, *wanted: tuple[tuple[int, ...], int, int]) -> Hunt | None:
    """The hunt for the first of ``wanted`` (monsters, their item, how many) that is still short; ``None``: all there."""
    return next((Hunt(monsters, item, count) for monsters, item, count in wanted if has(item) < count), None)


def _by_cond(npcs: dict[int, int], cond: int, otherwise: int) -> Talk:
    return Talk(npcs.get(cond, otherwise))


# ----------------------------------------------------------------------
# 211 - 215: the trials
# ----------------------------------------------------------------------


def challenger(cond: int, has: Has) -> Step:
    kash, martien, raldo, filaur = 30644, 30645, 30646, 30535
    hunts = {1: 27110, 4: 27112, 6: 27113, 9: 27114}
    if cond in hunts:
        return Hunt((hunts[cond],), 0, 0)
    if cond in (7, 10):  # Raldo stands for 100 s where Baraham or the queen fell
        return Meet(raldo, by=Hunt((27113 if cond == 7 else 27114,), 0, 0))
    return _by_cond({3: martien, 5: martien, 8: filaur}, cond, kash)


def duty(cond: int, has: Has) -> Step:
    hannavalt, aron, kiel, silvershadow, talianus, dustin, collin = 30109, 30653, 30654, 30655, 30656, 30116, 30311
    if cond == 2:  # Sir Herod's spirit comes for one kill in ten
        return LastBlow((20190, 20191, 27119), 0, 0, weapon=3027, marked=(27119,))
    if cond == 5:
        return Hunt((20201, 20200), 0, 0)
    if cond == 7:
        return Hunt((20144,), 0, 0)
    if cond == 8:
        return Meet(talianus, by=Hunt((20144,), 0, 0))
    if cond == 11:
        return Hunt(LETO, 0, 0)
    if cond == 14:
        return Hunt((20270,), 0, 0)
    return _by_cond({1: aron, 3: aron, 4: kiel, 6: kiel, 9: kiel, 10: silvershadow, 12: silvershadow, 13: dustin,
                     15: dustin, 16: collin, 17: dustin}, cond, hannavalt)


def seeker(cond: int, has: Has) -> Step:
    dufner, terry, viktor, marina, brunon = 30106, 30064, 30684, 30715, 30526
    hunt = None
    if cond == 2:
        hunt = Hunt((20198,), 0, 0)
    elif cond == 4:
        hunt = gather(has, ((20080,), 2656, 1), ((20211,), 2654, 1), ((20249,), 2657, 1), ((20495,), 2655, 1))
    elif cond == 9:
        hunt = Hunt((20158,), 0, 0)
    elif cond in (15, 16):
        hunt = gather(has, ((20234,), 2668, 1), ((20270,), 2669, 1), ((20088,), 2670, 1), ((20580,), 2671, 1))
    if hunt:
        return hunt
    if cond == 17 and has(2672):
        return Talk(dufner)
    return _by_cond({6: viktor, 8: viktor, 10: viktor, 11: marina, 12: brunon, 13: marina}, cond, terry)


def scholar(cond: int, has: Has) -> Step:
    mirien, sylvain, maria, lucas, creta, jurek, cronos, dieter = 30461, 30070, 30608, 30071, 30609, 30115, 30610, 30111
    edroc, raut, triff, valkon, poitan, casian = 30230, 30316, 30611, 30103, 30458, 30612
    if cond == 11:
        return Hunt((20580,), 0, 0)
    if cond == 16:
        hunt = gather(has, ((20068,), 2695, 5), ((20235,), 2697, 2), ((20269,), 2696, 5))
        if hunt:
            return hunt
    if cond in (26, 27):  # the chapters: Raut's is there, Valkon's for Maria's crystal, the third from Grandis
        if not has(2707):
            return Talk(maria if has(2710) else valkon)
        if not has(2708):
            return Hunt((20554,), 2708, 1)
        return Talk(casian if has(2711) else poitan)
    if cond == 28:
        hunt = gather(has, ((20201,), 2716, 10), ((20158,), 2717, 12), ((20552,), 2718, 5), ((20567,), 2719, 5))
        if hunt:
            return hunt
    return _by_cond({1: sylvain, 2: maria, 3: lucas, 4: maria, 5: creta, 6: maria, 7: creta, 8: maria, 9: lucas,
                     10: maria, 12: maria, 13: sylvain, 15: jurek, 17: jurek, 19: cronos, 20: dieter, 21: creta,
                     22: dieter, 23: edroc, 24: raut, 25: triff, 28: casian, 29: casian, 30: cronos}, cond, mirien)


def pilgrim(cond: int, has: Has) -> Step:
    santiago, tanapi, martankus, gauri, dorf, primos = 30648, 30571, 30649, 30550, 30651, 30117
    petron, andellia, uruha, casian = 30036, 30362, 30652, 30612
    hunts = {3: 27116, 10: 27117, 13: 27118}
    if cond in hunts:
        return Hunt((hunts[cond],), 0, 0)
    return _by_cond({1: tanapi, 2: martankus, 4: martankus, 5: tanapi, 6: gauri, 7: dorf, 8: primos, 9: petron,
                     11: petron, 12: andellia, 14: uruha, 15: andellia, 16: casian}, cond, santiago)


# ----------------------------------------------------------------------
# 216 - 221: the guildsmen's trial and the testimonies of the races
# ----------------------------------------------------------------------


def guildsman(cond: int, has: Has) -> Step:
    valkon, altran, norman, duning, pinter = 30103, 30283, 30210, 30688, 30298
    if cond == 3:
        return Hunt((20154, 20155, 20156), 0, 0)
    if cond in (1, 4):
        return Talk(altran)
    if cond == 6 and has(3139) < 7:
        return Craft(3139, 7, scroll=3024)
    if cond != 5:
        return Talk(valkon)
    if not has(3138):  # Pinter's beads
        if has(3135) and has(3136) < 70:
            return Hunt((20079, 20080), 3136, 70)
        return Talk(pinter)
    if has(3126):  # Norman's gems
        return Talk(duning)
    if has(3127):
        return gather(has, ((20271, 20270, 20269), 3128, 30)) or Talk(duning)
    if has(3129):
        return gather(has, ((20201, 20200), 3130, 70), ((20083,), 3131, 70), ((20202,), 3132, 70),
                      ((20168,), 3133, 70)) or Talk(norman)
    return Talk(norman)


def trust(cond: int, has: Has) -> Step:
    hollint, asterios, thifiell, clayton, seresin, kakai = 30191, 30154, 30358, 30464, 30657, 30565
    manakia, lockirin, nikola, biotin = 30515, 30531, 30621, 30031
    hunt = None
    if cond == 2:  # the spirits come for one kill in three
        hunt = gather(has, ((20013, 20019, 27121), 2747, 1), ((20036, 20044, 27120), 2746, 1))
    elif cond == 6:
        hunt = gather(has, (STAKATOS, 2754, 1), (ANTS, 2753, 1), ((20550,), 2752, 1))
    elif cond in (14, 19):
        hunt = Hunt((20553 if cond == 14 else 20213,), 0, 0)
    if hunt:
        return hunt
    return _by_cond({1: asterios, 3: asterios, 4: thifiell, 5: clayton, 7: clayton, 8: thifiell, 10: seresin,
                     11: seresin, 12: kakai, 13: manakia, 15: manakia, 16: kakai, 17: lockirin, 18: nikola,
                     20: nikola, 21: lockirin, 23: biotin}, cond, hollint)


def life(cond: int, has: Has) -> Step:
    asterios, pushkin, thalia, adonius, arkenia, cardien, isael = 30154, 30300, 30371, 30375, 30419, 30460, 30655
    hunt = None
    if cond == 4:
        hunt = gather(has, ((20550,), 3161, 10), ((20176,), 3163, 20), (ANTS, 3162, 20))
    elif cond == 9:
        hunt = gather(has, ((20233,), 3164, 20), ((20145,), 3165, 20))
    elif cond == 15:
        hunt = Hunt((20581, 20582), 0, 0)
    elif cond == 18:
        hunt = LastBlow((27077,), 0, 0, weapon=3026, marked=(27077,))
    if hunt:
        return hunt
    return _by_cond({1: asterios, 2: thalia, 3: pushkin, 5: pushkin, 6: thalia, 7: arkenia, 8: adonius, 10: adonius,
                     11: arkenia, 12: thalia, 13: thalia, 14: isael, 16: isael, 17: thalia, 19: thalia,
                     20: asterios}, cond, cardien)


def fate(cond: int, has: Has) -> Step:
    kaira, metheus, ixia, alder, roa, norman, thifiell = 30476, 30614, 30463, 30613, 30114, 30210, 30358
    arkenia, pixy, treant = 30419, 31845, 31850
    if cond == 2:
        return Hunt((20144,), 0, 0)
    if cond == 6:
        hunt = gather(has, ((20202,), 3180, 10), ((20192, 20193), 3181, 10), ((20158,), 3178, 10),
                      (STAKATOS, 3182, 10), ((20233,), 3179, 10))
        if hunt:
            return hunt
    if cond == 10:  # the spirit stands where the character spoke with Kaira
        return Meet(alder, by=Talk(kaira))
    if cond == 17:
        if not has(3198):
            hunt = gather(has, ((20554,), 3194, 10), ((20582,), 3197, 10), ((20270,), 3196, 10), ((20600,), 3195, 10))
            return hunt if hunt and has(3193) else Talk(pixy)
        if not has(3201):
            return Hunt((27079,), 3200, 1) if has(3199) and not has(3200) else Talk(treant)
        return Talk(arkenia)
    return _by_cond({1: metheus, 3: metheus, 5: ixia, 6: ixia, 7: ixia, 8: metheus, 11: roa, 12: norman, 15: thifiell,
                     16: arkenia, 18: thifiell}, cond, kaira)


def glory(cond: int, has: Has) -> Step:
    vokian, chianta, kasman, manakia, voltar, kepra, burai = 30514, 30642, 30501, 30515, 30615, 30616, 30617
    harak, driko, tanapi, kakai = 30618, 30619, 30571, 30565
    if cond == 1:
        return gather(has, ((20192,), 3206, 10), ((20550,), 3207, 10), ((20563,), 3205, 10)) or Talk(vokian)
    if cond == 4:  # the five sceptres: a letter from Manakia or Kasman, then its chief's trial
        if not has(3211):
            if has(3228) or has(3223):
                return Ambush(voltar, (27080, 27081), (80117, 120039, -2259))
            return Talk(voltar) if has(3221) and has(3222) else Talk(manakia, prefer=("30515-02.htm",))
        if not has(3212):
            if has(3229) or has(3225):
                return Ambush(kepra, (27082,), (19869, 189800, -3059))
            return Talk(kepra) if has(3224) >= 4 else Talk(manakia, prefer=("30515-05.htm",))
        if not has(3213):
            if has(3233):
                return gather(has, ((20234,), 3234, 30)) or Talk(driko)
            return Talk(driko) if has(3230) else Talk(kasman, prefer=("30501-02.htm",))
        if not has(3214):
            if has(3231) or has(3227):
                return Ambush(burai, (27083,), (-94292, 110781, -3701))
            return Talk(burai) if has(3226) >= 2 else Talk(kasman, prefer=("30501-05.htm",))
        return Talk(harak) if has(3232) else Talk(kasman, prefer=("30501-08.htm",))
    if cond == 6:
        return gather(has, (TIMAK, 3219, 20), (TAMLIN, 3218, 20)) or Talk(chianta)
    if cond == 9:  # the revenant rises from each Ragna Orc that falls
        return Hunt((27086, 20778, 20779), 0, 0)
    return _by_cond({2: vokian, 3: chianta, 5: chianta, 7: chianta, 8: tanapi, 10: tanapi}, cond, kakai)


def _account_book(has: Has) -> Step:
    """The five contributions Lockirin wants (221): a notice to each elder, his debtor's money, the receipt."""
    lockirin, balanki, mion, maryse = 30531, 30533, 30519, 30553
    if not has(3246):
        return Talk(lockirin)
    # (the elder, his notice, the debtor, what the debtor gives, the receipt)
    for elder, notice, debtor, money, receipt in ((30532, 3247, 30517, 3252, 3258), (30534, 3249, 30555, 3263, 3260),
                                                  (30535, 3250, 30554, 3257, 3261), (30536, 3251, 30556, 3256, 3262)):
        if not has(receipt):
            return Talk(elder if has(notice) or has(money) else debtor)
    if not has(3259):  # Balanki has two debtors; Maryse asks for 100 Animal Skins
        if has(3248) or has(3253) and has(3254):
            return Talk(balanki)
        return Talk(maryse if has(3253) else mion)
    return Talk(lockirin)


def prosperity(cond: int, has: Has) -> Step:
    parman, piotur, wilford, lilith, bright, emily, nikola, box = 30104, 30597, 30005, 30368, 30466, 30620, 30621, 30622
    if cond == 1:
        if not has(3241):
            return _account_book(has)
        if not has(3242):
            return Talk(piotur)
        if not has(3244):
            return Talk(lilith) if has(3428) else Talk(wilford, prefer=("30005-04.htm",))
        if has(3267):
            return Talk(emily)
        hunt = gather(has, ((20223, 20154, 20155, 20156), 3265, 20), ((20228,), 3266, 10))
        return hunt if hunt and has(3264) else Talk(bright)
    if cond == 7:
        hunt = gather(has, (STAKATOS, 3273, 20), ((20231,), 3274, 10), ((20233,), 3275, 10))
        if hunt:
            return hunt
    if cond == 8:
        return Talk(box) if has(3030) else Craft(3030, 1, scroll=3023)
    return _by_cond({4: nikola, 5: box, 6: nikola, 7: nikola}, cond, parman)


# ----------------------------------------------------------------------
# 222 - 233: the tests
# ----------------------------------------------------------------------


def duelist(cond: int, has: Has) -> Step:
    kaien = 30623
    hunt = None
    if cond == 2:
        hunt = gather(has, ((20085,), 2768, 10), ((20234,), 2770, 10), ((20202,), 2771, 10),
                      ((20270,), 2772, 10), ((20552,), 2773, 10), ((20582,), 2774, 10), ((20564,), 2775, 10),
                      ((20601,), 2776, 10), ((20602,), 2777, 10),
                      ((20090,), 2769, 10))  # deep in the Ant Nest: last, a level or two higher
    elif cond == 4:
        hunt = gather(has, ((20214,), 2779, 3), ((20217,), 2780, 3), ((20554,), 2781, 3), ((20588,), 2782, 3),
                      ((20604,), 2783, 3))
    return hunt or Talk(kaien)


def champion(cond: int, has: Has) -> Step:
    ascalon, mason, groot, mouen = 30624, 30625, 30093, 30196
    hunt = None
    if cond == 2:
        hunt = Hunt((20780,), 0, 0)
    elif cond == 6:
        hunt = gather(has, ((20145, 27088), 3287, 30), ((20158,), 3288, 30), ((20553,), 3289, 30))
    elif cond == 10:
        hunt = Hunt((20551, 27089), 0, 0)
    elif cond == 12:
        hunt = Hunt(LETO, 0, 0)
    if hunt:
        return hunt
    return _by_cond({1: mason, 3: mason, 5: groot, 7: groot, 9: mouen, 11: mouen, 13: mouen}, cond, ascalon)


def sagittarius(cond: int, has: Has) -> Step:
    bernard, hamil, aron, vokian, gauen = 30702, 30626, 30653, 30514, 30717
    hunt = None
    if cond == 3:
        hunt = Hunt((20079, 20080, 20081, 20082, 20084, 20086, 20089, 20090), 0, 0)
    elif cond == 6:
        hunt = Hunt((20269, 20270), 0, 0)
    elif cond == 10:
        hunt = gather(has, (STAKATOS[1:], 3303, 1), ((20233,), 3304, 1), ((20551,), 3302, 1), ((20563,), 3305, 1))
    elif cond == 13:  # Kadesh comes for the blood of more than 120 lizardmen, and again when another weapon killed him
        hunt = LastBlow((*LETO, 27090), 0, 0, weapon=3028, marked=(27090,))
    if hunt:
        return hunt
    return _by_cond({0: bernard, 2: aron, 5: vokian, 7: vokian, 9: gauen, 11: gauen}, cond, hamil)


def searcher(cond: int, has: Has) -> Step:
    luther, alex, tyra, tree, chest, leirynn, borys, jax = 30690, 30291, 30420, 30627, 30628, 30728, 30729, 30730
    hunt = None
    if cond == 3:
        hunt = Hunt((20781,), 0, 0)
    elif cond == 5:
        hunt = Hunt((27093,), 0, 0)
    elif cond == 10:
        hunt = Hunt((20555,), 0, 0)
    elif cond == 14:
        hunt = gather(has, ((20551,), 2803, 1), ((20144,), 2804, 1))
    if hunt:
        return hunt
    if cond == 17:  # the chest stands under the tree for five minutes
        return Meet(chest, by=Talk(tree))
    return _by_cond({1: alex, 2: leirynn, 4: leirynn, 6: leirynn, 7: alex, 8: borys, 9: tyra, 11: tyra, 12: borys,
                     13: jax, 15: jax, 16: tree, 18: alex}, cond, luther)


def healer(cond: int, has: Has) -> Step:
    bandellos, perrin, allana, gupu, windy, sorius, daurin = 30473, 30428, 30424, 30658, 30660, 30327, 30674
    kristina, darkelf = 30665, 30661
    if cond in (1, 2):
        return Ambush(perrin, (27134,), (-93254, 147559, -2679))
    if cond in (10, 11):
        return Ambush(daurin, (27123,), (-97441, 106585, -3405))
    if 13 <= cond <= 18:
        return Ambush(darkelf, {13: (27124,), 15: (27125,), 17: (27126, 27127)}[cond - (cond + 1) % 2])
    if cond in (5, 6):  # who does not pay 100000 for the picture gets on as well, without the statue
        return Talk(gupu, prefer=("30658-03.htm",))
    return _by_cond({3: perrin, 4: allana, 7: windy, 8: gupu, 9: sorius, 12: daurin, 19: kristina, 20: kristina,
                     21: kristina, 22: sorius}, cond, bandellos)


def reformer(cond: int, has: Has) -> Step:
    pupina, sla, katari, pilgrim_, kakan, nyakuri, ramus = 30118, 30666, 30668, 30732, 30669, 30670, 30667
    if cond in (1, 2):  # after seven pages of the diary Aruraune comes
        return Hunt((27128, 27099), 0, 0)
    if cond in (5, 6):
        return Ambush(katari, (27129,), (-4034, 40201, -3665))
    if cond == 7:
        return Meet(pilgrim_, by=Talk(katari))
    if cond == 8:  # runs away and is gone after 40 s
        return Ambush(katari, (27130,), (-4106, 40174, -3660), flees=True)
    if cond in (11, 12):
        return Ambush(kakan, (27131,), (-9382, -89852, -2333), prefer=("30669-03.htm",))
    if cond in (14, 15):
        return Ambush(nyakuri, (27132,), (126019, -179983, -1781), prefer=("30670-03.htm",))
    if cond == 18:
        # Misery Skeleton last: the other four live together in the ruins of Talking Island
        hunt = gather(has, ((20404,), 2834, 1), ((20104,), 2835, 1), ((20102,), 2836, 1), ((20100,), 2838, 1),
                      ((20022,), 2837, 1))
        if hunt:
            return hunt
    return _by_cond({4: sla, 9: katari, 10: sla, 13: kakan, 16: nyakuri, 17: ramus, 18: ramus, 19: ramus, 20: sla},
                    cond, pupina)


def magus(cond: int, has: Has) -> Step:
    rukal, parina, casian = 30629, 30391, 30612
    if cond == 3:
        hunt = gather(has, ((27095,), 2844, 1), ((27096,), 2845, 1), ((27097,), 2846, 1))
        if hunt:
            return hunt
    if cond == 5:  # (the spirit, its charm, its tone, what it wants)
        for spirit, charm, tone, wanted in (
                (30413, 2862, 2856, (((20231, *STAKATOS), 2848, 20),)),
                (30411, 2860, 2857, (((27098,), 2849, 5),)),
                (30412, 2861, 2858, (((20145,), 2850, 20), ((20176,), 2851, 10), ((20553,), 2852, 10))),
                (30409, 2863, 2859, (((20564,), 2853, 10), ((20565,), 2854, 10), ((20566,), 2855, 10)))):
            if not has(tone):
                return has(charm) and gather(has, *wanted) or Talk(spirit)
    return _by_cond({1: parina, 2: casian}, cond, rukal)


def witchcraft(cond: int, has: Has) -> Step:
    orim, alexandria, kaira, iker, lara, nestle, leopold = 30630, 30098, 30476, 30110, 30063, 30314, 30435
    vasper, vadin, evert, zeruel = 30417, 30188, 30633, 27101
    if cond == 2:  # six gems; what Leopold's three wait for tells his journal
        if not has(3318):
            return Talk(kaira)
        if not has(3319):
            return Hunt((27099,), 3319, 1) if has(3314) else Talk(lara)
        if not has(3322):
            return Hunt((27100,), 3322, 1) if has(3316) else Talk(leopold if has(3315) else nestle)
        hunt = gather(has, ((20557,), 3311, 20), (LETO, 3312, 20), ((20565,), 3313, 20))
        return hunt if hunt and has(3310) else Talk(iker)
    if cond in (3, 4):  # one blow is enough
        return Ambush(orim, (zeruel,), (70381, 109638, -3726))
    if cond == 6:
        if not has(3332):
            return Talk(iker)
        if has(3328):
            return gather(has, (TAMLIN, 3329, 20)) or Talk(vadin)
        return Talk(vadin if has(3327) else vasper)
    if cond in (7, 8, 9):
        return Ambush(evert, (zeruel,), (13395, 169807, -3708), weapon=3029)
    return _by_cond({1: alexandria}, cond, orim)


#: 230: Lara's lists -> what they ask for, 30 of each
LARA_LISTS = {
    3347: (((20555,), 3338), (LETO, 3337)),
    3348: (((20563,), 3340), ((20600,), 3339)),
    3349: (((20267, 20268, 20271, 20269, 20270), 3341), ((20552,), 3342)),
    3350: (((20553,), 3345), ((20192, 20193), 3343)),
    3351: (((20089, 20090), 3344), ((20176,), 3346)),
}
#: 230: the summoner, his servitor, the crystals of the duel allowed, under way and won, and his arcana
SUMMONERS = ((30635, 27102, 3360, 3361, 3364, 3354), (30636, 27103, 3365, 3366, 3369, 3355),
             (30637, 27104, 3370, 3371, 3374, 3356), (30638, 27105, 3375, 3376, 3379, 3357),
             (30639, 27106, 3380, 3381, 3384, 3358), (30640, 27107, 3385, 3386, 3389, 3359))


def summoner(cond: int, has: Has) -> Step:
    galatea, lara, beginner = 30634, 30063, 3353
    if cond not in (2, 3):
        return Talk(lara if cond == 1 else galatea)
    for master, servitor, allowed, under_way, won, arcana in SUMMONERS:
        if not has(arcana):
            if has(won):
                return Talk(master)
            if has(allowed) or has(under_way) and has(beginner):  # a new start costs another card
                return Duel(master, servitor, won, under_way=not has(allowed), prefer=(f"{master}-04.htm",))
    if has(beginner):
        master = next((m for m, *_, arcana in SUMMONERS if not has(arcana)), galatea)
        return Talk(master, prefer=(f"{master}-04.htm",))
    for paper, wanted in LARA_LISTS.items():
        if has(paper):
            return gather(has, *((monsters, item, 30) for monsters, item in wanted)) or Talk(lara)
    return Talk(lara)


def maestro(cond: int, has: Has) -> Step:
    lockirin, balanki, arin, toma, filaur, croto, lorain = 30531, 30533, 30536, 30556, 30535, 30671, 30673
    if cond != 1:
        return Talk(lockirin)
    if not has(2864):
        if has(2868):
            return Talk(balanki)
        if has(2869):
            return Hunt((27133,), 2870, 1) if not has(2870) else Talk(croto)
        return Tour((balanki, croto))
    if not has(2866):  # Toma's device throws the character among three King Bugbears
        if has(2872):
            return Talk(arin)
        # the button of his first page does nothing: only who refuses gets the one that works
        return Talk(toma, prefer=("TELEPORT", "30556-04.htm")) if has(2871) or has(2916) else Talk(arin)
    if has(2874):
        return Talk(filaur)
    if has(2875):
        return gather(has, ((20229,), 2876, 10), ((20233,), 2877, 10), ((20225,), 2878, 10)) or Talk(lorain)
    return Talk(lorain if has(2873) else filaur)


def lord(cond: int, has: Has) -> Step:
    kakai, varkees, manakia, tantus, jakal, hatos, sumari = 30565, 30566, 30515, 30567, 30558, 30568, 30564
    somak, takuna, chianta, martankus, first_orc = 30510, 30641, 30642, 30649, 30643
    if cond == 1:  # the five chiefs
        if not has(3400):
            if not has(3392) or has(3399):
                return Talk(varkees)
            return has(3397) and gather(has, ((20269, 20270), 3398, 20)) or Talk(manakia)
        if not has(3406):  # Tantus asks for 1000 Bone Arrows as well
            return Talk(jakal if has(3393) and not has(3405) else tantus)
        if not has(3404):
            if has(3394) and not has(3402):
                return Talk(somak if has(3401) else sumari)
            return has(3394) and gather(has, (TIMAK, 3403, 10)) or Talk(hatos)
        if not has(3409):
            return has(3395) and gather(has, ((20233,), 3407, 10), ((20233,), 3408, 10)) or Talk(takuna)
        return has(3396) and gather(has, ((20564,), 3410, 20)) or Talk(chianta)
    if cond == 4:
        return Hunt((20778, 20779), 0, 0)
    if cond == 6:
        return Meet(first_orc, by=Talk(martankus))
    return _by_cond({3: martankus, 5: martankus}, cond, kakai)


def war_spirit(cond: int, has: Has) -> Step:
    somak, orim, racoy, vivyan, sarien, pekiron, manakia, martankus = 30510, 30630, 30507, 30030, 30436, 30682, 30515, 30649
    if cond == 1:  # the remains of four heroes
        if not has(2887):
            return has(2883) and gather(has, ((20213,), 2884, 10), ((20214,), 2885, 10), ((20215,), 2886, 10)) or Talk(orim)
        if not has(2910):
            if not has(2902):
                return Talk(racoy)
            if not has(2904):
                return Talk(sarien if has(2903) else vivyan)
            return gather(has, *(((20089, 20090), bone, 1) for bone in range(2905, 2910))) or Talk(racoy)
        if not has(2894):
            return has(2888) and gather(has, *(((20581, 20582), bone, 1) for bone in range(2889, 2894))) or Talk(pekiron)
        return has(2895) and gather(has, *(((20158,), bone, 1) for bone in range(2897, 2901)),
                                    ((27108,), 2896, 1)) or Talk(manakia)
    if cond == 3:
        return Hunt(TAMLIN, 0, 0)
    return Talk(martankus if cond == 5 else somak)


@dataclass(frozen=True)
class MarkQuest:
    """A quest of the second class change: who starts it, the mark it ends with and its plan."""

    quest_id: int
    start_npc: int
    mark: int
    plan: Plan


MARK_QUESTS = {q.quest_id: q for q in (
    MarkQuest(211, 30644, 2627, challenger), MarkQuest(212, 30109, 2633, duty), MarkQuest(213, 30106, 2673, seeker),
    MarkQuest(214, 30461, 2674, scholar), MarkQuest(215, 30648, 2721, pilgrim), MarkQuest(216, 30103, 3119, guildsman),
    MarkQuest(217, 30191, 2734, trust), MarkQuest(218, 30460, 3140, life), MarkQuest(219, 30476, 3172, fate),
    MarkQuest(220, 30514, 3203, glory), MarkQuest(221, 30104, 3238, prosperity), MarkQuest(222, 30623, 2762, duelist),
    MarkQuest(223, 30624, 3276, champion), MarkQuest(224, 30702, 3293, sagittarius),
    MarkQuest(225, 30690, 2809, searcher), MarkQuest(226, 30473, 2820, healer), MarkQuest(227, 30118, 2821, reformer),
    MarkQuest(228, 30629, 2840, magus), MarkQuest(229, 30630, 3307, witchcraft), MarkQuest(230, 30634, 3336, summoner),
    MarkQuest(231, 30531, 2867, maestro), MarkQuest(232, 30565, 3390, lord), MarkQuest(233, 30510, 2879, war_spirit),
)}
