# A long run of many agents

Keeps a number of agents in the game for hours without anybody watching, and tells afterwards what they did with each
other.

```
python -m l2_agent.kbservice serve                      # once per machine
python -m l2_agent.longrun run plan.json --online 100 --hours 10 -- --llm --plan
python -m l2_agent.longrun report                       # the last run again (or give its folder)
```

Run it from the folder whose `checkpoints/agent` holds the agents' state (the load test's `rundir`). `plan.json` is a
list with `account` and `name`; the characters must exist on the server, nothing here creates or changes them.

* **Who plays** (`supervisor.py`). `--online` seats, filled one login after another. The plan may hold more agents
  than seats: who ends its session is followed by one that has rested. With nobody rested the one longest in bed
  comes back after at least 20 minutes.
* **When a session ends** (`society/session_plan.py`, the society's `--sessions`). After the persona's stamina
  (2-10 h, `--session-scale` shortens it for tests) the agent says goodbye, leaves its party, takes its loot to the
  nearest market, leaves an offline store and is gone; with nothing to sell, or when that fails, it logs out.
* **What goes wrong**. A crashed agent comes back after 20 s, doubled with each crash within an hour; its seat is kept
  meanwhile. After 8 it is left out for half an hour. One whose status stands still for 10 minutes is stopped and
  started again. Below 2 GB of memory or disk nobody enters.
* **The end**. After `--hours`, on Ctrl-C or SIGTERM, everybody gets `log_out`; who has not left after 90 s is stopped.
* **The report** (`report.py`). `checkpoints/agent/longrun/<start>/run.jsonl` holds what the supervisor did and a
  sample of the machine a minute, `report.md` the parties (share of the time, sizes, durations), deals, stores, chat,
  deaths and crashes.

The society restarted in the middle of a run forgets who talked with whom at that moment and begins the sessions anew
(a tired agent still goes to bed: the tiredness is kept by the agent).
