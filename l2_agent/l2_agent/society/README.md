# The social layer

The agents' chat and party life over the mind's port, in a process of its own (no language model yet). The mind
knows nothing of it: without it an agent plays as before. Run from `l2_agent/`:

```
tmux new-session -d -s society ".venv/bin/python -m l2_agent.society run ptykn01 ptycl02 ptysp01 \
    2>&1 | tee -a checkpoints/agent/logs/society.log"
python -m l2_agent.society route "idy za mnoju"     # how a line is understood
python -m l2_agent.society people Bramwell          # whom an agent knows, its attitude, facts
python -m l2_agent.society run ... --manual         # lines for an agent wait for a person / Claude first:
python -m l2_agent.society pending Bramwell         #   the waiting lines
python -m l2_agent.society answer Bramwell <id> "..."
```

* `router.py` - whom a line is for (`me`, `party`, `all`) and its kind; frequent requests in Ukrainian and in Latin
  letters (follow, come, wait, sit, stand, pull, give shots, town, buff, heal, invite, leave, assist);
* `intents.py` - a request -> port commands and the key of the answer; only the party and friends are obeyed;
* `favours.py` - an ask for buffs from outside the party, of a player or another agent: each agent decides by itself
  whether it does it (`buff_player`, `../mind/favour.py`) and what it says; called by its name it always answers;
* `recommend.py` (`--recs`) - recommendations, the blue name: a good deed (a raise, a gift, buffs, half an hour in one
  party, a raid boss ...) leaves a merit that halves every day; with the attitude and the persona it makes an agent
  recommend the player (`recommend`, `../mind/recommend.py`), about once a day on average
  (`python -m l2_agent.testing.recs_sim`, an estimate). It answers "рекніть плз" and "рек за рек", too. Needs the store's
  migration `004_recommendations.sql`;
* `fare_talk.py` - adena for a teleport: who stands in a town without the fare (`needs_fare` of the status,
  `../mind/fares.py`) asks its party, then two friends, then the clan, and is quiet for hours after that; who hears it may
  bring the sum as a gift (`give_fare`), up to 5 % of its adena with its own way, one player once in six hours. A player's
  ask is answered the same way;
* `talker.py` - whether to answer, template words, answers from the state (level, shots, where), manual backend;
* `style.py` - the persona's typing (length, small letters, `)))`, typos); no Russian goes out;
* `memory.py` - `<STATE_DIR>/social/<agent>.json`: last 20 lines per player, attitude -1..1, facts;
* `party_contract.py` - the party's contract: leader, roles, who is missing, who goes first;
* `ads.py`, `party_wish.py`, `party_talk.py`, `party_finder.py`, `party_life.py` (`--parties`) - how an agent finds a
  party: it reads the ads in the open chat, writes its own, agrees in whispers, looks its bag over after "всі готові?",
  goes to the named place, comes back after a death, says goodbye. It knows of the others only what it read and sees;
* `session_plan.py` (`--sessions`) - the end of an agent's session: a goodbye to the party, the loot to the nearest
  market, an offline store there, or just out; see `../longrun/README.md`.
* `talk_guard.py` - agents let a talk with each other run out;
* `haggle.py` - WTS / WTB lines read (the players' words for items, shots by grade, 2к / x20 / по 100) and the
  haggling of one deal: start price, the persona's concessions, a limit from the agent's own price book;
* `market_talk.py` - answers to the players' WTS / WTB when an agent has or wants the thing, the haggling in
  whispers, the `deal` command when agreed (window to window: `market/deal.py`), the agents' own WTS / WTB with
  `--market-chat` (the trade chat from level 20, the server's rule; under it the normal chat); after a deal the
  attitude moves (`deal`, `cheated_me`, `heard_scam` for all agents, caught tricking);
* `society.py` - one decision per line for all its agents (no chorus), reaction times, rate limits,
  the data set `<STATE_DIR>/social/dialogs/<date>.jsonl`.

`l2_agent/testing/voice.py` is a test player that says what is appended to a file (`party|text`, `whisper:Name|text`).
