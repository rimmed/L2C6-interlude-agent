"""
The characters of a run on the levels 40-78 (``README.md``): who they are (:mod:`.people`), what they wear and carry
(:mod:`.kit`), what the crafters get (:mod:`.grants`), how they are made on the server (:mod:`.make`) and the clans
they begin with (:mod:`.clans`)::

    python -m l2_agent.testing.high_levels plan   high.json      # who, which class, where, in which clan (reads the names)
    python -m l2_agent.testing.high_levels trial  high.json      # a few of them with one clan: high-trial.json
    python -m l2_agent.testing.high_levels names  high.json      # new names for those taken since (reads)
    python -m l2_agent.testing.high_levels create high.json [--limit 2] [--only pthl001 ...] [--shard 0/4]   # the server
    python -m l2_agent.testing.high_levels clans  high.json [--only NAME]                       # the server
    python -m l2_agent.testing.high_levels check  high.json      # what the server's database holds (reads)

``create`` and ``clans`` write to the server and make a character a GM for the moment; both go on where they broke off.
The plan is what ``longrun run`` reads; the clans lie beside it in ``<plan>.clans.json``.
"""
