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
| `desk.py` | `PetDesk`: getting a pet as a step of the character, `("pet", "quest")`; only when the next step can be done now |
| `wish.py` | `PetWish`: does it want one (its character, how much it is alone, its aims), does it feel like it now (its mood) |
| `taste.py` | `PetTaste`: what the traits and motives make of pets and of each kind; never the race or class |
| `choice.py` | `PetChoice`: the kind it goes for at its level, the egg with the best odds for it, the adena for the food |
| `quests.py` | `PetQuests`: "Get a Pet" (419, wolf), "Little Wing" (420, hatchling) and "Little Wing's Big Adventure" (421, strider), step by step |
| `trees.py` | `FairyTrees`: the hatchling at the four trees of 421: guards first, back when it is hurt, off before a tree falls |
| `rider.py` | `Rider`: gets on for a long way (`Traveller.walk`), off for a fight and at its end, and takes the weapon up again |
| `goods.py` | `PetGoods`: coal, charcoal and silver nuggets for the Fairy Stone, which only players have |
| `memory.py` | `PetMemory`: how far the quests are where the server does not tell, and the life of each pet; saved with the character (`State.pets`, migration `005_pets.sql`) |
| `life.py`, `names.py` | `PetLife`: the talkative name it and tell the party of its levels and falls; a fall spoils the mood, the loss for good more, the unstable most; the answer to who asks about it |
| `trade.py` | `PetTrade`: what a pet of a level is worth, which one it sells (the wolf beside a hatchling it likes, a hatchling beside a strider, a young one of a kind it does not care for), what it pays for the kind it wants |
| `../playsim/pets.py` | who gets which: `python -m l2_agent.playsim --pets [--persona risk=0.9]` |
| `../testing/pet_test.py` | the orders one after another on a copy of the server |

With the weights of `taste.py` one simulated player of five gets a wolf and one of five a hatchling, a third have any. Three
of four with a grown hatchling want to ride it.

In a party: none on a raid or in the Rift, and a player with much teamplay leaves one 12 levels under its own in the collar.

The worth of a pet is a first guess: the hours of its quest and four tenths of the hours its experience took, at an assumed
adena per hour. Agents meet the pets of others only on their rounds over the stores; nobody asks for one in the chat yet.

Facts of the server:

- Quest 419 never changes its stage, and one wrong answer of ten sends the player to all three friends of Martin again.
- Quest 420: the egg only sets the odds of the hatchling; Fairy Mimyu moves between three places when somebody without the quest
  clicks her.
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
- No collar can be sold while its pet is out or while there is anything in the bag of the pets, so that is emptied before the store opens.
- A name has one to eight characters and is there once for each kind of pet; it cannot be changed.
- The enchantment of the collar is the level of the pet.
- The hatchling and the strider of Twilight are weak on purpose: a cheap way to a mount, no fighters.
- Quest 421 asks for a player of level 45, a hatchling of 55 and exactly one flute in the bag. A tree takes its leaf with 1 % of the
  hatchling's blows, has about 2200 HP and strikes back; who fells it gets twenty ghosts and a poison. The agent goes from level 52 on.
- A rider loses weapon and shield, and the server does not give them back. The mount is gone into its bugle when he gets off. Nobody
  gets on in a fight (15 s after the last blow) or on a hungry mount; `/dismount` gets one off a hungry one all the same.
- A strider runs 150 at level 55, half of that when it is 10 levels above its rider or hungry. A player with Wind Walk is faster, and
  then rides only for the joy of it.
