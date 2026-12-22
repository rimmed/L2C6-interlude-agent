"""
The mind of an agent: a slow planner (a person or a language model in a process of its own) that talks with the agent
through files and never holds it up.

The agent writes what happens (:mod:`events`) and how it stands (``status.json``) into ``mind/<account>/`` and reads the
commands from there (:mod:`port`). A command becomes a directive (:mod:`directives`): a mode the character keeps
(``hold``, ``party_play``, ``lead``, ``free``), a bias of the utility AI's options (``prefer`` / ``avoid``) or one action
done at the next safe moment (``go_to``, ``invite``, ``sit``, ...). Without a directive the character holds its spot and
defends itself, so it does not run off from the players it waits for. The fighting stays the combat model's.

The planner's side is the command line of :mod:`cli` (``python -m l2_agent.mind <account> status|wait|do|say|history``);
:mod:`recorder` keeps what it saw and decided as a data set.
"""
