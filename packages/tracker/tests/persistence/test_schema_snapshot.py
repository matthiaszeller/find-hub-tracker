"""The database schema is pinned: a normalised dump must equal ``data/schema.txt``.

The dump is read with plain ``sqlite3`` PRAGMAs from the created file, so it does not depend
on how the tables are declared. Only ``_build_database`` knows how the code creates the file.
To accept an intended schema change, regenerate with ``UPDATE_SCHEMA_SNAPSHOT=1``.
"""

import asyncio
import os
import sqlite3
from pathlib import Path

from findhub_tracker.persistence.database import create_engine, create_schema

SNAPSHOT = Path(__file__).parent / "data" / "schema.txt"


async def _create_database(path: Path) -> None:
    engine = create_engine(f"sqlite:///{path}")
    await create_schema(engine)
    await engine.dispose()


def _build_database(path: Path) -> None:
    asyncio.run(_create_database(path))


def _dump(path: Path) -> str:
    con = sqlite3.connect(path)
    try:
        tables = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        journal_mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        lines: list[str] = [f"journal_mode {journal_mode}"]
        for table in tables:
            (create_sql,) = con.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
            ).fetchone()
            assert "CHECK" not in create_sql.upper(), f"{table} has a CHECK constraint"
            lines.append(f"table {table}")
            for _, name, type_, notnull, default, pk in con.execute(
                f'PRAGMA table_info("{table}")'
            ):
                lines.append(
                    f"  column {name} {type_} {'NOT NULL' if notnull else 'NULL'}"
                    f" default={default} pk={pk}"
                )
            for _, _, to_table, frm, to, on_update, on_delete, _match in sorted(
                con.execute(f'PRAGMA foreign_key_list("{table}")'), key=lambda r: r[3]
            ):
                lines.append(
                    f"  foreign_key {frm} -> {to_table}.{to}"
                    f" on_update={on_update} on_delete={on_delete}"
                )
            for _, index, unique, origin, _partial in sorted(
                con.execute(f'PRAGMA index_list("{table}")'), key=lambda r: r[1]
            ):
                cols = [r[2] for r in con.execute(f'PRAGMA index_info("{index}")')]
                kind = "unique" if unique else "index"
                lines.append(f"  {kind} {index} ({', '.join(cols)}) origin={origin}")
        return "\n".join(lines) + "\n"
    finally:
        con.close()


def test_schema_matches_snapshot(tmp_path: Path) -> None:
    db_path = tmp_path / "tracker.db"
    _build_database(db_path)
    dump = _dump(db_path)
    if os.environ.get("UPDATE_SCHEMA_SNAPSHOT"):
        SNAPSHOT.write_text(dump)
    assert dump == SNAPSHOT.read_text()
