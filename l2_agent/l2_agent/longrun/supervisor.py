"""
Who is in the game during a long run (:class:`RunSupervisor`). There are ``online`` seats for a pool of agents. An
agent whose process ends with 0 has ended its session (:mod:`l2_agent.society.session_plan`) and rests; the one who
has rested longest takes its seat. One that crashed comes back after a pause that grows with each crash, one whose
status stands still is stopped and started again. The society runs beside them and is kept alive as well.

It starts and stops only its own processes, and tells the agents nothing but the logout at the end of the run.
Everything it does is a line in ``run.jsonl``, for the report.
"""

from __future__ import annotations

import json
import logging
import random
import signal
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..mind.port import append_line, mind_dir
from ..store.rawjournal import day_of
from .launcher import Launcher, Player
from .ramp import Ramp

log = logging.getLogger(__name__)

#: seconds between two logins
STAGGER_S = 4.0
#: hours a player rests after a session (median); with an empty seat and nobody rested, this long at least
REST_H, LEAST_REST_S = 8.0, 1200.0
#: the pause after a crash, doubled with each more within CRASHES_S, at most; after so many it is left out for a while
CRASH_S, CRASH_MOST_S, CRASHES_S, CRASHES, LEFT_OUT_S = 20.0, 600.0, 3600.0, 8, 1800.0
#: no new status for so long (from the start: with the login and the data read): it hangs
HANGS_S = 600.0
#: nobody is started with less than this left (MB)
LEAST_MEMORY_MB, LEAST_DISK_MB = 2048, 2048
#: with less memory than this left an agent a minute is sent to bed, the one that has played longest first (MB)
SHED_MB = 3500
#: the machine is looked at this often
SAMPLE_S = 60.0
#: the logs of the day before are put away after midnight; when that went wrong, again after so long
TIDY_AGAIN_S = 3600.0
#: at the end: for the agents to log out, then for a signal to work
LOGOUT_S, SIGNAL_S = 90.0, 15.0


@dataclass
class Seat:
    """One agent of the pool and how its process is doing."""

    player: Player
    process: object | None = None
    started: float = 0.0
    #: not before this (a rest, a pause after a crash)
    after: float = 0.0
    ended: float = 0.0
    crashes: list[float] = field(default_factory=list)
    #: stopped by us because it hung
    stopped_at: float = 0.0
    resting: bool = False


class RunSupervisor:
    """Keeps ``online`` of ``players`` in the game; :meth:`run` until the hours are over, :meth:`step` from a test."""

    def __init__(self, players: list[Player], online: int, launcher: Launcher, folder: Path,
                 rng: random.Random | None = None, mind_root: Path | None = None, rest_h: float = REST_H,
                 now: float | None = None, ramp: Ramp | None = None):
        self.launcher = launcher
        self.most = min(online, len(players))
        self.ramp = ramp
        self.rng = rng or random.Random()
        self.mind_root = mind_root
        self.rest_h = rest_h
        self.path = folder / "run.jsonl"
        #: a number in this file is how many may play, whatever the ramp says (by hand, while the run goes on)
        self.by_hand = folder / "online.txt"
        folder.mkdir(parents=True, exist_ok=True)
        self.seats = [Seat(p) for p in players]
        self.rng.shuffle(self.seats)
        self.society = None
        self._society_after = 0.0
        self._next_start = self._next_sample = 0.0
        self._short = ""
        self.tidying = None
        #: the day the logs were put away last, and when it may be tried again
        self._tidied, self._tidy_after = "", 0.0
        self.note("run", now, online=self.most, pool=len(players), players=[[p.account, p.name] for p in players])

    def note(self, kind: str, now: float | None = None, **fields) -> None:
        append_line(self.path, {"time": round(time.time() if now is None else now, 1), "kind": kind, **fields})
        if kind != "sample":
            log.info("%s %s", kind, json.dumps({k: v for k, v in fields.items() if k != "players"}, ensure_ascii=False))

    @property
    def online(self) -> int:
        """How many may be in the game now."""
        try:
            return min(int(self.by_hand.read_text()), self.most)
        except (OSError, ValueError):
            return min(self.ramp.target, self.most) if self.ramp is not None else self.most

    @property
    def playing(self) -> list[Seat]:
        return [s for s in self.seats if s.process is not None]

    # ------------------------------------------------------------------

    def step(self, now: float) -> None:
        self._keep_society(now)
        self._keep_logs(now)
        for seat in self.playing:
            self._look_at(seat, now)
        if now >= self._next_sample:
            self._next_sample = now + SAMPLE_S
            self._sample(now)
        if now >= self._next_start and not self._short and len(self.playing) + self._kept(now) < self.online:
            seat = self._next(now)
            if seat is not None:
                self._next_start = now + STAGGER_S
                self._start(seat, now)

    def run(self, until: float, every_s: float = 1.0, count_from: int = 0, hours: float = 0.0) -> None:
        """
        Until the time ``until``, Ctrl-C or SIGTERM; then everybody logs out. With ``count_from`` the end is ``hours``
        after so many are in the game for the first time (``until`` at the latest).
        """
        def stop(_signum, _frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, stop)
        try:
            while time.time() < until:
                self.step(time.time())
                if count_from and len(self.playing) >= count_from:
                    count_from, until = 0, time.time() + hours * 3600.0
                    self.note("counting", online=len(self.playing), until=round(until))
                time.sleep(every_s)
        except KeyboardInterrupt:
            log.info("Stopped before the end")
        finally:
            self.finish()

    # ------------------------------------------------------------------

    def _keep_society(self, now: float) -> None:
        if self.society is not None:
            code = self.society.poll()
            if code is None:
                return
            self.society, self._society_after = None, now + CRASH_S
            self.note("society_ended", now, code=code)
        if now >= self._society_after:
            self.society = self.launcher.society([s.player for s in self.seats])
            self.note("society_started", now)

    def _keep_logs(self, now: float) -> None:
        """Once at the start and once after every midnight."""
        if self.tidying is not None:
            code = self.tidying.poll()
            if code is None:
                return
            self.tidying = None
            if code:
                self._tidied, self._tidy_after = "", now + TIDY_AGAIN_S
                self.note("logs_not_tidied", now, code=code)
        today = day_of(now)
        if today != self._tidied and now >= self._tidy_after:
            self._tidied, self.tidying = today, self.launcher.tidy()

    def _kept(self, now: float) -> int:
        """Seats kept for those who crashed and come back in a moment: their party waits for them."""
        return sum(s.process is None and s.after > now and 0 < len(s.crashes) < CRASHES for s in self.seats)

    def _next(self, now: float) -> Seat | None:
        """Who enters: a crashed one whose pause is over, then a rested one; else who has rested longest."""
        free = [s for s in self.seats if s.process is None]
        ready = [s for s in free if s.after <= now]
        if ready:
            return min(ready, key=lambda s: (not s.crashes, s.resting, s.ended))
        tired = [s for s in free if s.resting and now - s.ended >= LEAST_REST_S]
        return min(tired, key=lambda s: s.ended) if tired else None

    def _start(self, seat: Seat, now: float) -> None:
        seat.process, seat.started, seat.stopped_at, seat.resting = self.launcher.agent(seat.player), now, 0.0, False
        self.note("started", now, account=seat.player.account, name=seat.player.name)

    def _look_at(self, seat: Seat, now: float) -> None:
        code = seat.process.poll()
        if code is None:
            if seat.stopped_at:
                if now - seat.stopped_at > SIGNAL_S:
                    seat.process.kill()
            elif now - max(self._status_at(seat), seat.started) > HANGS_S:
                self.note("hangs", now, account=seat.player.account)
                seat.stopped_at = now
                seat.process.terminate()
            return
        seat.process, seat.ended = None, now
        minutes = round((now - seat.started) / 60.0, 1)
        if code == 0 and not seat.stopped_at:
            seat.resting, seat.crashes = True, []
            seat.after = now + self.rest_h * 3600.0 * self.rng.lognormvariate(0.0, 0.25)
            self.note("session_over", now, account=seat.player.account, minutes=minutes)
            return
        seat.crashes = [t for t in seat.crashes if now - t < CRASHES_S] + [now]
        n = len(seat.crashes)
        pause = LEFT_OUT_S if n >= CRASHES else min(CRASH_S * 2 ** (n - 1), CRASH_MOST_S)
        seat.after = now + pause
        self.note("crashed", now, account=seat.player.account, code=code, minutes=minutes, times=n, pause_s=pause)

    def _status_at(self, seat: Seat) -> float:
        try:
            return (mind_dir(seat.player.account, self.mind_root) / "status.json").stat().st_mtime
        except OSError:
            return 0.0

    def _sample(self, now: float) -> None:
        pids = [s.process.pid for s in self.playing] + ([self.society.pid] if self.society is not None else [])
        m = self.launcher.machine(pids)
        short = "memory" if m.available_mb < LEAST_MEMORY_MB else "disk" if m.disk_mb < LEAST_DISK_MB else ""
        if short != self._short:
            self._short = short
            self.note("short", now, of=short or "nothing")
        self.note("sample", now, online=len(self.playing), rss_mb=m.rss_mb, available_mb=m.available_mb,
                  disk_mb=m.disk_mb, load1=round(m.load1, 2), cpu_idle=round(m.cpu_idle, 3), target=self.online)
        if self.ramp is not None and m.total_mb:
            judged = self.ramp.look(now, len(self.playing), m.available_mb, m.total_mb, m.cpu_idle)
            if judged:
                self.note("ramp", now, **judged)
        if m.available_mb < SHED_MB and self.playing:
            seat = min(self.playing, key=lambda s: s.started)
            self.note("shed", now, account=seat.player.account, available_mb=m.available_mb)
            self._log_out(seat, "the machine has no memory left")

    # ------------------------------------------------------------------

    def finish(self, logout_s: float = LOGOUT_S) -> None:
        """The end of the run: the agents log out, who does not is stopped, the society goes last."""
        self.note("ending", online=len(self.playing))
        for seat in self.playing:
            self._log_out(seat, "the run is over")
        self._wait(logout_s)
        for how in ("terminate", "kill"):
            for seat in self.playing:
                getattr(seat.process, how)()
            self._wait(SIGNAL_S)
        if self.society is not None and self.society.poll() is None:
            self.society.terminate()
        self.note("run_over", left=[s.player.account for s in self.playing])

    def _log_out(self, seat: Seat, why: str) -> None:
        folder = mind_dir(seat.player.account, self.mind_root)
        folder.mkdir(parents=True, exist_ok=True)  # an agent just started may not have made it yet
        append_line(folder / "commands.jsonl",
                    {"id": f"r{uuid.uuid4().hex[:8]}", "kind": "log_out", "args": {}, "why": why})

    def _wait(self, seconds: float) -> None:
        until = time.time() + seconds
        while self.playing and time.time() < until:
            for seat in self.playing:
                if seat.process.poll() is not None:
                    self.note("logged_out", account=seat.player.account, code=seat.process.poll(),
                              minutes=round((time.time() - seat.started) / 60.0, 1))
                    seat.process = None
            time.sleep(0.2)
