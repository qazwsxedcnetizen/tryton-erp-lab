"""PostgreSQL disaster-recovery drill for the disposable Compose cluster."""
import csv
import io
import os
import re
import subprocess
from decimal import Decimal
from pathlib import Path


def audit(name, folder, check):
    if not re.fullmatch(r"lab_[a-f0-9]{16}", name):
        raise ValueError("unexpected lab name")
    env = dict(os.environ, PGHOST="db", PGUSER="labuser", PGPORT="5432",
               PGPASSWORD=os.environ["LAB_PASSWORD"], PGCONNECT_TIMEOUT="8")
    dump = folder / "moves.dump"

    def command(*args):
        try:
            return subprocess.run(args, env=env, capture_output=True, text=True,
                                  check=True, timeout=120).stdout
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f"{args[0]}: {exc.stderr.strip()}") from exc

    def snapshot(db):
        # Include movement IDs and both locations. An unchanged sum is insufficient.
        rows = command("psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", db,
                       "--csv", "-t", "-f", str(Path(__file__).with_name("moves.sql")))
        result = {int(i): (a, b, Decimal(q)) for i, a, b, q in csv.reader(io.StringIO(rows))}
        balance = sum(q * ((b == "STO") - (a == "STO")) for a, b, q in result.values())
        check(balance == 15, f"{db} balance={balance}")
        return result

    def restore(suffix):
        db = name + suffix
        command("createdb", "-T", "template0", db)
        command("pg_restore", "--exit-on-error", "--single-transaction",
                "--no-owner", "-d", db, str(dump))
        return db

    original = snapshot(name)
    command("pg_dump", "-Fc", "--no-owner", "-f", str(dump), name)
    copy = restore("_test")
    check(snapshot(copy) == original, "restored moves match originals")
    command("psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", copy, "-c", """
        UPDATE stock_move SET quantity=quantity+1 WHERE state='done'
        AND (from_location IN (SELECT id FROM stock_location WHERE code='STO')
          OR to_location IN (SELECT id FROM stock_location WHERE code='STO'))""")
    changed = snapshot(copy)
    diff = [(k, original.get(k), changed.get(k)) for k in sorted(original.keys() | changed.keys())
            if original.get(k) != changed.get(k)]
    check(len(diff) == 2 and all(a[:2] == b[:2] and b[2] - a[2] == 1 for _, a, b in diff),
          f"two offsetting errors: {diff}")
    check(snapshot(name) == original, "source unchanged")
    check(snapshot(restore("_clean")) == original, "second restore clean")
    for key, row in original.items():
        print(key, *row)
