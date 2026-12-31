# The market

Private stores of players and what a character does with its loot (stages 1-5 of the plan "Торгівля агентів").

| file | class | what |
|---|---|---|
| `prices.py` | `PriceBook` | NPC price as the floor, prices seen in stores / deals with freshness (half-life 6 h), the persona's greed (`economy`, low `honesty`) |
| `stock.py` | `StockPolicy` | which stacks may go (materials, recipes, spare gear, loot) and which stay (adena, shots, potions, scrolls, quest items) |
| `disposition.py` | `LootDisposition` | per batch: `keep` (warehouse), `sell_to_buyshop`, `market_sell` (own store), `npc_sell`; score = adena - minutes x what a minute is worth + future-need bonus, the persona shifts it |
| `gather_wish.py` | `GatherWish` | what other players buy (ads, buy stores) and what a crafter lacks itself: the grounds whose monsters give it are liked more, a spoiler spoils them, the loot goes to the buyer, in another town too. Needs `givers` of the knowledge service: restart it with this code |
| `shop.py` | `PrivateShop` | the character's own sell / buy store: open, sit, close, deals |
| `browse.py` | `ShopBrowser` | the stores around: look (prices go to the PriceBook; a craft store's recipes and fees only to the journal), buy, sell to a buy store |
| `../craft/shop.py`, `../craft/service.py` | `CraftShop`, `CraftService` | the craft store of a dwarf: open, sit, close, jobs; what it offers and the fee for a run: a share of what the customer saves against the finished piece. Off without `--craft-service` / `L2_CRAFT_SERVICE=1` |
| `crafters.py`, `craft_wish.py`, `craft_client.py` | `KnownCrafters`, `CraftWish`, `CraftClient` | the customer of a craft store: which crafters it met and what they make; the one piece it gathers for (its goods are held back, the rest is bought, asked for in the chat or hunted), or a thing to sell it has all the goods for; the order, run by run, only for what is on the list at the fee it reckoned with. The same switch |
| `../society/craft_talk.py` | `CraftTalk` | the chat about work: a crafter's ads, "хто скрафтить …?", the fee agreed on in whispers (then the command `shop_craft` opens the store with that fee) |
| `desk.py` | `MarketDesk` | all of it for one character: the market spot, the plan, the steps |
| `journal.py` | `MarketLog` | `checkpoints/agent/market/<agent>.jsonl`: decisions with every score, stores, deals, prices seen |
| `deal.py` | `DirectDeal` | a deal agreed in the chat, window to window: the partner's side looked into before OK; a short OK is cancelled (twice: a cheat); a sly persona's "forgotten" piece |
| `offline.py` | `OfflineShop` | the offline store: open a store and leave with Logout (the server keeps it), come back and count from the bag and the adena what sold; what was left: `<market dir>/offline/<agent>.json`. A crafter with nothing to sell leaves its craft store |

The package imports neither `mind` nor `society`. The utility AI's steps (`character.py`): `market_sell`,
`craft_service`, `craft_order`, `sell_to_buyshop`, `browse_shops`, `warehouse_deposit`, `npc_sell` (in a town only). The mind's commands:

```
$M do '{"kind":"shop_open","args":{"kind":"sell","minutes":20}}' --why "..."          # the loot decided for the store
$M do '{"kind":"shop_open","args":{"kind":"buy","items":[{"item_id":1868,"count":50,"price":70}],"title":"WTB Thread"}}' --why "..."
$M do '{"kind":"shop_close"}' --why "..."
$M do '{"kind":"shop_browse"}' --why "..."
$M do '{"kind":"shop_buy","args":{"seller":"Borvik","item_id":1868,"count":5,"max_price":120}}' --why "..."
$M do '{"kind":"shop_sell_to","args":{"buyer":"Kavron","item_id":1868,"min_price":60}}' --why "..."
$M do '{"kind":"deposit"}' --why "..."                                                    # what was decided to keep
$M do '{"kind":"offline_shop"}' --why "..."     # the loot worth an offline store (sitting costs nothing), then out
$M do '{"kind":"offline_shop","args":{"kind":"buy","items":[{"item_id":1864,"count":50,"price":55}]}}' --why "..."
```

The offline store: without a mind the character leaves one at the end of the session (the agent's time is over or it
changes to another character) when it is in a town, has goods worth it (`plan(offline=True)`: the own store costs no
minutes) and is keen enough on trading (economy); the utility AI also offers the step `offline_shop` in the last
15 minutes of the session. Logging in again kicks the offline character out of the world (the server); `back()` then
writes `offline_back` with the deals into the journal and the price book. The client waits for the server to close the
connection after `LeaveWorld`: closing it first races with the server's switch to the offline mode, and the character
is deleted from the world.

A store sits until its minutes are over, all is sold, or a new command comes. The server writes `STORE` lines and a
`| store` block to the player action log (open, close, every deal for both sides, offline).

Numbers that are estimates until the market data tells: what a minute of play is worth (40 adena x level), the chance
a store sells on the market spot (0.7), what players pay for an item never seen traded (0.8 of the reference price).
The test market is Gludin Village (`desk.MARKETS`).

Prices are each agent's own memory (`prices/<agent>.json`): a sighting fades with a half-life of a day times the
persona's memory, the kind (own deals x3, chat x0.5), the repeats and the item's price; it is dropped under 0.05, 50-150
items are kept; a price 30 % off the remembered one replaces it; an unsold price is dropped; a store's ask counts at
0.88 and half a deal's weight. The merchant's price is a little off for a poor memory.

Traders (stage 5): `python -m l2_agent.trader --account ptytr01 --password ptytr01pw --name Hlibar --class-id 53`
(`l2_agent/trader.py`): log in, the offline store counted, browse, buy cheap, sit in a sell or buy store, leave it
offline, away for hours. `python -m l2_agent.testing.market_watch [--server]`: asks, bids and deals by item over time,
for the person watching (no agent reads it). The mind's `deal` command and the status' `market` block (its goods and
wants at its own prices) serve the society's trade talk (`society/market_talk.py`).
