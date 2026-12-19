import base64
import json
import os
import re
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException, Request

from app.database import _get_pool
from app.security import parse_and_validate_init_data

router = APIRouter()
STATUSES = {"Новый", "Подтверждён", "Готовится", "Готов к выдаче", "Передан клиенту", "Отменён"}


def require_admin(request: Request):
    # Prefer signed Telegram Mini App identity. Never expose ADMIN_KEY to browser code.
    init_data = request.headers.get("x-telegram-init-data", "")
    auth = parse_and_validate_init_data(init_data, os.getenv("BOT_TOKEN", ""))
    admin_ids = {
        int(value) for value in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
        if value.isdigit()
    }
    if auth and int(auth.get("user", {}).get("id", 0)) in admin_ids:
        return
    # Keep the server-to-server key path for trusted integrations.
    key = os.getenv("ADMIN_KEY", "")
    supplied = request.headers.get("x-admin-key", "")
    if key and supplied and __import__("hmac").compare_digest(supplied, key):
        return
    raise HTTPException(401, "Нет доступа")


def _images(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            result = json.loads(value)
            return result if isinstance(result, list) else []
        except (ValueError, TypeError):
            return []
    return []


def serialize_product(row):
    result = dict(row)
    result["images"] = _images(result.get("images"))
    return result


async def init_commerce_db():
    pool = _get_pool()
    async with pool.acquire() as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                details TEXT NOT NULL DEFAULT '',
                price INTEGER NOT NULL CHECK (price > 0),
                images JSONB NOT NULL DEFAULT '[]'::jsonb,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT PRIMARY KEY,
                discount_percent INTEGER NOT NULL DEFAULT 0,
                discount_amount INTEGER NOT NULL DEFAULT 0,
                min_total INTEGER NOT NULL DEFAULT 0,
                max_uses INTEGER,
                used_count INTEGER NOT NULL DEFAULT 0,
                expires_at TIMESTAMPTZ,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CHECK (discount_percent BETWEEN 0 AND 100),
                CHECK (discount_amount >= 0),
                CHECK (min_total >= 0)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS store_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS customers (
                telegram_user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                subscribed BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS subtotal INTEGER NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS discount INTEGER NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_fee INTEGER NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS promo_code TEXT")
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_method TEXT NOT NULL DEFAULT 'manual'")
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_status TEXT NOT NULL DEFAULT 'pending'")
        await db.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_id TEXT")
        await db.execute("UPDATE orders SET subtotal=total WHERE subtotal=0 AND discount=0 AND delivery_fee=0")
        # Preserve existing orders while aligning legacy status labels with the customer-facing workflow.
        await db.execute("UPDATE orders SET status='Готовится' WHERE status='Выполняется'")
        await db.execute("UPDATE orders SET status='Готов к выдаче' WHERE status='Готов'")
        await db.execute("UPDATE orders SET status='Передан клиенту' WHERE status='Передан'")
        await db.execute("CREATE INDEX IF NOT EXISTS products_active_idx ON products(active, title)")
        await db.execute("CREATE INDEX IF NOT EXISTS customers_subscribed_idx ON customers(subscribed)")
        defaults = [
            ("gift-set-case-keychain", "Подарочный набор (чехол + брелок)", "Стильный подарочный набор для особенного повода.", "Комплектация: чехол и брелок. Подробности уточняйте у продавца.", 1500),
            ("airpods-case", "Чехол для AirPods", "Аккуратная защита на каждый день.", "Совместимость и доступные цвета уточняйте перед заказом.", 1200),
            ("iphone-case", "Чехол на iPhone", "Минималистичный дизайн и защита смартфона.", "Укажите модель iPhone в комментарии к заказу.", 1000),
            ("sticker-set", "Набор наклеек", "Небольшой подарок для ярких деталей.", "Состав набора может меняться. Уточняйте наличие.", 1000),
        ]
        for product_id, title, description, details, price in defaults:
            await db.execute("""
                INSERT INTO products(id,title,description,details,price)
                VALUES($1,$2,$3,$4,$5)
                ON CONFLICT(id) DO NOTHING
            """, product_id, title, description, details, price)
        for key, value in (
            ("delivery_fee", "0"),
            ("free_delivery_threshold", "0"),
            ("delivery_enabled", "true"),
            ("loyalty_discount_percent", "0"),
            ("loyalty_min_orders", "3"),
        ):
            await db.execute(
                "INSERT INTO store_settings(key,value) VALUES($1,$2) ON CONFLICT(key) DO NOTHING",
                key, value,
            )


async def get_active_products():
    async with _get_pool().acquire() as db:
        rows = await db.fetch(
            "SELECT id,title,description,details,price,images,active FROM products WHERE active=TRUE ORDER BY title"
        )
    return [serialize_product(row) for row in rows]


async def get_store_config():
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT key,value FROM store_settings")
    values = {row["key"]: row["value"] for row in rows}
    try:
        delivery_fee = max(0, int(values.get("delivery_fee", "0")))
        threshold = max(0, int(values.get("free_delivery_threshold", "0")))
    except (TypeError, ValueError):
        delivery_fee, threshold = 0, 0
    try:
        loyalty_percent = max(0, min(100, int(values.get("loyalty_discount_percent", "0"))))
        loyalty_min_orders = max(1, min(1000, int(values.get("loyalty_min_orders", "3"))))
    except (TypeError, ValueError):
        loyalty_percent, loyalty_min_orders = 0, 3
    support_username = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")
    support_url = (
        "https://t.me/" + support_username
        if re.fullmatch(r"[A-Za-z0-9_]{5,32}", support_username)
        else "https://t.me/caselab_shop_bot?start=support"
    )
    return {
        "delivery_fee": delivery_fee,
        "free_delivery_threshold": threshold,
        "delivery_enabled": values.get("delivery_enabled", "true").lower() == "true",
        "loyalty_discount_percent": loyalty_percent,
        "loyalty_min_orders": loyalty_min_orders,
        "online_payment_enabled": bool(os.getenv("YOOKASSA_SHOP_ID") and os.getenv("YOOKASSA_SECRET_KEY")),
        "support_url": support_url,
    }



async def get_loyalty_status(user_id):
    config = await get_store_config()
    async with _get_pool().acquire() as db:
        completed_orders = await db.fetchval(
            "SELECT COUNT(*) FROM orders WHERE telegram_user_id=$1 AND status='Передан клиенту'",
            int(user_id),
        )
    completed_orders = int(completed_orders or 0)
    percent = config["loyalty_discount_percent"]
    minimum = config["loyalty_min_orders"]
    return {
        "completed_orders": completed_orders,
        "required_orders": minimum,
        "discount_percent": percent,
        "qualified": percent > 0 and completed_orders >= minimum,
    }


async def calculate_loyalty_discount(user_id, subtotal):
    status = await get_loyalty_status(user_id)
    discount = subtotal * status["discount_percent"] // 100 if status["qualified"] else 0
    return {**status, "discount": min(max(0, int(discount)), max(0, int(subtotal)))}


async def get_promo_discount(code, subtotal):
    clean_code = str(code or "").strip().upper()
    if not clean_code:
        return None
    async with _get_pool().acquire() as db:
        row = await db.fetchrow("SELECT * FROM promo_codes WHERE code=$1 AND active=TRUE", clean_code)
    if not row:
        return None
    if row["expires_at"] and row["expires_at"] <= datetime.now(timezone.utc):
        return None
    if row["max_uses"] is not None and row["used_count"] >= row["max_uses"]:
        return None
    if subtotal < row["min_total"]:
        return None
    amount = int(row["discount_amount"])
    percent = int(row["discount_percent"])
    discount = amount if amount else (subtotal * percent // 100)
    discount = min(max(discount, 0), subtotal)
    return {"code": clean_code, "discount": discount, "percent": percent, "amount": amount}


async def consume_promo(code):
    if not code:
        return
    async with _get_pool().acquire() as db:
        await db.execute("""
            UPDATE promo_codes SET used_count=used_count+1
            WHERE code=$1 AND active=TRUE AND (max_uses IS NULL OR used_count < max_uses)
        """, str(code).strip().upper())


async def register_customer(user_id, username=None, first_name=None):
    async with _get_pool().acquire() as db:
        await db.execute("""
            INSERT INTO customers(telegram_user_id,username,first_name)
            VALUES($1,$2,$3)
            ON CONFLICT(telegram_user_id) DO UPDATE
            SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, last_seen_at=NOW()
        """, int(user_id), username, first_name)


async def set_customer_subscription(user_id, subscribed):
    async with _get_pool().acquire() as db:
        await db.execute("""
            INSERT INTO customers(telegram_user_id,subscribed)
            VALUES($1,$2)
            ON CONFLICT(telegram_user_id) DO UPDATE SET subscribed=EXCLUDED.subscribed,last_seen_at=NOW()
        """, int(user_id), bool(subscribed))


async def get_subscriber_ids():
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT telegram_user_id FROM customers WHERE subscribed=TRUE")
    return [row["telegram_user_id"] for row in rows]


def _validate_images(images):
    if not isinstance(images, list) or len(images) > 6:
        raise HTTPException(400, "Можно добавить не более 6 фотографий")
    clean = []
    for image in images:
        if not isinstance(image, str) or len(image) > 1_100_000:
            raise HTTPException(400, "Фотография слишком большая")
        if image.startswith("https://"):
            parsed = urlparse(image)
            if not parsed.netloc:
                raise HTTPException(400, "Некорректная ссылка на фотографию")
            clean.append(image)
            continue
        match = re.fullmatch(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)", image)
        if not match:
            raise HTTPException(400, "Фотографии должны быть JPG, PNG или WebP")
        try:
            raw = base64.b64decode(match.group(2), validate=True)
        except ValueError:
            raise HTTPException(400, "Некорректный файл фотографии")
        if len(raw) > 800_000:
            raise HTTPException(400, "Размер одной фотографии после сжатия не должен превышать 800 КБ")
        clean.append(image)
    return clean


@router.get("/api/products")
async def public_products():
    return {"products": await get_active_products()}


@router.get("/api/store/settings")
async def public_store_settings():
    return await get_store_config()


@router.get("/api/loyalty/status")
async def loyalty_status(request: Request):
    init_data = request.headers.get("x-telegram-init-data", "")
    auth = parse_and_validate_init_data(init_data, os.getenv("BOT_TOKEN", ""))
    if not auth:
        raise HTTPException(403, "Откройте магазин через Telegram")
    return await get_loyalty_status(auth["user"]["id"])


@router.get("/api/promo/validate")
async def validate_promo(request: Request):
    init_data = request.headers.get("x-telegram-init-data", "")
    if not parse_and_validate_init_data(init_data, os.getenv("BOT_TOKEN", "")):
        raise HTTPException(403, "Откройте магазин через Telegram")
    code = request.query_params.get("code", "")
    try:
        subtotal = max(0, int(request.query_params.get("subtotal", "0")))
    except ValueError:
        raise HTTPException(400, "Некорректная сумма заказа")
    promo = await get_promo_discount(code, subtotal)
    if not promo:
        raise HTTPException(404, "Промокод недействителен или условия не выполнены")
    return promo


@router.get("/api/admin/products")
async def admin_products(request: Request):
    require_admin(request)
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT * FROM products ORDER BY created_at DESC")
    return {"products": [serialize_product(row) for row in rows]}


@router.post("/api/admin/products")
async def save_product(request: Request):
    require_admin(request)
    data = await request.json()
    if not isinstance(data, dict):
        raise HTTPException(400, "Некорректные данные товара")
    title = str(data.get("title", "")).strip()
    description = str(data.get("description", "")).strip()
    details = str(data.get("details", "")).strip()
    if not title or len(title) > 120 or len(description) > 1000 or len(details) > 1500:
        raise HTTPException(400, "Проверьте название и описание товара")
    try:
        price = int(data.get("price", 0))
    except (ValueError, TypeError):
        raise HTTPException(400, "Цена должна быть целым числом")
    if price < 1 or price > 1_000_000:
        raise HTTPException(400, "Цена должна быть от 1 до 1 000 000 ₽")
    images = _validate_images(data.get("images", []))
    product_id = str(data.get("id") or uuid.uuid4().hex)
    active = bool(data.get("active", True))
    async with _get_pool().acquire() as db:
        row = await db.fetchrow("""
            INSERT INTO products(id,title,description,details,price,images,active,updated_at)
            VALUES($1,$2,$3,$4,$5,$6::jsonb,$7,NOW())
            ON CONFLICT(id) DO UPDATE SET
                title=EXCLUDED.title,description=EXCLUDED.description,details=EXCLUDED.details,
                price=EXCLUDED.price,images=EXCLUDED.images,active=EXCLUDED.active,updated_at=NOW()
            RETURNING *
        """, product_id, title, description, details, price, json.dumps(images), active)
    return {"ok": True, "product": serialize_product(row)}


@router.delete("/api/admin/products/{product_id}")
async def disable_product(product_id: str, request: Request):
    require_admin(request)
    async with _get_pool().acquire() as db:
        result = await db.execute("UPDATE products SET active=FALSE,updated_at=NOW() WHERE id=$1", product_id)
    if result.endswith(" 0"):
        raise HTTPException(404, "Товар не найден")
    return {"ok": True}


@router.get("/api/admin/promos")
async def admin_promos(request: Request):
    require_admin(request)
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT * FROM promo_codes ORDER BY created_at DESC")
    return {"promos": [dict(row) for row in rows]}


@router.post("/api/admin/promos")
async def save_promo(request: Request):
    require_admin(request)
    data = await request.json()
    code = re.sub(r"[^A-Z0-9_-]", "", str(data.get("code", "")).upper())[:32]
    if len(code) < 3:
        raise HTTPException(400, "Код должен содержать минимум 3 символа")
    try:
        percent = int(data.get("discount_percent", 0))
        amount = int(data.get("discount_amount", 0))
        minimum = int(data.get("min_total", 0))
        max_uses = data.get("max_uses")
        max_uses = int(max_uses) if max_uses not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "Проверьте значения скидки")
    if (percent > 0) == (amount > 0) or not 0 <= percent <= 100 or amount < 0 or minimum < 0 or (max_uses is not None and max_uses < 1):
        raise HTTPException(400, "Укажите либо процент, либо фиксированную скидку")
    expires = data.get("expires_at") or None
    try:
        expires_at = datetime.fromisoformat(expires) if expires else None
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(400, "Некорректная дата окончания")
    async with _get_pool().acquire() as db:
        await db.execute("""
            INSERT INTO promo_codes(code,discount_percent,discount_amount,min_total,max_uses,expires_at,active)
            VALUES($1,$2,$3,$4,$5,$6,TRUE)
            ON CONFLICT(code) DO UPDATE SET
                discount_percent=EXCLUDED.discount_percent,discount_amount=EXCLUDED.discount_amount,
                min_total=EXCLUDED.min_total,max_uses=EXCLUDED.max_uses,
                expires_at=EXCLUDED.expires_at,active=TRUE
        """, code, percent, amount, minimum, max_uses, expires_at)
    return {"ok": True, "code": code}


@router.delete("/api/admin/promos/{code}")
async def disable_promo(code: str, request: Request):
    require_admin(request)
    async with _get_pool().acquire() as db:
        await db.execute("UPDATE promo_codes SET active=FALSE WHERE code=$1", code.upper())
    return {"ok": True}


@router.put("/api/admin/store/settings")
async def save_store_settings(request: Request):
    require_admin(request)
    data = await request.json()
    try:
        fee = max(0, min(100_000, int(data.get("delivery_fee", 0))))
        threshold = max(0, min(10_000_000, int(data.get("free_delivery_threshold", 0))))
        loyalty_percent = max(0, min(100, int(data.get("loyalty_discount_percent", 0))))
        loyalty_min_orders = max(1, min(1000, int(data.get("loyalty_min_orders", 3))))
    except (ValueError, TypeError):
        raise HTTPException(400, "Проверьте стоимость доставки и настройки скидки постоянным клиентам")
    enabled = bool(data.get("delivery_enabled", True))
    values = {
        "delivery_fee": str(fee),
        "free_delivery_threshold": str(threshold),
        "delivery_enabled": "true" if enabled else "false",
        "loyalty_discount_percent": str(loyalty_percent),
        "loyalty_min_orders": str(loyalty_min_orders),
    }
    async with _get_pool().acquire() as db:
        for key, value in values.items():
            await db.execute("""
                INSERT INTO store_settings(key,value) VALUES($1,$2)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value
            """, key, value)
    return await get_store_config()


@router.patch("/api/admin/orders/{order_id}/details")
async def edit_order_details(order_id: int, request: Request):
    require_admin(request)
    data = await request.json()
    allowed = {"customer_name", "phone", "fulfillment", "address", "total"}
    updates = {key: data[key] for key in allowed if key in data}
    if not updates:
        raise HTTPException(400, "Нет данных для изменения")
    if "customer_name" in updates:
        updates["customer_name"] = str(updates["customer_name"]).strip()[:100]
        if not updates["customer_name"]:
            raise HTTPException(400, "Имя не может быть пустым")
    if "phone" in updates:
        updates["phone"] = str(updates["phone"]).strip()[:40]
        if not updates["phone"]:
            raise HTTPException(400, "Телефон не может быть пустым")
    if "fulfillment" in updates and updates["fulfillment"] not in {"Самовывоз", "Доставка"}:
        raise HTTPException(400, "Некорректный способ получения")
    if "address" in updates:
        updates["address"] = str(updates["address"]).strip()[:500]
    if updates.get("fulfillment") == "Доставка" and len(updates.get("address", "")) < 8:
        raise HTTPException(400, "Для доставки нужен полный адрес")
    if "total" in updates:
        try:
            updates["total"] = max(0, min(10_000_000, int(updates["total"])))
        except (ValueError, TypeError):
            raise HTTPException(400, "Некорректная сумма")
    columns = list(updates)
    assignments = ", ".join("{}={}".format(name, "$" + str(index + 2)) for index, name in enumerate(columns))
    async with _get_pool().acquire() as db:
        row = await db.fetchrow(
            "UPDATE orders SET " + assignments + " WHERE id=$1 RETURNING id",
            order_id, *[updates[name] for name in columns],
        )
    if not row:
        raise HTTPException(404, "Заказ не найден")
    return {"ok": True}


@router.delete("/api/admin/orders/{order_id}")
async def delete_order(order_id: int, request: Request):
    require_admin(request)
    async with _get_pool().acquire() as db:
        row = await db.fetchrow("DELETE FROM orders WHERE id=$1 RETURNING id", order_id)
    if not row:
        raise HTTPException(404, "Заказ не найден")
    return {"ok": True}


@router.get("/api/admin/orders")
async def admin_orders(request: Request):
    require_admin(request)
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT * FROM orders ORDER BY id DESC LIMIT 100")
    return {"orders": [dict(row) for row in rows]}


@router.get("/api/admin/stats")
async def admin_stats(request: Request):
    require_admin(request)
    async with _get_pool().acquire() as db:
        row = await db.fetchrow("""
            SELECT COUNT(*)::INT AS orders_count,
                   COALESCE(SUM(total) FILTER (WHERE status <> 'Отменён'),0)::BIGINT AS revenue,
                   COUNT(*) FILTER (WHERE status='Новый')::INT AS new_orders,
                   COUNT(DISTINCT telegram_user_id) FILTER (WHERE telegram_user_id IS NOT NULL)::INT AS customers
            FROM orders
        """)
        products = await db.fetchval("SELECT COUNT(*) FROM products WHERE active=TRUE")
        promos = await db.fetchval("SELECT COUNT(*) FROM promo_codes WHERE active=TRUE")
    return {**dict(row), "active_products": int(products or 0), "active_promos": int(promos or 0)}


@router.patch("/api/admin/orders/{order_id}/status")
async def admin_set_order_status(order_id: int, request: Request):
    require_admin(request)
    data = await request.json()
    status = str(data.get("status", "")).strip()
    allowed = {"Новый", "Подтверждён", "Готовится", "Готов к выдаче", "Передан клиенту", "Отменён"}
    if status not in allowed:
        raise HTTPException(400, "Недопустимый статус заказа")
    async with _get_pool().acquire() as db:
        row = await db.fetchrow(
            "UPDATE orders SET status=$1 WHERE id=$2 RETURNING id,telegram_user_id,total",
            status, order_id,
        )
    if not row:
        raise HTTPException(404, "Заказ не найден")
    user_id = row["telegram_user_id"]
    token = os.getenv("BOT_TOKEN", "")
    if user_id and token:
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                await client.post(
                    "https://api.telegram.org/bot" + token + "/sendMessage",
                    json={"chat_id": user_id, "text": f"📦 Статус вашего заказа #{order_id}: {status}."},
                )
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Could not notify customer about order %s", order_id)
    return {"ok": True, "order_id": order_id, "status": status}


@router.post("/api/admin/broadcast")
async def admin_broadcast(request: Request):
    require_admin(request)
    data = await request.json()
    message = str(data.get("message", "")).strip()
    if not message or len(message) > 3500:
        raise HTTPException(400, "Текст рассылки должен содержать от 1 до 3500 символов")
    token = os.getenv("BOT_TOKEN", "")
    if not token:
        raise HTTPException(503, "Telegram-бот не настроен")
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT telegram_user_id FROM customers WHERE subscribed=TRUE")
    sent = 0
    failed = 0
    async with httpx.AsyncClient(timeout=10) as client:
        for row in rows:
            try:
                response = await client.post(
                    "https://api.telegram.org/bot" + token + "/sendMessage",
                    json={"chat_id": row["telegram_user_id"], "text": message},
                )
                if response.is_success and response.json().get("ok"):
                    sent += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
    return {"ok": True, "sent": sent, "failed": failed}


def online_payment_is_configured():
    return bool(os.getenv("YOOKASSA_SHOP_ID") and os.getenv("YOOKASSA_SECRET_KEY"))


async def create_yookassa_payment(order_id, amount):
    shop_id = os.getenv("YOOKASSA_SHOP_ID", "")
    secret = os.getenv("YOOKASSA_SECRET_KEY", "")
    return_url = os.getenv("WEBAPP_URL", "").strip() or "https://case-lab-gifts.onrender.com"
    if not shop_id or not secret:
        raise HTTPException(503, "Онлайн-оплата ещё не подключена: добавьте ключи ЮKassa в Render")
    payload = {
        "amount": {"value": f"{int(amount)}.00", "currency": "RUB"},
        "capture": True,
        "confirmation": {"type": "redirect", "return_url": return_url},
        "description": f"CASE LAB GIFTS · заказ #{order_id}",
        "metadata": {"order_id": str(order_id)},
    }
    async with httpx.AsyncClient(timeout=20, auth=(shop_id, secret)) as client:
        response = await client.post(
            "https://api.yookassa.ru/v3/payments",
            headers={"Idempotence-Key": "case-lab-order-" + str(order_id)},
            json=payload,
        )
        response.raise_for_status()
        payment = response.json()
    payment_id = payment.get("id")
    confirmation_url = (payment.get("confirmation") or {}).get("confirmation_url")
    if not payment_id or not confirmation_url:
        raise RuntimeError("ЮKassa не вернула ссылку на оплату")
    async with _get_pool().acquire() as db:
        await db.execute(
            "UPDATE orders SET payment_id=$1,payment_status=$2,payment_method='online' WHERE id=$3",
            payment_id, payment.get("status", "pending"), order_id,
        )
    return {"payment_id": payment_id, "payment_url": confirmation_url}


@router.post("/api/payments/yookassa/webhook")
async def yookassa_webhook(request: Request):
    if not online_payment_is_configured():
        raise HTTPException(503, "Платёжный провайдер не настроен")
    payload = await request.json()
    payment_id = ((payload.get("object") or {}).get("id")) if isinstance(payload, dict) else None
    if not payment_id:
        raise HTTPException(400, "Некорректное уведомление")
    shop_id = os.getenv("YOOKASSA_SHOP_ID", "")
    secret = os.getenv("YOOKASSA_SECRET_KEY", "")
    async with httpx.AsyncClient(timeout=15, auth=(shop_id, secret)) as client:
        response = await client.get("https://api.yookassa.ru/v3/payments/" + str(payment_id))
        response.raise_for_status()
        payment = response.json()
    metadata = payment.get("metadata") or {}
    try:
        order_id = int(metadata.get("order_id", 0))
    except (TypeError, ValueError):
        order_id = 0
    paid = payment.get("status") == "succeeded" and payment.get("paid") is True
    notified_user_id = None
    async with _get_pool().acquire() as db:
        if paid:
            row = await db.fetchrow(
                """UPDATE orders SET payment_status='paid'
                   WHERE id=$1 AND payment_id=$2 AND payment_status <> 'paid'
                   RETURNING telegram_user_id, total""",
                order_id, str(payment_id),
            )
            if row:
                notified_user_id = row["telegram_user_id"]
        else:
            await db.execute(
                "UPDATE orders SET payment_status=$1 WHERE id=$2 AND payment_id=$3 AND payment_status <> 'paid'",
                str(payment.get("status", "pending")), order_id, str(payment_id),
            )
    if notified_user_id and os.getenv("BOT_TOKEN"):
        from aiogram import Bot
        messenger = Bot(os.getenv("BOT_TOKEN"))
        try:
            await messenger.send_message(
                notified_user_id,
                f"✅ Оплата заказа #{order_id} на сумму {int(payment.get('amount', {}).get('value', '0').split('.')[0])} ₽ получена. Спасибо за покупку в CASE LAB GIFTS!",
            )
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Could not notify customer about paid order %s", order_id)
        finally:
            await messenger.session.close()
    return {"ok": True}
