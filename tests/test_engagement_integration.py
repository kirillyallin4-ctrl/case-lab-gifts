import hashlib
import hmac
import json
import os
import time
import unittest
from urllib.parse import urlencode

from starlette.requests import Request

from app.commerce import init_commerce_db, register_customer
from app.database import _get_pool, close_db, init_db
from app.engagement import (
    _ref_code,
    award_order_rewards,
    attach_referral,
    create_product_review,
    init_engagement_db,
)


@unittest.skipUnless(os.getenv("DATABASE_URL"), "PostgreSQL integration database is not configured")
class EngagementDatabaseIntegrationTests(unittest.IsolatedAsyncioTestCase):
    USER_A = 880000000101
    USER_B = 880000000102
    PRODUCT_ID = "ci-integration-gift"

    async def asyncSetUp(self):
        await init_db()
        await init_commerce_db()
        await init_engagement_db()
        async with _get_pool().acquire() as db:
            await db.execute("DELETE FROM product_reviews WHERE product_id=$1", self.PRODUCT_ID)
            await db.execute("DELETE FROM points_ledger WHERE telegram_user_id=ANY($1::bigint[])", [self.USER_A, self.USER_B])
            await db.execute("DELETE FROM customer_wallets WHERE telegram_user_id=ANY($1::bigint[])", [self.USER_A, self.USER_B])
            await db.execute("DELETE FROM customer_referrals WHERE referred_user_id=ANY($1::bigint[])", [self.USER_A, self.USER_B])
            await db.execute("DELETE FROM abandoned_carts WHERE telegram_user_id=ANY($1::bigint[])", [self.USER_A, self.USER_B])
            await db.execute("DELETE FROM orders WHERE telegram_user_id=ANY($1::bigint[])", [self.USER_A, self.USER_B])
            await db.execute("DELETE FROM customers WHERE telegram_user_id=ANY($1::bigint[])", [self.USER_A, self.USER_B])
            await db.execute("DELETE FROM products WHERE id=$1", self.PRODUCT_ID)
            await db.execute(
                "INSERT INTO products(id,title,price) VALUES($1,$2,1000)",
                self.PRODUCT_ID,
                "Integration Gift",
            )
        await register_customer(self.USER_A, "ci_referrer", "CI Referrer")
        await register_customer(self.USER_B, "ci_buyer", "CI Buyer")

    async def asyncTearDown(self):
        await close_db()

    async def _insert_delivered_order(self, user_id, total=1250):
        async with _get_pool().acquire() as db:
            return await db.fetchval(
                """INSERT INTO orders(customer_name,phone,items,total,fulfillment,address,status,telegram_user_id)
                   VALUES('CI Test','+70000000000','Integration Gift × 1',$1,'Самовывоз','', 'Передан клиенту',$2)
                   RETURNING id""",
                total,
                user_id,
            )

    def _signed_request(self, user_id, payload):
        token = os.environ["BOT_TOKEN"]
        fields = {
            "auth_date": str(int(time.time())),
            "user": json.dumps({"id": user_id}, separators=(",", ":")),
        }
        check_string = "\\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        fields["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
        init_data = urlencode(fields)
        body = json.dumps(payload).encode()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        scope = {
            "type": "http", "method": "POST", "path": "/api/reviews",
            "headers": [(b"x-telegram-init-data", init_data.encode())],
        }
        return Request(scope, receive)

    async def test_purchase_points_are_idempotent(self):
        order_id = await self._insert_delivered_order(self.USER_A, 1250)
        await award_order_rewards(order_id)
        await award_order_rewards(order_id)
        async with _get_pool().acquire() as db:
            points = await db.fetchval("SELECT points FROM customer_wallets WHERE telegram_user_id=$1", self.USER_A)
            ledger_count = await db.fetchval("SELECT COUNT(*) FROM points_ledger WHERE source_key=$1", f"order:{order_id}")
        self.assertEqual(points, 12)
        self.assertEqual(ledger_count, 1)

    async def test_referral_rewards_both_users_after_first_delivery(self):
        self.assertTrue(await attach_referral(self.USER_B, _ref_code(self.USER_A)))
        order_id = await self._insert_delivered_order(self.USER_B, 500)
        await award_order_rewards(order_id)
        await award_order_rewards(order_id)
        async with _get_pool().acquire() as db:
            buyer_points = await db.fetchval("SELECT points FROM customer_wallets WHERE telegram_user_id=$1", self.USER_B)
            referrer_points = await db.fetchval("SELECT points FROM customer_wallets WHERE telegram_user_id=$1", self.USER_A)
        self.assertEqual(buyer_points, 105)
        self.assertEqual(referrer_points, 100)

    async def test_review_requires_signed_owner_and_cascades_with_order(self):
        order_id = await self._insert_delivered_order(self.USER_A, 1000)
        request = self._signed_request(self.USER_A, {
            "product_id": self.PRODUCT_ID,
            "order_id": order_id,
            "rating": 5,
            "text": "CI integration review",
        })
        response = await create_product_review(request)
        self.assertTrue(response["ok"])
        async with _get_pool().acquire() as db:
            pending = await db.fetchval("SELECT COUNT(*) FROM product_reviews WHERE order_id=$1 AND approved=FALSE", order_id)
            await db.execute("DELETE FROM orders WHERE id=$1", order_id)
            remaining = await db.fetchval("SELECT COUNT(*) FROM product_reviews WHERE order_id=$1", order_id)
        self.assertEqual(pending, 1)
        self.assertEqual(remaining, 0)


if __name__ == "__main__":
    unittest.main()
