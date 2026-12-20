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
    # Render's remote PostgreSQL endpoints require TLS. Local CI/test databases
    # generally do not expose TLS, so do not force SSL for loopback hosts.
    local_host = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ssl = None if local_host or sslmode == "disable" else "require"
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
        # Safe additive migrations for existing PostgreSQL databases.
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS telegram_user_id BIGINT")
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS request_id TEXT")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS orders_request_id_unique ON orders(request_id) WHERE request_id IS NOT NULL")
        await db.execute("CREATE INDEX IF NOT EXISTS orders_customer_created_idx ON orders(telegram_user_id, created_at DESC)")


async def close_db():
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def _get_pool():
    if _pool is None:
        raise RuntimeError("Database pool is not initialized")
    return _pool


async def create_order(name, phone, items, total, fulfillment, address, telegram_user_id=None, request_id=None, subtotal=None, discount=0, delivery_fee=0, promo_code=None, payment_method='manual'):
    async with _get_pool().acquire() as db:
        row = await db.fetchrow(
            """INSERT INTO orders(customer_name, phone, items, total, fulfillment, address, telegram_user_id, request_id, subtotal, discount, delivery_fee, promo_code, payment_method)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
               ON CONFLICT (request_id) WHERE request_id IS NOT NULL DO NOTHING
               RETURNING id, customer_name, phone, items, total, fulfillment, address, status, created_at, telegram_user_id, subtotal, discount, delivery_fee, promo_code, payment_method, payment_status""",
            name, phone, items, total, fulfillment, address, telegram_user_id, request_id,
            int(total if subtotal is None else subtotal), int(discount), int(delivery_fee), promo_code, payment_method
        )
        created = row is not None
        if row is None and request_id:
            row = await db.fetchrow(
                "SELECT id, customer_name, phone, items, total, fulfillment, address, status, created_at, telegram_user_id, subtotal, discount, delivery_fee, promo_code, payment_method, payment_status FROM orders WHERE request_id=$1",
                request_id,
            )
    result = dict(row) if row else None
    if result is not None:
        result["_created"] = created
    return result


async def get_orders(limit=100):
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT * FROM orders ORDER BY id DESC LIMIT $1", limit)
    return [dict(row) for row in rows]


async def set_status(order_id, status):
    async with _get_pool().acquire() as db:
        row = await db.fetchrow(
            "UPDATE orders SET status=$1 WHERE id=$2 RETURNING id, customer_name, phone, items, total, fulfillment, address, status, created_at, telegram_user_id",
            status, order_id,
        )
    return dict(row) if row else None


async def get_order(order_id):
    async with _get_pool().acquire() as db:
        row = await db.fetchrow("SELECT * FROM orders WHERE id=$1", order_id)
    return dict(row) if row else None


async def get_customer_orders(telegram_user_id, limit=50):
    async with _get_pool().acquire() as db:
        rows = await db.fetch(
            "SELECT id, items, total, subtotal, discount, delivery_fee, promo_code, fulfillment, address, status, payment_status, created_at FROM orders WHERE telegram_user_id=$1 ORDER BY created_at DESC LIMIT $2",
            telegram_user_id, limit,
        )
    return [dict(row) for row in rows]


async def get_order_stats():
    async with _get_pool().acquire() as db:
        row = await db.fetchrow("""
            SELECT COUNT(*)::INT AS orders_count,
                   COALESCE(SUM(total) FILTER (WHERE status <> 'Отменён'), 0)::BIGINT AS revenue,
                   COUNT(*) FILTER (WHERE status='Новый')::INT AS new_orders,
                   COUNT(DISTINCT telegram_user_id) FILTER (WHERE telegram_user_id IS NOT NULL)::INT AS customers,
                   COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '7 days' AND status <> 'Отменён')::INT AS orders_7d,
                   COALESCE(SUM(total) FILTER (WHERE created_at >= NOW() - INTERVAL '7 days' AND status <> 'Отменён'),0)::BIGINT AS revenue_7d,
                   COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '30 days' AND status <> 'Отменён')::INT AS orders_30d,
                   COALESCE(SUM(total) FILTER (WHERE created_at >= NOW() - INTERVAL '30 days' AND status <> 'Отменён'),0)::BIGINT AS revenue_30d
            FROM orders
        """)
    return dict(row)


async def search_orders(query="", status=None, limit=100):
    async with _get_pool().acquire() as db:
        rows = await db.fetch(
            """SELECT * FROM orders
               WHERE ($1='' OR customer_name ILIKE '%' || $1 || '%' OR phone ILIKE '%' || $1 || '%' OR CAST(id AS TEXT)=$1)
                 AND (
                   $2::TEXT IS NULL
                   OR ($2='Активные' AND status <> 'Отменён')
                   OR status=$2
                 )
               ORDER BY id DESC LIMIT $3""",
            query, status, limit,
        )
    return [dict(row) for row in rows]


async def get_customer_ids():
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT DISTINCT telegram_user_id FROM orders WHERE telegram_user_id IS NOT NULL")
    return [row["telegram_user_id"] for row in rows]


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


async def get_customer_profile(telegram_user_id):
    """Return the latest customer-entered contact details for the authenticated Telegram user."""
    async with _get_pool().acquire() as db:
        row = await db.fetchrow(
            """SELECT customer_name, phone
               FROM orders
               WHERE telegram_user_id=$1
               ORDER BY created_at DESC, id DESC
               LIMIT 1""",
            int(telegram_user_id),
        )
    return dict(row) if row else {}
