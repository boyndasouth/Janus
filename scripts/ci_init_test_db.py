"""Initialise a fresh Postgres for the DB tests: Supabase auth stub + every migration.

CI's equivalent of scripts/test_db_init.sh (the compose `test-db` init script), for a
service container without psql:

    uv run python ../../scripts/ci_init_test_db.py postgresql://postgres@localhost:5432/postgres
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parent.parent / "supabase"


async def main(dsn: str) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        files = [ROOT / "tests" / "auth_stub.sql", *sorted((ROOT / "migrations").glob("*.sql"))]
        for path in files:
            print(f"test-db: applying {path.name}")
            await conn.execute(path.read_text(encoding="utf-8"))
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
