"""What every agent reads at its start, read in the host before the forks."""

from __future__ import annotations

import gc
import logging
import os
import sys
import time
from pathlib import Path

log = logging.getLogger(__name__)

ARROW_POOL_ENV = "ARROW_DEFAULT_MEMORY_POOL"
#: the agent's ``--model`` default (relative to ``l2_agent/``, the agents' working directory)
DEFAULT_MODEL = Path("checkpoints/agent/combat_policy.onnx")
#: a short walk near Gludio for the path finder's first run (its numba code loads then, before the forks)
WARM_WALK = ((39011, 121175, -1932), (39400, 121500, -1932))


def use_system_arrow_pool() -> bool:
    """
    Have pyarrow use the system allocator: its default (mimalloc) keeps about 120 MB of an agent after the tables are
    read (measured 528 -> 405 MB RSS for one live agent). Works only before pyarrow is imported: ``False`` if too late.
    An explicit ``ARROW_DEFAULT_MEMORY_POOL`` in the environment is kept.
    """
    os.environ.setdefault(ARROW_POOL_ENV, "system")
    if "pyarrow" in sys.modules:
        log.warning("pyarrow was imported before %s was set: the pool is its default", ARROW_POOL_ENV)
        return False
    return True


class Preloader:
    """Reads the shared data; :meth:`load` ends with ``gc.freeze()`` so the forks don't copy those objects' pages."""

    def __init__(self, model: Path | str | None = DEFAULT_MODEL, geodata: bool = True, knowledge: bool = True,
                 datapack: bool = True):
        self.model = Path(model) if model is not None else None
        self.geodata = geodata
        self.knowledge = knowledge
        self.datapack = datapack
        #: step -> seconds it took
        self.timings: dict[str, float] = {}

    def load(self) -> dict[str, float]:
        use_system_arrow_pool()
        self._step("code", self._code)
        if self.datapack:
            self._step("datapack", self._datapack)
        if self.knowledge:
            self._step("knowledge", self._knowledge)
        if self.geodata:
            self._step("geodata", self._geodata)
        if self.model is not None:
            self._step("model", self._model)
        gc.collect()
        gc.freeze()
        log.info("Preloaded: %s", ", ".join(f"{k} {v:.1f}s" for k, v in self.timings.items()))
        return self.timings

    def _step(self, name: str, fn) -> None:
        started = time.perf_counter()
        fn()
        self.timings[name] = time.perf_counter() - started

    @staticmethod
    def _code() -> None:
        from .. import __main__, agent  # noqa: F401 - the agent's modules
        try:
            import onnxruntime  # noqa: F401
        except ImportError:  # the scripted bot runs without it
            pass

    @staticmethod
    def _datapack() -> None:
        from l2_client.tools.data import item_data, npc_data, skill_data

        from ..session import DATAPACK

        npc_data.load_npc_names(str(DATAPACK / "npcs"))
        item_data.load_item_data(str(DATAPACK / "items"))
        skill_data.load_skill_data(str(DATAPACK / "skills"))

    @staticmethod
    def _knowledge() -> None:
        from ..knowledge import Knowledge

        Knowledge.shared().preload()

    @staticmethod
    def _geodata() -> None:
        from ..agent import GEODATA
        from ..geomap import GeoMap
        from ..knowledge import Point

        if not GEODATA.exists():
            return
        geo = GeoMap()  # the index and the water zones stay in geomap's cache for the agents' maps
        try:
            geo.find_path(Point(*WARM_WALK[0]), Point(*WARM_WALK[1]))
        except Exception:  # noqa: BLE001 - only a warm-up
            log.exception("Path finder warm-up failed")

    def _model(self) -> None:
        from l2_client.policy import preload_model

        if self.model.is_file():
            preload_model(self.model)
        else:
            log.warning("No combat model at %s: each agent reads its own", self.model)
