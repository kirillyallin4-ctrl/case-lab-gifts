import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
_pool = None


def _database_connection_options():
    """Convert provider-style PostgreSQL URLs to asyncpg-compatible options."""
    parsed = urlsplit(DATABASE_URL)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))

    # asyncpg uses its ssl argument rather than libpq's sslmode parameter.
    sslmode = query.pop("sslmode", "").lower()
    query.pop("channel_binding", None)

    clean_url = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment)
    )
    ssl = "require" if sslmode in {"require", "verify-ca", "verify-full"} else "require"
    return clean_url, ssl


async def init_db():
    global _pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is required. Configure a PostgreSQL connection string.")

    dsn, ssl = _database_connection_options()
    _pool = await asyncpg.create_pool(
        dsn=dsn,
        ssl=ssl,
        min_size=1,
        max_size=5,
        command_timeout=30,
    )
    async with _pool.acquire() as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id BIGSERIAL PRIMARY KEY,
                customer_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                items TEXT NOT NULL,
                total INTEGER NOT NULL,
                fulfillment TEXT NOT NULL,
                address TEXT,
                status TEXT NOT NULL DEFAULT 'Новый',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)


async def close_db():
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def _get_pool():
    if _pool is None:
        raise RuntimeError("Database pool is not initialized")
    return _pool


async def create_order(name, phone, items, total, fulfillment, address):
    async with _get_pool().acquire() as db:
        row = await db.fetchrow(
            """INSERT INTO orders(customer_name, phone, items, total, fulfillment, address)
               VALUES($1,$2,$3,$4,$5,$6)
               RETURNING id, customer_name, phone, items, total, fulfillment, address, status, created_at""",
            name, phone, items, total, fulfillment, address
        )
    return dict(row)


async def get_orders(limit=100):
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT * FROM orders ORDER BY id DESC LIMIT $1", limit)
    return [dict(row) for row in rows]


async def set_status(order_id, status):
    async with _get_pool().acquire() as db:
        await db.execute("UPDATE orders SET status=$1 WHERE id=$2", status, order_id)


# A PostgreSQL session-level advisory lock guarantees one Telegram poller,
# even while Render briefly overlaps old and new deployments.
BOT_POLLING_LOCK_KEY = 731904221


async def acquire_bot_polling_lock():
    dsn, ssl = _database_connection_options()
    connection = await asyncpg.connect(dsn=dsn, ssl=ssl, timeout=15)
    try:
        acquired = await connection.fetchval(
            "SELECT pg_try_advisory_lock($1)", BOT_POLLING_LOCK_KEY
        )
        if not acquired:
            await connection.close()
            return None
        return connection
    except Exception:
        await connection.close()
        raise


async def release_bot_polling_lock(connection):
    if connection is None or connection.is_closed():
        return
    try:
        await connection.execute(
            "SELECT pg_advisory_unlock($1)", BOT_POLLING_LOCK_KEY
        )
    finally:
        await connection.close()
