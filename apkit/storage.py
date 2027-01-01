"""Run records, in SQLite or PostgreSQL."""

import json
from datetime import datetime, timezone
from pathlib import Path

from .database import Connection, Database, address, connect, locked

DEFAULT_DB: Database = Path(__file__).resolve().parents[1] / "runs.db"


def use(url: str | None) -> None:
    """Called when the app starts. With an address, everything is kept in that PostgreSQL database. Raises ValueError."""
    global DEFAULT_DB
    if url:
        DEFAULT_DB = address(url)


def create_run(filename: str, file_hash: str, db: Database = DEFAULT_DB) -> tuple[int, str]:
    now = datetime.now(timezone.utc)
    with locked(db) as connection:
        seq = connection.execute("INSERT INTO runs (filename, file_hash, uploaded_at) VALUES (?, ?, ?) RETURNING seq",
                                 (filename, file_hash, now.isoformat(timespec="seconds"))).fetchall()[0]["seq"]
    return seq, f"RUN-{now.year}-{seq:04d}"


def write(connection: Connection, seq: int, result: dict) -> None:
    connection.execute("UPDATE runs SET result = ? WHERE seq = ?", (json.dumps(result), seq))


def read(connection: Connection) -> list[dict]:
    """Finished runs, newest first."""
    rows = connection.execute("SELECT uploaded_at, result FROM runs WHERE result IS NOT NULL ORDER BY seq DESC").fetchall()
    return [{**json.loads(row["result"]), "uploaded_at": row["uploaded_at"]} for row in rows]


def discard(seq: int, db: Database = DEFAULT_DB) -> None:
    """Remove a run that never got a result, and free its number if it is the latest."""
    with locked(db) as connection:
        connection.execute("DELETE FROM runs WHERE seq = ? AND result IS NULL", (seq,))
        if connection.postgres:
            counter = connection.execute("SELECT pg_get_serial_sequence('runs', 'seq') AS name").fetchone()["name"]
            if connection.execute(f"SELECT last_value FROM {counter}").fetchone()["last_value"] == seq:
                connection.execute("SELECT setval(?::regclass, ?, false)", (counter, seq))
        else:
            connection.execute("UPDATE sqlite_sequence SET seq = seq - 1 WHERE name = 'runs' AND seq = ?", (seq,))


def save_result(seq: int, result: dict, db: Database = DEFAULT_DB) -> None:
    with locked(db) as connection:
        write(connection, seq, result)


def list_results(db: Database = DEFAULT_DB) -> list[dict]:
    with connect(db) as connection:
        return read(connection)


def clear(db: Database = DEFAULT_DB) -> None:
    """Delete every run. Run IDs are not reused."""
    with locked(db) as connection:
        connection.execute("DELETE FROM runs")
