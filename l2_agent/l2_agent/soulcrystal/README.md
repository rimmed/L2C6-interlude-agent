# Soul crystals and special abilities

With `--soul` / `L2_SOUL=1` (off by default) a character grows soul crystals, sells, buys and swaps them, and has a smith put one into its
weapon. It is the player's choice whatever the class: who has adena buys, who hunts anyway lets one grow beside it, who has one of another
colour swaps.

| file | what |
|---|---|
| `rules.py` | `SoulRules`: what the server makes of a crystal, from the knowledge service (`kbservice/souls.json`, written by `python3 -m geo.souls`) |
| `fight.py` | `SaFight`: what an ability does in a fight, **against monsters and against players**, two numbers |
| `worth.py` | `SaWorth`: those two weighed by what the player lives for (nobody is without fights with players), in adena |
| `choice.py` | `SaChoice`: the ability it is after for its weapon, hence the colour and stage of the crystal |
| `price.py` | `CrystalPrice`: a crystal costs the time it takes to grow, at most what Alexandria takes for a ready one |
| `growth.py` | `CrystalGrowth`: quest 350, the colour, how far; what a monster that raises it is worth to a hunter |
| `catcher.py` | `SoulCatcher`: the crystal on the monster at half of its HP, in the middle of a fight |
| `bag.py` | `CrystalBag`: with two in the bag none grows, so the others wait in the warehouse |
| `wish.py` | `CrystalWish`: what the market asks: kept, wanted, swapped |
| `smith.py` | `SaSmith`: gemstones, the weapon off, the smith's list 1005 |
| `desk.py` | `SoulDesk`: the steps `("soul", "crystal" / "insert" / "trader" / "fetch")` for the character's choice |
| `names.py` | how players write them ("синій SA кристал 5", "red sc 7") |
| `../society/soul_talk.py` | `SoulTalk`: the ads and the swap in the chat |

Who wants what, without a server: `python -m l2_agent.testing.soul_sim --players 800`. The weights of `worth.py` (`PVP_*`, `EDGE`) and the
shares of `fight.py` are estimates, set so that most players with a weapon that takes an ability want one.

Not done: the Blacksmith of Mammon (A and S), the bosses that raise a crystal over stage 10.
