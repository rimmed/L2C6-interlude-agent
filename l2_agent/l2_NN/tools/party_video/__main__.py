"""
Make a video of a party's game from its ``playeraction`` log: the characters and the monsters as circles over the floor of
the server's geodata, sped up.

Run from ``l2_agent/``, needs ffmpeg and ``uv sync --group video``::

    python -m l2_NN.tools.party_video ../l2_playeractions/playeraction20005.log --out party.mp4 --player Urkesh
    python -m l2_NN.tools.party_video LOG --out party.mp4 --from 18:50:52 --to 19:08 --speed 10
    python -m l2_NN.tools.party_video LOG --out frame.png --still 18:58:44

The geodata is read from ``l2jc6_geodata.parquet``. On a machine without it draw from a kept floor: ``--save-floor F.npz``
where the geodata is, ``--floor F.npz`` where the video is made. The frames are drawn by several processes of low priority;
``--jobs`` says how many. The times of the options are those of the log (UTC), the clock of the video is that of ``--tz``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .floor import Floor
from .log import PartyLog


def moment(text: str, start: float) -> float:
    """``HH:MM[:SS]`` of the log: the first such time not before the day's log begins (it may go past midnight)."""
    clock = datetime.strptime(text, "%H:%M:%S" if text.count(":") == 2 else "%H:%M")
    begin = datetime.fromtimestamp(start, UTC)
    t = begin.replace(hour=clock.hour, minute=clock.minute, second=clock.second, microsecond=0)
    return (t + timedelta(days=1) if t < begin.replace(microsecond=0) else t).timestamp()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m l2_NN.tools.party_video", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log")
    ap.add_argument("--out", type=Path, help="the video (.mp4), or the picture (.png) with --still")
    ap.add_argument("--names", nargs="+", default=[], help="only these characters, in this order (default: all, at most 9)")
    ap.add_argument("--player", help="the live player's character; the others are marked as agents")
    ap.add_argument("--from", dest="start", metavar="HH:MM[:SS]", help="default: when all of the characters are there")
    ap.add_argument("--to", dest="end", metavar="HH:MM[:SS]")
    ap.add_argument("--speed", type=float, default=5.0, help="times faster than the game (default 5)")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--zoom", type=int, default=11, help="pixels of a cell of the geodata, 16 units (default 11)")
    ap.add_argument("--tz", default="Europe/Kyiv", help="time zone of the clock in the video (default Europe/Kyiv)")
    ap.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="processes (default: up to 4)")
    ap.add_argument("--still", metavar="HH:MM[:SS]", help="one frame instead of a video")
    ap.add_argument("--floor", help="a floor kept by --save-floor, instead of the geodata")
    ap.add_argument("--save-floor", metavar="NPZ", help="keep the floor here")
    args = ap.parse_args(argv)
    if args.out is None and args.save_floor is None:
        ap.error("nothing to do: --out or --save-floor")
    if args.speed <= 0 or args.fps <= 0 or args.zoom <= 0 or args.jobs <= 0:
        ap.error("--speed, --fps, --zoom and --jobs are above zero")
    if args.out is not None and args.still is None and shutil.which("ffmpeg") is None:
        ap.error("ffmpeg is not installed")
    try:
        log = PartyLog.load(args.log, args.names)
        if args.player is not None and args.player not in log.names:
            raise ValueError(f"no {args.player} in the log; there are {', '.join(log.names)}")
        t0 = moment(args.start, log.start) if args.start else min(max(log.tracks[n].times[0] for n in log.names), log.end)
        t1 = moment(args.end, log.start) if args.end else log.end
        if t1 <= t0:
            raise ValueError("the end is not after the start")
        if args.floor:
            floor = Floor.load(args.floor)
        else:
            from l2_agent.geomap import GeoMap

            floor = Floor.under(GeoMap(), (p for n in log.names for p in log.tracks[n].places))
    except (ValueError, OSError) as e:
        sys.exit(str(e))
    if args.save_floor:
        floor.save(args.save_floor)
    if args.out is None:
        return
    try:
        from .film import Job, still, video  # not needed to keep a floor
    except ImportError as e:
        sys.exit(str(e))
    with tempfile.TemporaryDirectory() as tmp:
        kept = f"{tmp}/floor.npz"
        floor.save(kept)
        job = Job(args.log, kept, tuple(log.names), args.player, t0, t1, args.speed, args.fps, args.tz, args.zoom)
        try:
            if args.still:
                still(job, moment(args.still, log.start), args.out)
            else:
                print(f"{job.frames} frames, {job.frames / job.fps / 60:.1f} min of video", file=sys.stderr)
                video(job, args.out, args.jobs)
        except ValueError as e:
            sys.exit(str(e))
    print(args.out)


if __name__ == "__main__":
    main()
