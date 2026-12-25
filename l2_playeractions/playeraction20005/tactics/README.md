# Extracts of game 20005 for the tactics

Agents' own records, 2026-12-25 18:50:41-19:40:00 UTC (`time` is unix time; the account names are taken out).

* `<Name>.journal.jsonl`: the kinds `tactic`, `lure`, `room_order`, `target`, `room_fight`, `retreat`
* `<Name>.log`: the lines "Tactic for room", "Lures", "Pulls", "Keeps room", "Stays in room", "Leads the party"
* two moments the tactic refused room 7 and the tank pulled there all the same, 18:51:10-18:51:40 and 19:08:46-19:09:20:
  * `Drelvath.windows.log`, `Drelvath.windows.journal.jsonl`: everything the agent wrote
  * `windows.server.log`: the server's lines of the three characters: HP and MP of each, who of the party is how far
    (`party`), monsters near (`env`), P.Def (`STATS ... pdef`), buffs as they come and go (`EFFECT`)

The full list of the buffs at a moment is not in the records.
