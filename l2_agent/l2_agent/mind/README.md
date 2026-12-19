# The mind port

An outside decider (a local LLM, or a Claude Code session) steers one agent over files; the agent never waits for it.
The utility AI and the combat model keep playing; the mind sets a mode (`hold`, `party_play`, `lead`, `free`),
biases (`prefer`/`avoid` a step) and actions (invite, trade, go to, shop, ...), and speaks in the chat.

All commands are run from `l2_agent/` (the agent's `checkpoints/agent` is relative).

## Start the agent

```
tmux new-session -d -s bramwell ".venv/bin/python -m l2_agent --account ptykn01 --password ptykn01pw \
    --agent Bramwell --mind 2>&1 | tee -a checkpoints/agent/logs/bramwell_mind.log"
```

Without a directive it holds its spot (fights back, guards its party, rests).

## The mind's loop

```
export L2_MIND_BACKEND=claude-code L2_MIND_MODEL=<model id>      # for the data set
M=".venv/bin/python -m l2_agent.mind ptykn01"
$M status                      # the whole state (~40 lines)
$M watch --timeout 3600        # blocks until something needs the mind, prints it
$M do '{"kind":"lead","args":{"healer":"Seliora"}}' --why "..."
$M say party "beru 2 sprava" --why "..."
$M do '{"kind":"tune","args":{"pull_radius":1100}}' --why "..."
$M report                      # a summary of today
```

`watch` wakes the mind on: a player's chat line, an invitation, a trade request, a party member low on HP or dead,
the character's death, few supplies (shots below 500), a failed directive, a declined invitation, the stand-in going
shopping, the agent started or stopped. A Claude Code session runs it in the background
(`run_in_background`); its end is the wake-up. Run it again after each wake-up.

## When the mind drops out

The agent plays on by itself, as a player who stepped away:

* a party or whisper line without an answer of the mind for 60 s gets one `sek, afk`;
* invitations of friends (players of an earlier party, the mode's leader / healer) are taken at once, and a friend in
  sight without a party is invited again (every 2 min; not after it declined);
* out of shots (below 50) with no word of the mind for `self_supply_s` (5 min): it says so in the party, scrolls to
  a town, sells the loot, buys potions, scrolls and shots (up to `ss_buy_target`) and comes back to the spot;
* the mode goes on: in `party_play` it follows and guards the leader, in `lead` it keeps clearing near the healer.

To bring the mind back: read `$M status`, then `$M watch` from now on (the reader's cursor skips nothing: the events
since it last read come first). Nothing has to be restarted.

## Changing the play without a new login

* the numbers: `mind/<account>/tuning.json` or `do '{"kind":"tune",...}'` (keys in `tuning.py`), read within 2 s;
* the code of `party_play.py`: reloaded between two steps of a mode (at most 2 min) when the file changed;
  a file that does not load leaves the old code playing (see the log);
* everything else (the mind, the session, the combat) needs a new login: warn the party, then one invitation.

## Chat

The game client shows no Cyrillic: the chat writes Cyrillic in Latin letters itself. The server drops a line longer
than 105 characters, so lines are cut at 100.

## The data

* `dataset/mind/<date>/<account>/obs.jsonl`: what the mind saw (each `status`, `wait`, `watch`);
* `.../decisions.jsonl`: each command with its `why`, the seconds since the last look, the backend and model;
* `checkpoints/agent/journal/<account>.jsonl`: the agent's actions and notes, with the directive they served;
* `checkpoints/agent/mind/<account>/events.jsonl`: the events, the heartbeats (level, exp, adena, shots, potions,
  kills) the report is made of.
