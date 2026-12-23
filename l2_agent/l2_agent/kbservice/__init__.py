"""
The knowledge service: one process holds the game's reference tables (the datapack's Parquet files, DuckDB for the
language model's look-ups) and answers the agents over a Unix socket or TCP (:mod:`.server`, :mod:`.client`).

An agent keeps only what it asks every second (:mod:`.localref`: the item and NPC columns its play reads); the rest -
spawns, threats, merchants' lists, quests, teleports, skill trees - it asks for. See ``README.md``.
"""
