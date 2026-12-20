# forkhost (WIP: structure only, no code yet)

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

Left: the code, unit tests (host/client with a fake child main), live test 10 agents ptyllm01-10 ~15 min
(PSS/USS per agent and total, errors, pulls/adena, CPU), compared with 10 separate processes.
