"""A MariaDB of its own for a test module: a data folder in ``/tmp``, a socket and no port. Without the program, no test."""

import getpass
import shutil
import subprocess
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import pymysql


class TestServer:
    """``start`` raises ``SkipTest`` where there is no MariaDB."""

    def __init__(self):
        self.folder, self.process = None, None

    def start(self):
        program, install = shutil.which("mariadbd"), shutil.which("mariadb-install-db")
        if not program or not install:
            raise unittest.SkipTest("no MariaDB server on this machine")
        self.folder = Path(tempfile.mkdtemp(prefix="l2db"))
        self.socket = str(self.folder / "s")
        data, who = self.folder / "data", getpass.getuser()
        subprocess.run([install, "--no-defaults", f"--datadir={data}", f"--user={who}", "--skip-test-db",
                        "--auth-root-authentication-method=normal"], check=True, capture_output=True)
        self.log = open(self.folder / "log", "wb")
        self._run = [program, "--no-defaults", f"--datadir={data}", f"--user={who}", f"--socket={self.socket}",
                     "--skip-networking", "--innodb-buffer-pool-size=64M", "--innodb-flush-log-at-trx-commit=0"]
        self.up()
        return self

    def up(self):
        self.process = subprocess.Popen(self._run, stdout=self.log, stderr=self.log)
        for _ in range(300):
            try:
                self.connect().close()
                return
            except pymysql.err.OperationalError:
                time.sleep(0.1)
        raise RuntimeError((self.folder / "log").read_text()[-2000:])

    def down(self):
        self.process.terminate()
        self.process.wait(30)

    def connect(self, **more):
        return pymysql.connect(**{"unix_socket": self.socket, "user": "root", "autocommit": True, **more})

    def sql(self, *statements):
        with closing(self.connect()) as c, c.cursor() as cursor:
            for s in statements:
                cursor.execute(s)
            return cursor.fetchall()

    def fresh(self, schema="aden_agents"):
        self.sql(f"DROP DATABASE IF EXISTS {schema}",
                 f"CREATE DATABASE {schema} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")

    def stop(self):
        if self.process is not None:
            self.down()
            self.log.close()
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
