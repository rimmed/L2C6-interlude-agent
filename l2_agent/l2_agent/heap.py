"""
Gives the memory that is free inside the process back to the system.

What logging in and a big answer took is freed again, but glibc keeps it for later: 16 of 88 MB after half an hour of
play (2026-12-31), times every agent of the machine. ``malloc_trim`` returns the free pages; it takes some milliseconds,
so it is called only when enough has gathered.
"""

from __future__ import annotations

import ctypes
import logging

log = logging.getLogger(__name__)

#: seconds from one look to the next (the first look is the first tick, right after the log-in)
LOOK_S = 120.0
#: free bytes worth giving back
ENOUGH = 4 * 2**20


class _Mallinfo2(ctypes.Structure):
    _fields_ = [(name, ctypes.c_size_t) for name in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks",
                                                     "uordblks", "fordblks", "keepcost")]


class HeapKeeper:
    """Hangs on the session's tickers (:meth:`tick`). Where the C library is not glibc 2.33 or newer it does nothing."""

    def __init__(self, look_s: float = LOOK_S, enough: int = ENOUGH):
        self.look_s, self.enough = look_s, enough
        self._next = float("-inf")
        #: of :meth:`free`, what is given back already
        self._left = 0
        try:
            libc = ctypes.CDLL(None)
            self._info, self._trim = libc.mallinfo2, libc.malloc_trim
            self._info.restype = _Mallinfo2
            self._trim.argtypes = [ctypes.c_size_t]
        except (AttributeError, OSError):
            self._info = self._trim = None

    def free(self) -> int:
        """Bytes the process holds and does not use."""
        return self._info().fordblks if self._info else 0

    def tick(self, now: float) -> None:
        if now < self._next or self._trim is None:
            return
        self._next = now + self.look_s
        self.keep()

    def keep(self) -> bool:
        """
        Give the free memory back if enough has gathered. What was given back still counts as free until it is used
        again, so only what came since then is counted.
        """
        free = self.free()
        self._left = min(self._left, free)
        if free - self._left < self.enough:
            return False
        self._trim(0)
        self._left = self.free()
        log.debug("Heap: %.1f MB were free, given back", free / 2**20)
        return True
