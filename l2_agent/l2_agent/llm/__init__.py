"""
A local language model (Ollama) for the agents' words and plans, shared by the social layer and the planner.

* :mod:`config` - where the model is and how long each kind of request may take (``<STATE_DIR>/llm.json``, env);
* :mod:`client` - one ``/api/chat`` call, never raises;
* :mod:`scheduler` - a queue by priority (an event before a plan before a chat line) with a few requests in flight;
  a caller polls its ticket, nobody waits;
* :mod:`schema` - the JSON schema of the mind's commands, one branch per kind with its arguments;
* :mod:`prompts` - the messages for a plan, a reaction to an event and a chat line;
* :mod:`log` - every call with what it was shown, what came back and what the game got (the data set).

Nothing here knows the game client: the callers turn answers into port commands or chat lines.
"""
