#!/usr/bin/env python3
"""Merge a stopped media volume snapshot into another stopped media volume.

Both services MUST be stopped and backed up before use. The signing key and
public origin must be preserved separately. Existing destination jobs survive.
No source records or files are deleted. Re-running an identical merge is safe.
"""

import argparse
import re
import shutil
import sqlite3
from pathlib import Path


def merge(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if (
        source == destination
        or not (source / "jobs.db").is_file()
        or not (destination / "jobs.db").is_file()
    ):
        raise ValueError("Two existing, distinct media volumes are required")
    with (
        sqlite3.connect(f"file:{source / 'jobs.db'}?mode=ro", uri=True) as src,
        sqlite3.connect(destination / "jobs.db") as dst,
    ):
        for connection in (src, dst):
            if connection.execute(
                "SELECT count(*) FROM jobs WHERE status IN ('queued','running')"
            ).fetchone()[0]:
                raise ValueError("Drain both queues and stop both services before merging")
        rows = src.execute("SELECT id,created,updated,status,request,error FROM jobs").fetchall()
        pending = []
        # Validate the entire merge before changing destination files or records.
        for row in rows:
            ident = row[0]
            if not re.fullmatch(r"[a-f0-9]{32}", ident):
                raise ValueError("Invalid source job identifier")
            existing = dst.execute(
                "SELECT id,created,updated,status,request,error FROM jobs WHERE id=?", (ident,)
            ).fetchone()
            if existing is not None:
                if existing != row:
                    raise ValueError("Conflicting job records; restore/review manually")
                continue
            directory = source / ident
            if (
                not directory.is_dir()
                or directory.is_symlink()
                or any(p.is_symlink() for p in directory.rglob("*"))
            ):
                raise ValueError("Missing or unsafe source job directory")
            if (destination / ident).exists():
                raise ValueError("Unindexed destination directory; review before retrying")
            pending.append(row)
        for row in pending:
            shutil.copytree(source / row[0], destination / row[0])
            (destination / row[0]).chmod(0o700)
            dst.execute(
                "INSERT INTO jobs (id,created,updated,status,request,error) VALUES (?,?,?,?,?,?)",
                row,
            )
            dst.commit()
    return len(pending)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(f"Merged {merge(args.source, args.destination)} jobs; existing jobs retained.")
