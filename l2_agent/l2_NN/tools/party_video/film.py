"""
The frames into a video: several processes of low priority draw a run of them each. (Apart from ``__main__``: a process
started anew cannot find what is defined there.)
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from .camera import Camera
from .floor import Floor
from .log import PartyLog
from .painter import HEIGHT, WIDTH, Painter, skia


@dataclass(frozen=True)
class Job:
    """What to draw; each process reads the log and the floor on its own."""

    log: str
    floor: str
    names: tuple[str, ...]
    player: str | None
    t0: float
    t1: float
    speed: float
    fps: int
    tz: str
    zoom: int

    @property
    def frames(self) -> int:
        return max(1, round((self.t1 - self.t0) / self.speed * self.fps))

    def painter(self) -> Painter:
        log, floor = PartyLog.load(self.log, list(self.names)), Floor.load(self.floor)
        camera = Camera(log, floor, self.t0, self.t1, Painter.view(self.zoom), self.speed)
        return Painter(log, floor, camera, self.t0, self.speed, self.player, self.tz, self.zoom)


def parts(frames: int, jobs: int) -> list[tuple[int, int]]:
    """The frames in ``jobs`` runs of nearly the same length."""
    jobs = min(jobs, frames)
    return [(frames * i // jobs, frames * (i + 1) // jobs) for i in range(jobs)]


def encode(job: Job, first: int, last: int, out: str) -> str:
    """Draw the frames from ``first`` up to ``last`` into a video of their own."""
    painter = job.painter()
    pixels = np.zeros((HEIGHT, WIDTH, 4), np.uint8)
    info = skia.ImageInfo.Make(WIDTH, HEIGHT, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
    surface = skia.Surface.MakeRasterDirect(info, pixels)
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{WIDTH}x{HEIGHT}",
         "-r", str(job.fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-threads", "1",
         "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)
    try:
        for i in range(first, last):
            painter.draw(surface.getCanvas(), job.t0 + i * job.speed / job.fps)
            ffmpeg.stdin.write(pixels)
    finally:
        ffmpeg.stdin.close()
        code = ffmpeg.wait()
    if code:
        raise RuntimeError(f"ffmpeg ended with {code}")
    return out


def video(job: Job, out: Path, jobs: int) -> None:
    """Draw all the frames in several processes and join them without encoding again."""
    with tempfile.TemporaryDirectory() as tmp:
        runs = parts(job.frames, jobs)
        with ProcessPoolExecutor(len(runs), mp_context=get_context("spawn"), initializer=os.nice, initargs=(10,)) as pool:
            drawn = [pool.submit(encode, job, a, b, f"{tmp}/{i:03d}.mp4") for i, (a, b) in enumerate(runs)]
            files = [d.result() for d in drawn]
        listed = Path(tmp) / "parts.txt"
        listed.write_text("".join(f"file '{f}'\n" for f in files))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listed),
                        "-c", "copy", "-movflags", "+faststart", str(out)], check=True)


def still(job: Job, t: float, out: Path) -> None:
    """One frame as a PNG."""
    surface = skia.Surface(WIDTH, HEIGHT)
    job.painter().draw(surface.getCanvas(), t)
    surface.makeImageSnapshot().save(str(out), skia.kPNG)
