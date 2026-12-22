# The mind port

An outside decider (a local LLM, or a Claude Code session) steers one agent over files; the agent never waits for it.
The utility AI and the combat model keep playing; the mind sets a mode (`hold`, `party_play`, `lead`, `free`),
biases (`prefer`/`avoid` a step) and actions (invite, trade, go to, shop, private stores: `shop_open`, `shop_close`,
`shop_browse`, `shop_buy`, `shop_sell_to`, `deposit` (see `../market/README.md`), ...), and speaks in the chat.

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
$M say party "беру 2 справа" --why "..."
$M do '{"kind":"tune","args":{"pull_radius":1100}}' --why "..."
$M report                      # a summary of today
```

`watch` wakes the mind on: a player's chat line, an invitation, a trade request, a party member low on HP or dead,
the character's death, few supplies (shots below 500), a failed directive, a declined invitation, the stand-in going
shopping, the agent started or stopped. A Claude Code session runs it in the background
(`run_in_background`); its end is the wake-up. Run it again after each wake-up.

## When the mind drops out

The agent plays on by itself, as a player who stepped away:

* a party or whisper line without an answer of the mind for 60 s gets one `сек, афк`;
* invitations of friends (players of an earlier party, the mode's leader / healer) are taken at once, and a friend in
  sight without a party is invited again (every 2 min; not after it declined);
* out of shots (below 50) with no word of the mind for `self_supply_s` (5 min): it says so in the party, scrolls to
  a town, sells the loot, buys potions, scrolls and shots (up to `ss_buy_target`) and comes back to the spot;
* the mode goes on: in `party_play` it follows and guards the leader, in `lead` it keeps clearing near the healer.

To bring the mind back: read `$M status`, then `$M watch` from now on (the reader's cursor skips nothing: the events
since it last read come first). Nothing has to be restarted.

## Changing the play without a new login

* the numbers: `mind/<account>/tuning.json` or `do '{"kind":"tune",...}'` (keys in `tuning.py`), read within 2 s;
* the code of `party_play.py` / `healer.py`: reloaded between two steps of a mode when the file changed, the play
  is built anew;
* the code of `tuning.py`, `directives.py`, `chat.py`, `events.py` and `mind.py` itself (`hot.py`): looked at every
  3 s; a change ends the running step and is loaded before the next one (within a few seconds). The running objects
  keep their state and take the new methods; the event and directive counters go on. An attribute added in an
  `__init__` is missing on the old objects: give it a class-level default. The agent emits `reloaded {modules}`;
* a file that does not load leaves the old code playing (see the log);
* everything else (the session, the combat, the navigation, the character) needs a new login: warn the party, then
  one invitation.

## Chat

The game client shows Cyrillic but has no glyph for ґ/Ґ: the chat writes г/Г instead (tuning `chat_cyrillic` 0
writes all in Latin letters). The server drops a line longer
than 105 characters, so lines are cut at 100.

## The data

* `dataset/mind/<date>/<account>/obs.jsonl`: what the mind saw (each `status`, `wait`, `watch`);
* `.../decisions.jsonl`: each command with its `why`, the seconds since the last look, the backend and model;
* `checkpoints/agent/journal/<account>.jsonl`: the agent's actions and notes, with the directive they served;
* `checkpoints/agent/mind/<account>/events.jsonl`: the events, the heartbeats (level, exp, adena, shots, potions,
  kills) the report is made of.

## Backends (who decides)

`backend.py` puts any decider behind one interface, so the hand-driven loop above and a local LLM are the same step:

1. the status (`status.json`) and the new events (a reader's cursor) become chat messages: the rules (commands,
   chat limits) as `system`, the state and what happened since the last look as `user` (`build_prompt`);
2. a `Backend` answers with text (`decide(messages) -> str`);
3. `parse_answer` takes the first JSON object of it, `{"commands": [...]}` (`ANSWER_SCHEMA`, one JSON Schema per
   kind from `directives.py` and `tuning.py`), checks each command as the agent would and leaves the wrong ones out
   with their error; at most 5 commands per answer, `[]` = nothing to change;
4. `step(folder, backend, events, recorder)` appends the commands to `commands.jsonl` and writes the look and the
   decisions to the data set.

Backends, made by `from_config`:

| config | what it is |
|---|---|
| `{"backend": "cli", "argv": ["claude", "-p"]}` | a command line: prompt on stdin, answer on stdout (`claude -p`, `ollama run <model>`, a script) |
| `{"backend": "http", "url": "http://<host>:11434", "model": "<name>", "api": "ollama"}` | Ollama `/api/chat`, answer constrained by `format` = the schema |
| `{"backend": "http", "url": "http://<host>:8000", "model": "<name>", "api": "openai"}` | OpenAI-compatible `/v1/chat/completions` with `response_format` = the schema |

The HTTP backend is a stub: it builds the request and reads the answer, but sends only through a `transport` given to
it (`transport(url, body, timeout) -> dict`); without one `decide` raises `NotImplementedError`. Connecting and
testing a real model is a separate task.

The Claude Code session that drives an agent today is the `cli` loop done by hand (`status` / `watch` / `do`); its
decisions go to the same data set with `L2_MIND_BACKEND=claude-code`.
