from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .. import crowd, server
from . import __doc__ as about
from . import clans, make, people


def _read(file: Path):
    return people.load(json.loads(file.read_text(encoding="utf-8")),
                       json.loads(_clans(file).read_text(encoding="utf-8")))


def _write(file: Path, everybody, seeds) -> None:
    for path, rows in zip((file, _clans(file)), people.dump(everybody, seeds)):
        path.write_text(json.dumps(rows, indent=1), encoding="utf-8")


def _clans(file: Path) -> Path:
    return file.with_suffix(".clans.json")


def _each(what, work) -> int:
    """Each of ``what`` (name, thing) in turn; a second run mends what failed, three failures end this one."""
    failed = 0
    for name, thing in what:
        try:
            print(f"{name}: {work(thing)}", flush=True)
        except Exception as exc:  # noqa: BLE001 - the next one
            failed += 1
            print(f"{name}: FAILED {type(exc).__name__} {exc}", flush=True)
            if failed >= 3:
                print("three failures: stopped", flush=True)
                break
    return int(bool(failed))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.testing.high_levels", description=about,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=("plan", "trial", "names", "create", "clans", "check"))
    p.add_argument("file", type=Path)
    p.add_argument("--limit", type=int, default=0, help="create: only the first so many")
    p.add_argument("--only", nargs="*", default=[], help="create: these accounts; clans: these names")
    p.add_argument("--shard", default="0/1", help="create: K/N, every N-th from the K-th on (several at once)")
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    if args.cmd == "plan":
        if args.file.exists():
            p.error(f"{args.file} is there already")
        from ...geomap import GeoMap  # noqa: PLC0415

        taken = set(server.sql("SELECT char_name FROM characters").split())
        _write(args.file, *people.plan(taken=taken, ground=GeoMap().height_near,
                                       taken_clans=set(server.sql("SELECT clan_name FROM clan_data").split())))
        return 0
    everybody, seeds = _read(args.file)
    if args.cmd == "trial":
        few = args.file.with_name(f"{args.file.stem}-trial.json")
        if few.exists():
            p.error(f"{few} is there already")
        _write(few, *people.trial(everybody, seeds))
        print(few)
        return 0
    if args.cmd == "names":
        for old, new in (changed := crowd.rename(everybody)):
            print(f"{old} -> {new}")
        if changed:
            _write(args.file, everybody, seeds)
        return 0
    if args.cmd == "check":
        wrong = make.check(everybody) + clans.check(everybody, seeds)
        print("\n".join(wrong) or f"all {len(everybody)} and {len(seeds)} clans as planned")
        return bool(wrong)
    if args.cmd == "clans":
        founder = clans.Founder(everybody, args.model)
        return _each([(s.name, s) for s in seeds if not args.only or s.name in args.only], founder.make)
    shard, of = map(int, args.shard.split("/"))
    chosen = [q for q in everybody if not args.only or q.account in args.only]
    chosen = chosen[:args.limit] if args.limit else chosen
    return _each([(f"{q.account} {q.name}", q) for q in chosen[shard::of]], lambda q: make.create(q, args.model))


if __name__ == "__main__":
    raise SystemExit(main())
