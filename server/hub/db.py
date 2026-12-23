"""SQLite: схема и миграции. Миграции — только добавление, номер = индекс в списке."""

import json
import time
from pathlib import Path
from typing import Any

import aiosqlite

MIGRATIONS = [
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        login TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL,
        totp_secret TEXT,
        created_at REAL NOT NULL
    );
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at REAL NOT NULL,
        seen_at REAL NOT NULL
    );
    -- Действия, которые ждут решения владельца: их предложил агент, MCP-клиент или бот
    CREATE TABLE confirmations (
        id TEXT PRIMARY KEY,
        tool TEXT NOT NULL,
        args TEXT NOT NULL,
        actor TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        result TEXT,
        error TEXT,
        created_at REAL NOT NULL,
        decided_at REAL
    );
    CREATE INDEX confirmations_status ON confirmations(status, created_at);
    CREATE TABLE audit (
        id INTEGER PRIMARY KEY,
        at REAL NOT NULL,
        actor TEXT NOT NULL,
        tool TEXT NOT NULL,
        args TEXT NOT NULL,
        status TEXT NOT NULL,
        error TEXT
    );
    CREATE INDEX audit_at ON audit(at);
    """,
    # Последнее известное состояние чего-то внешнего (например, отчёт узла): ключ → JSON
    """
    CREATE TABLE state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        at REAL NOT NULL
    );
    """,
    # Ночник (Android): итоги закрытых ночей, телефон присылает их сам каждое утро
    """
    CREATE TABLE nights (
        date TEXT PRIMARY KEY,
        total_minutes INTEGER NOT NULL,
        evening_minutes INTEGER NOT NULL,
        goal_minutes INTEGER,
        goal_met INTEGER NOT NULL,
        streak INTEGER NOT NULL,
        xp INTEGER NOT NULL,
        freeze_used INTEGER NOT NULL,
        apps TEXT NOT NULL,
        received_at REAL NOT NULL
    );
    """,
    # Память: цифры проектов по дням (последний замер дня — итог дня) и недельные обзоры
    """
    CREATE TABLE daily (
        date TEXT NOT NULL,
        key TEXT NOT NULL,
        title TEXT NOT NULL,
        value REAL NOT NULL,
        better TEXT,
        at REAL NOT NULL,
        PRIMARY KEY (date, key)
    );
    CREATE TABLE reviews (
        week TEXT PRIMARY KEY,
        text TEXT NOT NULL,
        data TEXT NOT NULL,
        model TEXT,
        created_at REAL NOT NULL
    );
    """,
]


class DB:
    def __init__(self, conn: aiosqlite.Connection):
        self.conn = conn

    @classmethod
    async def open(cls, path: Path | str) -> "DB":
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute("PRAGMA journal_mode = WAL")
        db = cls(conn)
        await db._migrate()
        return db

    async def close(self) -> None:
        await self.conn.close()

    async def _migrate(self) -> None:
        (version,) = await (await self.conn.execute("PRAGMA user_version")).fetchone()
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            await self.conn.executescript(sql)
            await self.conn.execute(f"PRAGMA user_version = {i}")
        await self.conn.commit()

    async def one(self, sql: str, *params: Any) -> aiosqlite.Row | None:
        return await (await self.conn.execute(sql, params)).fetchone()

    async def all(self, sql: str, *params: Any) -> list[aiosqlite.Row]:
        return list(await (await self.conn.execute(sql, params)).fetchall())

    async def run(self, sql: str, *params: Any) -> None:
        await self.conn.execute(sql, params)
        await self.conn.commit()

    async def put_state(self, key: str, value: Any) -> None:
        await self.run(
            "INSERT INTO state (key, value, at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, at = excluded.at",
            key, json.dumps(value, ensure_ascii=False), time.time(),
        )

    async def get_state(self, key: str) -> tuple[Any, float] | None:
        row = await self.one("SELECT value, at FROM state WHERE key = ?", key)
        return (json.loads(row["value"]), row["at"]) if row else None

    async def audit(self, actor: str, tool: str, args: dict, status: str, error: str | None = None) -> None:
        await self.run(
            "INSERT INTO audit (at, actor, tool, args, status, error) VALUES (?, ?, ?, ?, ?, ?)",
            time.time(), actor, tool, json.dumps(args, ensure_ascii=False), status, error,
        )
