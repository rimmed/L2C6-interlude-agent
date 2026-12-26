"""Game rules the client side shares (the actor, the agent): plain values, no imports."""

#: Human, Elven and Dark Mystic (levels 1-19), the weak bracket of K/D: with MP to spare they hit with the staff in
#: 30% of their actions and cast in 12% (K/D 1.1 at levels 10-19 against 16.8 of the fighters; 2.0 with these rules).
#: Heal, Cure Poison, Group Heal, Might, Curse: Weakness, Curse: Poison and Wind Shackle are left off the panel, and
#: a base mystic does not hit with its weapon nor switch from a live target while it can cast an attack spell.
BASE_MYSTICS = frozenset((10, 25, 38))
_BASE_MYSTIC_SUPPORT = frozenset((1011, 1012, 1027, 1068, 1164, 1168, 1206))
BASE_MYSTIC_EXCLUDED_SKILLS = dict.fromkeys(BASE_MYSTICS, _BASE_MYSTIC_SUPPORT)

#: The mystics with attack spells from the first class change on (Wizard, Sorcerer, Necromancer, Warlock and their
#: Elven and Dark Elven like, the third classes): the model let a Spellsinger with 1600 MP run up to its target and hit
#: it with the staff, 60 damage a blow against 650 of a spell, until it died. The healers are not among them: in a party
#: they heal (``mind.healer``) and do not attack.
NUKERS = frozenset((11, 12, 13, 14, 26, 27, 28, 39, 40, 41, 94, 95, 96, 103, 104, 110, 111))
