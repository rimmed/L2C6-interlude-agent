# forkhost

One host process loads what every agent reads, then forks the agents, so they share those pages
(copy-on-write). Measured 2026-12-20 before login: forked child PSS 27 MB at 8 agents vs 227 MB for separate
processes; live separate agent 528 MB RSS, 405 MB with `ARROW_DEFAULT_MEMORY_POOL=system`.

- `Preloader` (preload.py): sets `ARROW_DEFAULT_MEMORY_POOL=system` before pyarrow is imported; imports the agent
  code and onnxruntime; datapack npc/item/skill; `Knowledge.preload()`; GeoMap index + water zones (module cache in
  geomap.py); ONNX bytes (module cache in l2_client/policy.py, used by `CombatPolicy` when present); `gc.freeze()`.
- `ForkHost` (host.py): Unix socket `checkpoints/agent/forkhost.sock`, JSON lines spawn/stop/list/shutdown,
  registry account -> pid, `waitpid(WNOHANG)` reaping, SIGTERM stops the children. Single-threaded (safe fork).
- `ChildBoot` (child.py): setsid, closes the host's sockets, log `checkpoints/agent/logs/<account>.log` on fd 1/2,
  default signals, reseeds random/numpy, comm `l2a:<account>`, clears root log handlers, `__main__.main(argv)`,
  `os._exit`.
- `ForkHostClient` (client.py) + CLI `python -m l2_agent.forkhost serve|spawn|stop|list`.
- Outside: `fleet.py` uses `Preloader`; `testing/llm_load.py start|stop --forkhost`, monitor finds agents by the pid
  in `mind/<account>/agent.json` and adds a PSS column.

Use (from ``l2_agent/``)::

    python -m l2_agent.forkhost serve            # preload, then wait (tmux)
    python -m l2_agent.forkhost spawn -- --account A --password P --agent NAME --mind
    python -m l2_agent.forkhost list | stop A | stop --all | shutdown
    python -m l2_agent.testing.llm_load start --forkhost   # the LLM load test with forked agents

``python -m l2_agent`` and ``l2_agent.fleet`` also set ``ARROW_DEFAULT_MEMORY_POOL=system`` (an explicit value is kept).
Tests: ``python -m unittest tests.test_forkhost``.

## Live measurement 2026-12-22 (10 agents ptyllm01-10, `--mind` + `lead` at plan.json places, 15 min, no LLM)

| | 10 separate processes (pool=system) | 10 forked from the host |
|---|---|---|
| PSS per agent, steady | 369 MB | 83 MB (93 MB with a tenth of the host's 101 MB) |
| USS per agent | 348 MB | 51 MB |
| RSS per agent (counts shared pages in full) | 515 MB | 357 MB |
| PSS of all 10 | 3686 MB | 831 + 101 (host) = 932 MB |
| container CPU, steady | 6.0 % | 4.6 % |
| Tracebacks / disconnects | 0 / 0 | 0 / 0 |
| pulls / adena gained | 184 / 187.7k | 332 / 249.2k |

Measured; the play numbers are not comparable one to one: the separate run came first, with the geodata cache in
/dev/shm empty (routes took ~12 s) and the characters walking to their places; the forked run started at the places.
Scripts and CSVs: ~/workspace/forktest/measure/.
