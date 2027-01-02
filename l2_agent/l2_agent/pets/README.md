# Pets and mounts

A mount is a pet of a later age: a hatchling raised to level 55 becomes a strider. So one code calls, feeds, heals and raises
both, and riding comes on top. Plan and class diagram: the project's document "План: улюбленці й маунти для агентів".

| File | What it does |
|---|---|
| `book.py` | `PetBook`: the kinds, their food, skills, share of the experience and numbers by level. The knowledge service holds them (`kbservice/pets.json`, written by `python -m geo.pets` from the datapack) |
| `bag.py` | `PetBag`: what the pet carries; the client keeps it up to date (`char.pet_items`) |
| `control.py` | `PetControl`: the orders, each checked against the server's packets and recorded as the action `pet` |
| `keeper.py` | `PetKeeper`: with `--pets` / `L2_PETS=1` (off by default) it keeps the pet out between and in the fights, and gives the shops their order. `companion()` picks it or the `ServitorKeeper`; both are a `Companion` (`../mind/companion.py`) |
| `feeding.py` | `Feeding`: how much food its owner carries (half an hour for the careless, three hours for the careful), what lies in the pet's bag |
| `care.py` | `PetCare`: potions, the owner's heal, back from the fight when it is weak, the raise |
| `outfit.py` | `PetOutfit`: the best weapon and armour it has, a better one for a tenth of the spare adena |
| `tactics.py` | `PetTactics`: whom it attacks and when it uses its skills; rules, as the combat model knows servitors only |
| `growth.py` | `PetGrowth`: which of several pets comes along |
| `../testing/pet_test.py` | the orders one after another on a copy of the server |

An agent keeps the pet whose collar it has; nobody gets one by itself yet. The wish for one, its quests and riding come in the
next stages.

Facts of the server:

- The pet eats by itself under 55 % of its food, and only out of its **own** bag. A mount that is ridden eats out of its
  owner's. At 0 it obeys nothing and may leave, back into its collar.
- Under 55 % it also hits at half its speed. A starved one still takes food, and eats it when it is told to.
- It wears and drinks only things marked `for_npc`: the healing potions are, and the gear of its own kind.
- Its owner is asked before the raise, as a player is (`ConfirmDlg`).
- Under 40 % it cannot be sent back, under 55 % nobody gets on or off.
- It takes its share of the experience within 1500 units, dead as well, and then the share is lost.
- Its corpse lies for 24 h, then the pet, its collar and all it carries are gone. A Scroll of Resurrection works on it.
- All pets of one owner share one bag: what the wolf got, the strider has.
- Who logs out with a pet out gets that one back at the first step or click after the login, and can call no other before.
- Getting on takes the weapon off, and it stays off after getting off.
- The order to follow is a switch. `PetControl.follow` remembers which way it stands; a pet that was just called follows.
- To give or take more pieces than there are counts as cheating.
- The enchantment of the collar is the level of the pet.
- The hatchling and the strider of Twilight are weak on purpose: a cheap way to a mount, no fighters.
