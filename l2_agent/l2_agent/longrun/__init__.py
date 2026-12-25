"""
A run of many agents for many hours that nobody has to watch:

* :mod:`supervisor` - who is in the game (:class:`~.supervisor.RunSupervisor`): so many seats, an agent that has ended
  its session makes room for a rested one, one that crashed or hangs is started again;
* :mod:`launcher` - the processes of the agents and of their society, and what the machine has left;
* :mod:`report` - what the agents did with each other (:class:`~.report.RunReport`): parties, deals, stores, talk.

``python -m l2_agent.longrun run|report``, see ``README.md``.
"""
