"""When to rest and when to go out: from what the party lives on and from the character of the one who decides."""

from ..tactic import Limits, Step
from . import Offer, rule

#: with a healer HP comes back in the fight, without one it is rested for
BEGIN_HP, BEGIN_HP_ALONE = 0.7, 0.9
#: MP to begin with when it feeds the fight: the healer's, the casters'
BEGIN_MP, BEGIN_MP_CASTERS = 0.25, 0.4
LEAVE_HP = 0.3


@rule(Step.LIMITS, "відпочинок і відхід")
def limits(s, draft):
    risk = s.risk - 0.5
    healed = s.party.heals[0] > 0
    many = draft.amount.count >= 3
    hp = (BEGIN_HP if healed else BEGIN_HP_ALONE) + (0.1 if many else 0.0)
    mp = BEGIN_MP_CASTERS if s.party.shooters or many else BEGIN_MP if healed else 0.0
    return Offer(Limits(round(min(hp - 0.2 * risk, 0.95), 2), round(max(mp - 0.2 * risk, 0.0), 2),
                        round(LEAVE_HP - 0.2 * risk + (0.05 if many else 0.0), 2)))
