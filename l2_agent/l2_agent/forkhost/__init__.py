"""
A host process that reads once what every agent reads (the datapack, the knowledge tables, the geodata index, the
combat model) and forks the agents from itself, so they share those pages instead of each holding its own copy.
See ``README.md``; command line: ``python -m l2_agent.forkhost serve|spawn|stop|list|shutdown``.

The names are imported on first use: ``preload.use_system_arrow_pool`` must be callable before pandas (and pyarrow
with it) is imported, which ``host`` does.
"""

from importlib import import_module

_WHERE = {"SOCKET": "host", "Child": "host", "ForkHost": "host", "ChildBoot": "child", "ForkHostClient": "client",
          "ForkHostError": "client", "Preloader": "preload", "use_system_arrow_pool": "preload"}
__all__ = sorted(_WHERE)


def __getattr__(name: str):
    if name in _WHERE:
        return getattr(import_module(f".{_WHERE[name]}", __name__), name)
    raise AttributeError(name)
