import json
import os
import re

from fastapi import APIRouter, HTTPException, Request
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

from app.database import _get_pool
from app.security import parse_and_validate_init_data

router = APIRouter()


def _user(request: Request):
    auth = parse_and_validate_init_data(
        request.headers.get("x-telegram-init-data", ""),
        os.getenv("BOT_TOKEN", ""),
    )
    if not auth:
        raise HTTPException(403, "Откройте магазин через Telegram")
    return auth["user"]


async def _json_object(request: Request):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный JSON")
    if not isinstance(payload, dict):
        raise HTTPException(400, "Некорректный запрос")
    return payload


def _ref_code(user_id: int) -> str:
    # Stable, non-secret referral identifier. It is not an authentication token.
    import hashlib
    return hashlib.sha256(("case-lab-ref:" + str(user_id)).encode()).hexdigest()[:10].upper()


def _order_contains_product(items: str, title: str) -> bool:
    """Match a complete product line in the legacy order-items text."""
    if not items or not title:
        return False
    pattern = r"(?:^|,\s*)" + re.escape(title) + r"\s×\s[1-9][0-9]*(?:,|$)"
    return re.search(pattern, str(items)) is not None


async def init_engagement_db():
    async with _get_pool().acquire() as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS customer_wallets(
                telegram_user_id BIGINT PRIMARY KEY,
                points BIGINT NOT NULL DEFAULT 0 CHECK(points >= 0),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE IF NOT EXISTS points_ledger(
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL,
                points INTEGER NOT NULL,
                reason TEXT NOT NULL,
                source_key TEXT NOT NULL UNIQUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE IF NOT EXISTS customer_referrals(
                referred_user_id BIGINT PRIMARY KEY,
                referrer_user_id BIGINT NOT NULL,
                rewarded_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CHECK(referred_user_id <> referrer_user_id)
            );
            CREATE TABLE IF NOT EXISTS product_reviews(
                id BIGSERIAL PRIMARY KEY,
                product_id TEXT NOT NULL REFERENCES products(id),
                telegram_user_id BIGINT NOT NULL,
                order_id BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                review_text TEXT NOT NULL DEFAULT '',
                approved BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(product_id, telegram_user_id, order_id)
            );
            CREATE TABLE IF NOT EXISTS abandoned_carts(
                telegram_user_id BIGINT PRIMARY KEY,
                cart_json JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                reminder_sent_at TIMESTAMPTZ
            );
            CREATE INDEX IF NOT EXISTS abandoned_carts_due_idx
                ON abandoned_carts(updated_at) WHERE reminder_sent_at IS NULL;
        """)


async def attach_referral(new_user_id: int, code: str):
    clean = str(code or "").strip().upper()
    if not clean:
        return False
    # Referral code is deterministic for the referrer's Telegram ID. Resolve only
    # customers already registered with the bot; never trust a supplied raw ID.
    async with _get_pool().acquire() as db:
        rows = await db.fetch("SELECT telegram_user_id FROM customers")
        referrer = next((int(r["telegram_user_id"]) for r in rows
                         if _ref_code(int(r["telegram_user_id"])) == clean), None)
        if not referrer or referrer == int(new_user_id):
            return False
        await db.execute("""
            INSERT INTO customer_referrals(referred_user_id,referrer_user_id)
            VALUES($1,$2) ON CONFLICT(referred_user_id) DO NOTHING
        """, int(new_user_id), referrer)
    return True


async def award_order_rewards(order_id: int):
    """Idempotently award points after an order reaches the delivered state."""
    async with _get_pool().acquire() as db:
        async with db.transaction():
            order = await db.fetchrow("""
                SELECT telegram_user_id,total,status FROM orders WHERE id=$1 FOR UPDATE
            """, int(order_id))
            if not order or not order["telegram_user_id"] or order["status"] != "Передан клиенту":
                return False
            user_id = int(order["telegram_user_id"])
            points = int(order["total"]) // 100
            if points > 0:
                inserted = await db.fetchrow("""
                    INSERT INTO points_ledger(telegram_user_id,points,reason,source_key)
                    VALUES($1,$2,'Покупка','order:' || $3::text)
                    ON CONFLICT(source_key) DO NOTHING RETURNING id
                """, user_id, points, str(order_id))
                if inserted:
                    await db.execute("""
                        INSERT INTO customer_wallets(telegram_user_id,points)
                        VALUES($1,$2)
                        ON CONFLICT(telegram_user_id) DO UPDATE
                        SET points=customer_wallets.points+EXCLUDED.points,updated_at=NOW()
                    """, user_id, points)
            referral = await db.fetchrow("""
                SELECT referrer_user_id FROM customer_referrals
                WHERE referred_user_id=$1 AND rewarded_at IS NULL FOR UPDATE
            """, user_id)
            if referral:
                referrer = int(referral["referrer_user_id"])
                for recipient, suffix in ((user_id, "referred"), (referrer, "referrer")):
                    key = "referral:" + str(user_id) + ":" + suffix
                    added = await db.fetchrow("""
                        INSERT INTO points_ledger(telegram_user_id,points,reason,source_key)
                        VALUES($1,100,'Бонус за приглашение',$2)
                        ON CONFLICT(source_key) DO NOTHING RETURNING id
                    """, recipient, key)
                    if added:
                        await db.execute("""
                            INSERT INTO customer_wallets(telegram_user_id,points)
                            VALUES($1,100)
                            ON CONFLICT(telegram_user_id) DO UPDATE
                            SET points=customer_wallets.points+100,updated_at=NOW()
                        """, recipient)
                await db.execute("""
                    UPDATE customer_referrals SET rewarded_at=NOW()
                    WHERE referred_user_id=$1 AND rewarded_at IS NULL
                """, user_id)
    return True


@router.get("/api/engagement/summary")
async def engagement_summary(request: Request):
    user = _user(request)
    user_id = int(user["id"])
    async with _get_pool().acquire() as db:
        wallet = await db.fetchval(
            "SELECT points FROM customer_wallets WHERE telegram_user_id=$1", user_id
        )
        invited = await db.fetchval(
            "SELECT COUNT(*) FROM customer_referrals WHERE referrer_user_id=$1", user_id
        )
    code = _ref_code(user_id)
    bot_name = os.getenv("BOT_USERNAME", "caselab_shop_bot").lstrip("@")
    return {
        "points": int(wallet or 0),
        "points_per_100_rub": 1,
        "referral_code": code,
        "referral_link": "https://t.me/" + bot_name + "?start=ref_" + code,
        "invited_count": int(invited or 0),
        "referral_reward_points": 100,
    }


@router.post("/api/cart/snapshot")
async def save_cart_snapshot(request: Request):
    user = _user(request)
    payload = await _json_object(request)
    items = payload.get("items")
    if not isinstance(items, list) or len(items) > 50:
        raise HTTPException(400, "Некорректная корзина")
    clean = []
    for item in items:
        if not isinstance(item, dict):
            continue
        product_id = str(item.get("id", ""))[:100]
        try:
            quantity = int(item.get("quantity", 0))
        except (TypeError, ValueError):
            continue
        if product_id and 1 <= quantity <= 20:
            clean.append({"id": product_id, "quantity": quantity})
    async with _get_pool().acquire() as db:
        if clean:
            await db.execute("""
                INSERT INTO abandoned_carts(telegram_user_id,cart_json,updated_at,reminder_sent_at)
                VALUES($1,$2::jsonb,NOW(),NULL)
                ON CONFLICT(telegram_user_id) DO UPDATE SET
                    cart_json=EXCLUDED.cart_json,updated_at=NOW(),reminder_sent_at=NULL
            """, int(user["id"]), json.dumps(clean))
        else:
            await db.execute(
                "DELETE FROM abandoned_carts WHERE telegram_user_id=$1", int(user["id"])
            )
    return {"ok": True}


@router.get("/api/products/{product_id}/reviews")
async def public_product_reviews(product_id: str):
    async with _get_pool().acquire() as db:
        rows = await db.fetch("""
            SELECT rating,review_text,created_at FROM product_reviews
            WHERE product_id=$1 AND approved=TRUE
            ORDER BY created_at DESC LIMIT 50
        """, product_id)
    return {"reviews": [
        {"rating": r["rating"], "text": r["review_text"],
         "created_at": r["created_at"].isoformat()} for r in rows
    ]}


@router.post("/api/reviews")
async def create_product_review(request: Request):
    user = _user(request)
    data = await _json_object(request)
    product_id = str(data.get("product_id", "")).strip()[:100]
    try:
        order_id = int(data.get("order_id", 0))
        rating = int(data.get("rating", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Проверьте оценку и номер заказа")
    review_text = str(data.get("text", "")).strip()[:1000]
    if not product_id or not 1 <= rating <= 5:
        raise HTTPException(400, "Оценка должна быть от 1 до 5")
    async with _get_pool().acquire() as db:
        order = await db.fetchrow("""
            SELECT items FROM orders
            WHERE id=$1 AND telegram_user_id=$2 AND status='Передан клиенту'
        """, order_id, int(user["id"]))
        product = await db.fetchrow("SELECT title FROM products WHERE id=$1", product_id)
        if not order or not product or not _order_contains_product(order["items"], product["title"]):
            raise HTTPException(403, "Оставить отзыв можно только на полученный товар из своего заказа")
        row = await db.fetchrow("""
            INSERT INTO product_reviews(product_id,telegram_user_id,order_id,rating,review_text)
            VALUES($1,$2,$3,$4,$5)
            ON CONFLICT(product_id,telegram_user_id,order_id) DO UPDATE
            SET rating=EXCLUDED.rating,review_text=EXCLUDED.review_text,approved=FALSE
            RETURNING id
        """, product_id, int(user["id"]), order_id, rating, review_text)
    return {"ok": True, "review_id": row["id"], "message": "Отзыв отправлен на проверку модератору"}


@router.get("/api/admin/engagement/reviews")
async def admin_reviews(request: Request):
    from app.commerce import require_admin
    require_admin(request)
    async with _get_pool().acquire() as db:
        rows = await db.fetch("""
            SELECT r.id,r.product_id,p.title,r.rating,r.review_text,r.created_at
            FROM product_reviews r JOIN products p ON p.id=r.product_id
            WHERE r.approved=FALSE ORDER BY r.created_at ASC LIMIT 100
        """)
    return {"reviews": [
        {"id":r["id"],"product_id":r["product_id"],"title":r["title"],
         "rating":r["rating"],"text":r["review_text"],"created_at":r["created_at"].isoformat()}
        for r in rows
    ]}


@router.patch("/api/admin/engagement/reviews/{review_id}")
async def moderate_review(review_id: int, request: Request):
    from app.commerce import require_admin
    require_admin(request)
    data = await _json_object(request)
    if not isinstance(data.get("approved", False), bool):
        raise HTTPException(400, "Некорректный статус модерации")
    approved = data.get("approved", False)
    async with _get_pool().acquire() as db:
        row = await db.fetchrow("""
            UPDATE product_reviews SET approved=$2 WHERE id=$1 RETURNING id
        """, review_id, approved)
    if not row:
        raise HTTPException(404, "Отзыв не найден")
    return {"ok": True, "approved": approved}


@router.delete("/api/admin/engagement/reviews/{review_id}")
async def reject_review(review_id: int, request: Request):
    """Reject and remove a pending review instead of leaving it in the queue."""
    from app.commerce import require_admin
    require_admin(request)
    async with _get_pool().acquire() as db:
        result = await db.execute(
            "DELETE FROM product_reviews WHERE id=$1 AND approved=FALSE", review_id
        )
    if result.endswith(" 0"):
        raise HTTPException(404, "Ожидающий отзыв не найден")
    return {"ok": True, "deleted": True}


async def send_abandoned_cart_reminders(bot):
    """Send at most one reminder per unchanged cart after 60 minutes."""
    if not bot:
        return 0
    async with _get_pool().acquire() as db:
        async with db.transaction():
            rows = await db.fetch("""
                SELECT telegram_user_id,cart_json FROM abandoned_carts
                WHERE reminder_sent_at IS NULL
                  AND updated_at < NOW() - INTERVAL '60 minutes'
                ORDER BY updated_at ASC LIMIT 50
                FOR UPDATE SKIP LOCKED
            """)
            if not rows:
                return 0
            ids = [int(row["telegram_user_id"]) for row in rows]
            await db.execute("""
                UPDATE abandoned_carts SET reminder_sent_at=NOW()
                WHERE telegram_user_id=ANY($1::bigint[])
            """, ids)
    sent = 0
    for row in rows:
        try:
            items = row["cart_json"] if isinstance(row["cart_json"], list) else json.loads(row["cart_json"])
            if not items:
                continue
            await bot.send_message(
                int(row["telegram_user_id"]),
                "🛍 Вы оставили товары в корзине CASE LAB GIFTS. "
                "Если покупка ещё актуальна, вернитесь в магазин и завершите заказ.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(
                        text="Открыть магазин",
                        web_app=WebAppInfo(
                            url=(os.getenv("WEBAPP_URL", "").strip() or "https://case-lab-gifts.onrender.com")
                        ),
                    )
                ]]),
            )
            sent += 1
        except Exception:
            # Release the claim so a temporary Telegram failure can be retried.
            async with _get_pool().acquire() as db:
                await db.execute(
                    "UPDATE abandoned_carts SET reminder_sent_at=NULL WHERE telegram_user_id=$1",
                    int(row["telegram_user_id"]),
                )
            continue
    return sent
