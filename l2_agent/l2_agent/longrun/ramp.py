"""
How many agents of a run may be in the game (:class:`Ramp`): it begins with few and grows step by step, as long as the
machine keeps its reserve.

A step is judged once it has been full for ``hold_s``: from what the machine has left now it works out what the next one
will leave. Below ``keep_memory`` or ``keep_cpu`` (shares of the whole) it stays where it is, for the rest of the run.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: a step counts as full with this share of its agents in the game (some rest, some have just crashed)
FULL = 0.97


@dataclass
class Ramp:
    """The steps and what must stay free; :meth:`look` a minute, :attr:`target` is how many may play now."""

    steps: list[int]
    hold_s: float = 900.0
    keep_memory: float = 0.25
    keep_cpu: float = 0.30
    #: memory to leave besides, for others on the machine who have not come yet (MB)
    spare_mb: int = 0
    at: int = 0
    stopped: bool = False
    _since: float = 0.0
    _seen: list[tuple[float, float]] = field(default_factory=list)
    #: what was left before anybody came: (free share of the memory, idle share of the processor)
    _empty: tuple[float, float] | None = None

    @property
    def target(self) -> int:
        return self.steps[self.at]

    def look(self, now: float, online: int, available_mb: int, total_mb: int, cpu_idle: float) -> dict | None:
        """
        What the machine has left while ``online`` play. Returns a line for the run's log when a step was judged.
        """
        free = (available_mb - self.spare_mb) / max(total_mb, 1)
        if self._empty is None:
            self._empty = (free, cpu_idle)
        if self.stopped or self.at + 1 >= len(self.steps):
            return None
        if online < FULL * self.target:
            self._since, self._seen = 0.0, []
            return None
        self._since = self._since or now
        self._seen.append((free, cpu_idle))
        if now - self._since < self.hold_s:
            return None
        # the memory as it is at the end (it grows), the processor as it was on the average
        memory, cpu = self._seen[-1][0], sum(c for _, c in self._seen) / len(self._seen)
        up, grow = self.steps[self.at + 1], self.steps[self.at + 1] - self.target
        next_memory = memory - grow * max(self._empty[0] - memory, 0.0) / online
        next_cpu = cpu - grow * max(self._empty[1] - cpu, 0.0) / online
        ok = next_memory >= self.keep_memory and next_cpu >= self.keep_cpu
        line = {"agents": self.target, "memory_left": round(memory, 3), "cpu_left": round(cpu, 3), "next": up,
                "next_memory": round(next_memory, 3), "next_cpu": round(next_cpu, 3), "goes_on": ok}
        if ok:
            self.at, self._since, self._seen = self.at + 1, 0.0, []
        else:
            self.stopped = True
        return line
