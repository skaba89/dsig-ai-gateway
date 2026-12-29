"""Durable admission for side effects across local agent restarts.

Use one persistent database in a trusted private directory on a local disk.
Authorize every request first. Scope by authenticated tenant and principal.
Pass a stable operation name and JSON inputs. Never delete or rotate the DB
while replays are possible. An interrupted attempt requires reconciliation
with the target system. Only the original caller receives the action result.
"""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path


class Conflict(ValueError):
    """Same scoped key used for different work."""


class Unresolved(RuntimeError):
    """Another worker is running or a previous attempt may have taken effect."""


class Completed(RuntimeError):
    """Already succeeded. Retrieve the result from the authorized target."""


def digest(*values):
    encoded = json.dumps(values, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).digest()


def execute_once(database, scope, key, operation, inputs, action):
    """Run action() at most once per (scope, key), including after failure."""
    if not all(isinstance(s, str) and s.strip() for s in (scope, key, operation)):
        raise ValueError("scope, key and operation are required")
    if not callable(action):
        raise TypeError("action must be callable")
    token = digest(scope, key)
    signature = digest(operation, inputs)
    path = Path(database).absolute()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS attempts "
                   "(token BLOB PRIMARY KEY, signature BLOB NOT NULL, done INTEGER NOT NULL)")
        # Autocommit persists the reservation before any external effect.
        reserved = db.execute(
            "INSERT INTO attempts VALUES (?, ?, 0) ON CONFLICT(token) DO NOTHING",
            (token, signature),
        )
        if not reserved.rowcount:
            previous, done = db.execute(
                "SELECT signature, done FROM attempts WHERE token=?", (token,)
            ).fetchone()
            if previous != signature:
                raise Conflict("key reused with different operation or inputs")
            if done:
                raise Completed("execution already completed")
            raise Unresolved("check target state before further action")
        result = action()
        db.execute("UPDATE attempts SET done=1 WHERE token=?", (token,))
        return result
