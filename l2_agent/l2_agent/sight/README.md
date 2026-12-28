# What an agent sees

A page that shows live what is around an agent, what it fights and why, and why it leaves the other monsters alone.

```
cd l2_agent
python -m l2_agent.sight                      # http://<this machine>:8070
python -m l2_agent.sight --state DIR --state OTHER_DIR   # agents started from several copies of the code
```

No password, for a home network. The page only shows: an agent cannot be led from it. An agent started before this code
does not answer.

* `verdict.py`: `Verdicts`, one per session. The code that chooses writes its reason down where it decides: `Fighter`
  (the rules around the model, the model's own weights), `PartyPlay._choose_pull`, `PartyFight` with `TargetChoice`,
  `RoomKeeper._nearest`. It has no say in the choice.
* `snapshot.py`: the picture of a moment; `writer.py`: writes it twice a second to `<state>/sight/<account>.json` while
  `<account>.watch` is fresh. Nobody watching costs one look at that file a second.
* `server.py`: touches the mark while somebody asks, keeps the last 10 minutes of whoever is watched, serves the page (`page.html`);
  `ground.py`: the relief, from the geodata.

A new reason: `verdicts.refuse(mob, "key", "who", now, **numbers)` and its words in `WHY` of `page.html`.
