# Pets and mounts

A mount is a pet of a later age: a hatchling raised to level 55 becomes a strider. So one code calls, feeds, heals and raises
both, and riding comes on top. Plan and class diagram: the project's document "План: улюбленці й маунти для агентів".

| File | What it does |
|---|---|
| `book.py` | `PetBook`: the kinds, their food, skills, share of the experience and numbers by level. The knowledge service holds them (`kbservice/pets.json`, written by `python -m geo.pets` from the datapack) |
| `bag.py` | `PetBag`: what the pet carries; the client keeps it up to date (`char.pet_items`) |
| `control.py` | `PetControl`: the orders, each checked against the server's packets and recorded as the action `pet` |
| `../testing/pet_test.py` | the orders one after another on a copy of the server |

Nothing here acts by itself yet: who calls a pet, feeds it, wants one and rides one comes in the next stages.

Facts of the server:

- The pet eats by itself under 55 % of its food, and only out of its **own** bag. A mount that is ridden eats out of its
  owner's. At 0 it obeys nothing and may leave, back into its collar.
- Under 40 % it cannot be sent back, under 55 % nobody gets on or off.
- It takes its share of the experience within 1500 units, dead as well, and then the share is lost.
- Its corpse lies for 24 h, then the pet, its collar and all it carries are gone. A Scroll of Resurrection works on it.
- The order to follow is a switch. `PetControl.follow` remembers which way it stands; a pet that was just called follows.
- To give or take more pieces than there are counts as cheating.
- The enchantment of the collar is the level of the pet.
- The hatchling and the strider of Twilight are weak on purpose: a cheap way to a mount, no fighters.
