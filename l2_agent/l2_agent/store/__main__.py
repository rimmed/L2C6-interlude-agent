"""
By hand or once a day:

* ``python -m l2_agent.store tidy [--state DIR] [--keep DAYS]``: put the raw logs of the days before away;
* ``python -m l2_agent.store migrate [--report USER@HOST]``: bring the tables up to the SQL files, let ``USER`` read them;
* ``python -m l2_agent.store keep [--keep DAYS]``: make the next days of the history tables, drop the old ones;
* ``python -m l2_agent.store serve [--unix PATH] [--tcp HOST:PORT]``: the service between the agents of this machine and
  the database, as ``aden_store``, until it is stopped;
* ``python -m l2_agent.store key``: make the key file of the passwords, or add a newer key to it.

The second and the third need the option file of ``aden_admin`` (``--admin``).
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from ..config import STATE_DIR
from .logkeeper import KEEP_DAYS, LogKeeper


def _tidy(args) -> None:
    os.nice(19)  # the agents come first
    done = LogKeeper(args.state, args.keep).tidy()
    if done is None:
        logging.info("Another keeper is at work")
    else:
        logging.info("%d put away, %d compressed (%d -> %d MB), %d days deleted", done.moved, done.packed,
                     done.before >> 20, done.after >> 20, done.deleted)


def _migrate(args) -> None:
    from .migrations import Migrations  # noqa: PLC0415

    database = _admin(args)
    migrations = Migrations(database)
    logging.info("Applied: %s; the schema is at %d", ", ".join(migrations.apply()) or "nothing new", migrations.version())
    if args.report:
        user, _, host = args.report.partition("@")
        logging.info("%s may read %d tables", args.report, migrations.let_read(user, host or "%"))
    database.close()


def _keep(args) -> None:
    from .keeper import Keeper  # noqa: PLC0415

    database = _admin(args)
    done = Keeper(database, args.keep).round()
    for table in done.made:
        logging.info("%s: %d days made, %d forgotten", table, len(done.made[table]), len(done.dropped[table]))
    database.close()


def _backup(args) -> None:
    from .backup import Backup  # noqa: PLC0415
    from .database import OPTIONS, Database  # noqa: PLC0415

    database = Database(args.options or OPTIONS / "backup.cnf", size=1)
    backup = Backup(database, args.to)
    path, rows = backup.make()
    logging.info("%s: %d rows of %d tables, %d MB", path, sum(rows.values()), len(rows), path.stat().st_size >> 20)
    for old in backup.tidy():
        logging.info("%s deleted", old.name)
    database.close()


def _restore(args) -> None:
    from .backup import Backup  # noqa: PLC0415

    database = _admin(args)
    rows = Backup(database, args.file.parent).restore(args.file)
    logging.info("%d rows of %d tables are back", sum(rows.values()), len(rows))
    database.close()


def _nightly(args) -> None:
    """The copy even when the forgetting fails, and a bad end when either does."""
    try:
        _keep(args)
    finally:
        _backup(args)


def _key(args) -> None:
    from .vault import PasswordVault  # noqa: PLC0415

    vault = PasswordVault.add_key(args.file) if args.file else PasswordVault.add_key()
    logging.info("Key %d is made. Keep a copy of the file elsewhere: without it the passwords are lost", vault.version)


def _serve(args) -> None:
    import signal  # noqa: PLC0415
    import socket  # noqa: PLC0415

    from .database import OPTIONS, Database  # noqa: PLC0415
    from .lease import LeaseDesk  # noqa: PLC0415
    from .server import SOCKET, StoreServer  # noqa: PLC0415
    from .spool import FOLDER, Spool  # noqa: PLC0415
    from .vault import KEY_FILE, PasswordVault  # noqa: PLC0415
    from .writequeue import WriteQueue  # noqa: PLC0415

    database = Database(args.options or OPTIONS / "store.cnf")
    host, _, port = args.tcp.rpartition(":")
    server = StoreServer(WriteQueue(database, Spool(args.spool or FOLDER), host=socket.gethostname()), PasswordVault.read(args.key or KEY_FILE),
                         LeaseDesk(database, socket.gethostname()), args.unix or SOCKET,
                         (host, int(port)) if args.tcp else None)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: server.close())
    server.run()
    database.close()


def _move(args) -> None:
    import tempfile  # noqa: PLC0415

    from .database import OPTIONS, Database  # noqa: PLC0415
    from .moving import Mover  # noqa: PLC0415
    from .spool import Spool  # noqa: PLC0415
    from .vault import KEY_FILE, PasswordVault  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as folder:
        if args.cmd == "look":
            done = Mover(args.state, None).look(args.prefix)
        else:
            database = Database(args.options or OPTIONS / "store.cnf")
            mover = Mover(args.state, database, PasswordVault.read(args.key or KEY_FILE), Spool(Path(folder)))
            done = mover.give(args.prefix) if args.cmd == "export" else None
            if args.cmd == "import":
                done = mover.bring(args.prefix, args.again)
                print("\n".join(["written:", *done.lines(), "compared:"]))
            if args.cmd != "export":
                left_out = set(done.left_out) if done else set()
                refused, done = bool(done and done.refused), mover.compare(args.prefix, left_out)
                if refused:
                    done.refused.append("see above")
            database.close()
    print("\n".join(done.lines()))
    print("all the same" if done.good else "NOT all the same")
    raise SystemExit(0 if done.good else 1)


def _admin(args):
    from .database import OPTIONS, Database  # noqa: PLC0415

    return Database(args.admin or OPTIONS / "admin.cnf", size=1)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m l2_agent.store")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tidy", help="compress the logs of the days before, delete the old ones")
    t.add_argument("--state", type=Path, default=STATE_DIR, help="the folder of the agents' state")
    t.add_argument("--keep", type=int, default=KEEP_DAYS, help="days the compressed logs are kept")
    m = sub.add_parser("migrate", help="bring the tables up to the SQL files")
    m.add_argument("--report", default="", help="user@host that may read all but the passwords")
    k = sub.add_parser("keep", help="make the next days of the history, drop the old ones")
    k.add_argument("--keep", type=int, default=14, help="days the history is kept")
    b = sub.add_parser("backup", help="a copy of the tables into a file, and delete the old copies")
    r = sub.add_parser("restore", help="a copy back into empty tables")
    r.add_argument("file", type=Path)
    n = sub.add_parser("nightly", help="keep and backup, for a timer")
    n.add_argument("--keep", type=int, default=14, help="days the history is kept")
    for q in (b, n):
        q.add_argument("--to", type=Path, default=Path.home() / "backup" / "aden-agents", help="folder of the copies")
        q.add_argument("--options", type=Path, default=None, help="option file, default ~/.config/aden-db/backup.cnf")
    for q in (m, k, r, n):
        q.add_argument("--admin", type=Path, default=None, help="option file, default ~/.config/aden-db/admin.cnf")
    q = sub.add_parser("key", help="make a key for the passwords")
    q.add_argument("--file", type=Path, default=None, help="default ~/.config/aden-db/passwords.key")
    s = sub.add_parser("serve", help="run the service")
    s.add_argument("--unix", type=Path, default=None, help="the socket, default ~/.cache/l2store/store.sock")
    s.add_argument("--tcp", default="", help="HOST:PORT to listen on for agents of other machines")
    s.add_argument("--options", type=Path, default=None, help="option file, default ~/.config/aden-db/store.cnf")
    s.add_argument("--key", type=Path, default=None, help="default ~/.config/aden-db/passwords.key")
    s.add_argument("--spool", type=Path, default=None, help="where changes wait while the database is away")
    for cmd, what in (("look", "can each file be turned into rows? without a database"), ("import", "files -> tables"),
                      ("compare", "are files and tables the same?"), ("export", "tables -> files")):
        q = sub.add_parser(cmd, help=what)
        q.add_argument("--state", type=Path, required=cmd == "export", default=STATE_DIR, help="the folder of the agents' state")
        q.add_argument("--prefix", default="", help="only players whose first account begins so")
        if cmd == "import":
            q.add_argument("--again", action="store_true", help="also those who are in the database: what they lived there is lost")
        if cmd != "look":
            q.add_argument("--options", type=Path, default=None, help="option file, default ~/.config/aden-db/store.cnf")
            q.add_argument("--key", type=Path, default=None, help="default ~/.config/aden-db/passwords.key")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    {"tidy": _tidy, "migrate": _migrate, "keep": _keep, "key": _key, "backup": _backup, "restore": _restore,
     "nightly": _nightly, "serve": _serve,
     **dict.fromkeys(("look", "import", "compare", "export"), _move)}[args.cmd](args)


if __name__ == "__main__":
    main()
