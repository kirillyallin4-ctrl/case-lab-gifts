import os
import asyncio
import logging
import base64
import io
import json
import hashlib
import hmac
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    Update,
    CallbackQuery,
    WebAppInfo,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BotCommand,
    MenuButtonWebApp,
)

from app.database import init_db, close_db, create_order, get_orders, set_status, get_customer_orders, get_customer_profile, get_order_stats, search_orders, _get_pool
from app.security import parse_and_validate_init_data
from app.engagement import (
    router as engagement_router, init_engagement_db, attach_referral,
    award_order_rewards, send_abandoned_cart_reminders,
)
from app.commerce import (
    router as commerce_router, init_commerce_db, get_active_products,
    get_store_config, get_promo_discount, consume_promo, register_customer,
    set_customer_subscription, get_subscriber_ids, create_yookassa_payment,
    online_payment_is_configured, calculate_loyalty_discount,
    reserve_product_stock, release_product_stock,
)


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {
    int(value)
    for value in (
        os.getenv("ADMIN_IDS", "") + "," + os.getenv("EXTRA_ADMIN_IDS", "")
    ).replace(" ", "").split(",")
    if value.isdigit()
}
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
STORE_URL = (
    WEBAPP_URL
    if WEBAPP_URL.startswith("https://")
    else "https://case-lab-gifts.onrender.com"
)

bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher()
logger = logging.getLogger(__name__)

BOT_WEBHOOK_BASE_URL = os.getenv(
    "BOT_WEBHOOK_BASE_URL", STORE_URL
).strip().rstrip("/")
BOT_WEBHOOK_SECRET = hashlib.sha256(BOT_TOKEN.encode()).hexdigest() if BOT_TOKEN else ""

BOT_SHORT_DESCRIPTION = (
    "Подарочные наборы, сладости и стильное оформление. "
    "Собери подарок под свой вкус и бюджет!"
)
BOT_DESCRIPTION = (
    "🎁 CASE LAB GIFTS — подарки, которые вызывают эмоции!\n\n"
    "Стильные подарочные наборы, сладости и приятные сюрпризы, красивое "
    "оформление и индивидуальная комплектация под твой вкус и бюджет.\n\n"
    "💰 Подарки от 1 000 до 2 000 ₽\n"
    "🚚 Доставка и самовывоз.\n\n"
    "Выбирай готовый набор или собери свой и радуй близких!"
)

ORDER_STATUSES = {
    "confirm": "Подтверждён",
    "working": "Готовится",
    "ready": "Готов к выдаче",
    "delivered": "Передан клиенту",
    "cancel": "Отменён",
}


def main_menu(user_id: int) -> ReplyKeyboardMarkup:
    # Reply-keyboard buttons only send text. Fully interactive Mini Apps must
    # be opened from an inline WebApp button or the bot menu button so Telegram
    # supplies the signed initData required by checkout and the customer account.
    rows = [
        [
            KeyboardButton(text="🛍 Открыть магазин"),
            KeyboardButton(text="👤 Личный кабинет"),
        ],
    ]
    if user_id in ADMIN_IDS:
        rows.append([
            KeyboardButton(text="🛠 Админ-панель"),
            KeyboardButton(text="📦 Заказы"),
        ])
    rows.extend([
        [
            KeyboardButton(text="📦 Мои заказы"),
            KeyboardButton(text="📩 Связаться с продавцом"),
        ],
        [KeyboardButton(text="ℹ️ Помощь")],
    ])

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выберите действие",
    )


def store_inline_keyboard() -> InlineKeyboardMarkup:
    """A second, explicit Mini App launch button for Telegram private chats."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                text="🛍 Открыть магазин",
                web_app=WebAppInfo(url=STORE_URL),
            )],
            [InlineKeyboardButton(
                text="👤 Личный кабинет",
                web_app=WebAppInfo(url=STORE_URL + "/account"),
            )],
        ]
    )


@dp.message(F.text == "🛍 Открыть магазин")
async def open_store(message: Message):
    await message.answer(
        "🛍 Открой магазин кнопкой ниже. Она запускает полноценное Mini App с авторизацией Telegram:",
        reply_markup=store_inline_keyboard(),
    )


@dp.message(F.text == "👤 Личный кабинет")
async def open_account(message: Message):
    await message.answer(
        "👤 Открой личный кабинет кнопкой ниже:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(
                    text="👤 Открыть личный кабинет",
                    web_app=WebAppInfo(url=STORE_URL + "/account"),
                )
            ]]
        ),
    )


@dp.message(Command("myorders"))
@dp.message(F.text == "📦 Мои заказы")
async def customer_my_orders(message: Message):
    orders = await get_customer_orders(message.from_user.id, 10)
    if not orders:
        return await message.answer(
            "📦 У тебя пока нет заказов. Когда оформишь покупку, она появится здесь.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🛍 Открыть магазин", web_app=WebAppInfo(url=STORE_URL))
            ]]),
        )
    lines = ["📦 ТВОИ ПОСЛЕДНИЕ ЗАКАЗЫ", ""]
    for order in orders:
        payment = "Оплачено" if order.get("payment_status") == "paid" else "Ожидает оплаты"
        lines.append(
            f"Заказ #{order['id']} · {order.get('status') or 'Статус уточняется'}\n"
            f"{order.get('total', 0)} ₽ · {payment}"
        )
        lines.append("")
    await message.answer(
        "\n".join(lines).strip(),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 Подробности и история", web_app=WebAppInfo(url=STORE_URL + "/account"))],
            [InlineKeyboardButton(text="🛍 Вернуться в магазин", web_app=WebAppInfo(url=STORE_URL))],
        ]),
    )


def order_status_keyboard(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить",
                    callback_data=f"ost:{order_id}:confirm",
                ),
                InlineKeyboardButton(
                    text="🔧 Готовится",
                    callback_data=f"ost:{order_id}:working",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎁 Готов к выдаче",
                    callback_data=f"ost:{order_id}:ready",
                ),
                InlineKeyboardButton(
                    text="📬 Передан клиенту",
                    callback_data=f"ost:{order_id}:delivered",
                ),
            ],
            [InlineKeyboardButton(
                text="❌ Отменить",
                callback_data=f"ost:{order_id}:cancel",
            )],
            [InlineKeyboardButton(
                text="🗑 Удалить заказ",
                callback_data=f"orddel:{order_id}",
            )],
        ]
    )


def format_order(order: dict) -> str:
    return (
        f"🛍 Заказ #{order['id']}\n"
        f"Имя: {order['customer_name']}\n"
        f"Телефон: {order['phone']}\n"
        f"Товары: {order['items']}\n"
        f"Сумма: {order['total']} ₽\n"
        f"Получение: {order['fulfillment']}\n"
        f"Адрес: {order['address'] or '—'}\n"
        f"Статус: {order['status']}"
    )



support_waiting = set()
admin_states = {}


def admin_tools_keyboard():
    """Compact, thumb-friendly admin controls for Telegram on phones."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🖥 ОТКРЫТЬ АДМИН-ПАНЕЛЬ",
            web_app=WebAppInfo(url=STORE_URL + "/admin"),
        )],
        [
            InlineKeyboardButton(text="📦 Заказы", callback_data="adm:orders"),
            InlineKeyboardButton(text="📊 Статистика", callback_data="adm:stats"),
        ],
        [
            InlineKeyboardButton(text="🖼 Товары и фото", callback_data="adm:products"),
            InlineKeyboardButton(text="🎟 Промокоды", callback_data="adm:promos"),
        ],
        [InlineKeyboardButton(text="📣 Рассылка", callback_data="adm:broadcast")],
        [InlineKeyboardButton(text="✖ Закрыть", callback_data="adm:cancel")],
    ])


@dp.message(Command("manage"))
@dp.message(F.text.in_({"🛠 Управление магазином", "🛠 Админ-панель"}))
async def admin_tools(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("⛔ Нет доступа.")
    admin_states.pop(message.from_user.id, None)
    await message.answer("🛠 Управление CASE LAB GIFTS\nВыбери действие:", reply_markup=admin_tools_keyboard())


@dp.callback_query(F.data.startswith("adm:"))
async def admin_tools_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id not in ADMIN_IDS:
        return await callback.answer("Нет доступа.", show_alert=True)
    action = callback.data.split(":", 1)[1]
    if action == "cancel":
        admin_states.pop(user_id, None)
        await callback.answer("Закрыто")
        if callback.message:
            await callback.message.edit_text("Управление закрыто.")
        return
    if action == "orders":
        orders = await search_orders("", "Активные", 20)
        await callback.answer()
        if not orders:
            return await callback.message.answer("📦 Пока заказов нет.", reply_markup=admin_tools_keyboard())
        await callback.message.answer(
            f"📦 Последние {len(orders)} заказ(ов). Выбирай статус под каждым заказом.",
            reply_markup=admin_tools_keyboard(),
        )
        for order in orders:
            await callback.message.answer(format_order(order), reply_markup=order_status_keyboard(order["id"]))
        return
    if action == "stats":
        stats = await get_order_stats()
        await callback.answer()
        return await callback.message.answer(
            "📊 Статистика CASE LAB GIFTS\n"
            f"Заказов: {stats['orders_count']}\n"
            f"Выручка (без отменённых): {stats['revenue']} ₽\n"
            f"Новых заказов: {stats['new_orders']}\n"
            f"Клиентов: {stats['customers']}",
            reply_markup=admin_tools_keyboard(),
        )
    if action == "broadcast":
        admin_states[user_id] = {"step": "broadcast_text"}
        await callback.answer()
        return await callback.message.answer("📣 Отправь текст рассылки. Я сначала покажу предпросмотр и попрошу подтверждение.")
    if action == "broadcast_send":
        state = admin_states.get(user_id)
        if not state or state.get("step") != "broadcast_confirm":
            return await callback.answer("Рассылка уже закрыта. Начни заново.", show_alert=True)
        message_text = state["message"]
        admin_states.pop(user_id, None)
        await callback.answer("Рассылка запущена")
        sent = 0
        failed = 0
        for customer_id in await get_subscriber_ids():
            try:
                await bot.send_message(customer_id, message_text)
                sent += 1
            except Exception:
                failed += 1
                logger.exception("Telegram broadcast failed for customer %s", customer_id)
        return await callback.message.answer(
            f"📣 Рассылка завершена.\nОтправлено: {sent}\nНе доставлено: {failed}",
            reply_markup=admin_tools_keyboard(),
        )
    if action == "broadcast_cancel":
        admin_states.pop(user_id, None)
        await callback.answer("Рассылка отменена")
        return await callback.message.answer("Рассылка отменена.", reply_markup=admin_tools_keyboard())
    if action == "products":
        async with _get_pool().acquire() as db:
            rows = await db.fetch("SELECT id,title,price FROM products ORDER BY created_at DESC")
        if not rows:
            await callback.answer()
            return await callback.message.answer("Каталог пуст. Сначала добавь товар через магазин, затем здесь можно загрузить к нему фото.")
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"📷 {row['title'][:35]} · {row['price']} ₽", callback_data=f"adm:photo:{row['id']}")]
            for row in rows[:30]
        ] + [[InlineKeyboardButton(text="↩ Назад", callback_data="adm:home")]])
        await callback.answer()
        return await callback.message.answer("Выбери товар, к которому добавить фотографию:", reply_markup=keyboard)
    if action.startswith("photo:"):
        product_id = action.split(":", 1)[1]
        admin_states[user_id] = {"step": "product_photo", "product_id": product_id}
        await callback.answer()
        return await callback.message.answer("Отправь фотографию этого товара сюда обычным фото (не файлом). До 6 фотографий на товар.")
    if action == "promos":
        async with _get_pool().acquire() as db:
            rows = await db.fetch("SELECT code,discount_percent,discount_amount,used_count,active FROM promo_codes ORDER BY created_at DESC")
        lines = ["🎟 Промокоды:"]
        buttons = []
        for row in rows:
            discount = f"{row['discount_percent']}%" if row["discount_percent"] else f"{row['discount_amount']} ₽"
            lines.append(f"{'🟢' if row['active'] else '⚪'} {row['code']} · {discount} · использован {row['used_count']} раз")
            if row["active"]:
                buttons.append([InlineKeyboardButton(text=f"Отключить {row['code']}", callback_data=f"adm:disable:{row['code']}")])
        buttons.append([InlineKeyboardButton(text="➕ Создать промокод", callback_data="adm:addpromo")])
        buttons.append([InlineKeyboardButton(text="↩ Назад", callback_data="adm:home")])
        await callback.answer()
        return await callback.message.answer("\n".join(lines) if rows else "Промокодов пока нет.", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    if action == "home":
        admin_states.pop(user_id, None)
        await callback.answer()
        return await callback.message.answer("🛠 Управление магазином:", reply_markup=admin_tools_keyboard())
    if action == "addpromo":
        admin_states[user_id] = {"step": "promo_code"}
        await callback.answer()
        return await callback.message.answer("Введи название промокода, например GIFT10.")
    if action in {"type_percent", "type_amount"}:
        state = admin_states.get(user_id)
        if not state or state.get("step") != "promo_type":
            return await callback.answer("Начни создание промокода заново.", show_alert=True)
        state["discount_type"] = "percent" if action == "type_percent" else "amount"
        state["step"] = "promo_discount"
        await callback.answer()
        return await callback.message.answer("Введи размер скидки числом (без знака % или ₽).")
    if action.startswith("disable:"):
        code = action.split(":", 1)[1].upper()
        async with _get_pool().acquire() as db:
            await db.execute("UPDATE promo_codes SET active=FALSE WHERE code=$1", code)
        await callback.answer(f"{code} отключён")
        return await callback.message.answer(f"Промокод {code} отключён.")


@dp.message(F.photo)
async def admin_product_photo(message: Message):
    user_id = message.from_user.id
    state = admin_states.get(user_id)
    if user_id not in ADMIN_IDS or not state or state.get("step") != "product_photo":
        return
    try:
        photo = message.photo[-1]
        buffer = io.BytesIO()
        await bot.download(photo.file_id, destination=buffer)
        raw = buffer.getvalue()
        if not raw or len(raw) > 800_000:
            return await message.answer("Фото слишком большое. Отправь изображение до 800 КБ.")
        image_data = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
        async with _get_pool().acquire() as db:
            row = await db.fetchrow("SELECT images FROM products WHERE id=$1", state["product_id"])
            if not row:
                admin_states.pop(user_id, None)
                return await message.answer("Товар не найден. Обнови список товаров.")
            images = row["images"] if isinstance(row["images"], list) else json.loads(row["images"] or "[]")
            if len(images) >= 6:
                admin_states.pop(user_id, None)
                return await message.answer("У товара уже есть 6 фотографий. Удали одну в админ-панели, чтобы заменить её.")
            images.append(image_data)
            await db.execute("UPDATE products SET images=$2::jsonb,updated_at=NOW() WHERE id=$1", state["product_id"], json.dumps(images))
        admin_states.pop(user_id, None)
        await message.answer("✅ Фотография добавлена к товару и сохранена в каталоге.")
    except Exception:
        logger.exception("Could not save product photo from Telegram")
        await message.answer("Не удалось сохранить фото. Попробуй отправить JPG до 800 КБ.")


@dp.message(F.text, lambda message: message.from_user.id in admin_states)
async def admin_promo_text(message: Message):
    user_id = message.from_user.id
    state = admin_states.get(user_id)
    if user_id not in ADMIN_IDS or not state:
        return
    value = (message.text or "").strip()
    step = state.get("step")
    if step == "broadcast_text":
        if not value or len(value) > 3500:
            return await message.answer("Текст должен содержать от 1 до 3500 символов.")
        state["message"] = value
        state["step"] = "broadcast_confirm"
        return await message.answer(
            "Предпросмотр рассылки:\n\n" + value + "\n\nОтправить подписанным клиентам?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✅ Отправить", callback_data="adm:broadcast_send")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:broadcast_cancel")],
            ]),
        )
    if step == "promo_code":
        code = value.upper()
        if len(code) < 3 or len(code) > 32 or not all(c.isalnum() or c in "_-" for c in code):
            return await message.answer("Код: от 3 до 32 символов, только буквы, цифры, дефис или подчёркивание.")
        state["code"] = code
        state["step"] = "promo_type"
        return await message.answer("Какую скидку сделать?", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Процент, %", callback_data="adm:type_percent")],
            [InlineKeyboardButton(text="Фиксированная, ₽", callback_data="adm:type_amount")],
        ]))
    if step == "promo_discount":
        try:
            discount = int(value)
        except ValueError:
            return await message.answer("Введи целое число.")
        if discount < 1 or (state["discount_type"] == "percent" and discount > 100):
            return await message.answer("Скидка должна быть от 1 до 100% или положительной суммой в рублях.")
        state["discount_percent"] = discount if state["discount_type"] == "percent" else 0
        state["discount_amount"] = discount if state["discount_type"] == "amount" else 0
        state["step"] = "promo_min"
        return await message.answer("Минимальная сумма заказа в рублях? Введи 0, если ограничение не нужно.")
    if step == "promo_min":
        try:
            minimum = int(value)
            if minimum < 0: raise ValueError()
        except ValueError:
            return await message.answer("Введи сумму 0 или больше.")
        state["min_total"] = minimum
        state["step"] = "promo_max"
        return await message.answer("Максимум применений? Введи число или 0 без ограничения.")
    if step == "promo_max":
        try:
            maximum = int(value)
            if maximum < 0: raise ValueError()
        except ValueError:
            return await message.answer("Введи число 0 или больше.")
        async with _get_pool().acquire() as db:
            await db.execute("""
                INSERT INTO promo_codes(code,discount_percent,discount_amount,min_total,max_uses,active)
                VALUES($1,$2,$3,$4,$5,TRUE)
                ON CONFLICT(code) DO UPDATE SET discount_percent=EXCLUDED.discount_percent,
                discount_amount=EXCLUDED.discount_amount,min_total=EXCLUDED.min_total,
                max_uses=EXCLUDED.max_uses,active=TRUE
            """, state["code"], state["discount_percent"], state["discount_amount"],
                 state["min_total"], maximum or None)
        code = state["code"]
        admin_states.pop(user_id, None)
        return await message.answer(f"✅ Промокод {code} создан и активирован.")




@dp.message(CommandStart())
async def start(message: Message):
    await register_customer(
        message.from_user.id,
        message.from_user.username,
        message.from_user.first_name,
    )
    payload = (message.text or "").partition(" ")[2].strip()
    if payload.startswith("ref_"):
        await attach_referral(message.from_user.id, payload[4:])
    if payload == "support":
        support_waiting.add(message.from_user.id)
    text = (
        "🎁 CASE LAB GIFTS — ПОДАРКИ, КОТОРЫЕ ВЫЗЫВАЮТ ЭМОЦИИ!\n\n"
        "Не знаешь, что подарить близкому человеку? Мы уже всё придумали за тебя! ❤️\n\n"
        "✨ У нас ты найдёшь:\n"
        "🎁 Стильные и оригинальные подарочные наборы.\n"
        "🍫 Вкусные сладости и приятные сюрпризы.\n"
        "🎀 Эстетичное оформление, которое приятно дарить.\n"
        "💝 Индивидуальную комплектацию под твой вкус и бюджет.\n\n"
        "💰 Подарки от 1 000 до 2 000 ₽\n"
        "🚚 Доставка и самовывоз.\n\n"
        "Не трать время на поиски идеального подарка. Выбирай готовый набор или собери свой!\n\n"
        "🔥 Подари не просто коробку, а настоящие эмоции!\n\n"
        "👇 Нажми «Открыть магазин», выбирай свой идеальный подарок и оформляй заказ!\n\n"
        "CASE LAB GIFTS — маленькие детали, большие эмоции! ❤️"
    )
    await message.answer(text, reply_markup=main_menu(message.from_user.id))
    if payload == "support":
        await message.answer("Напишите одним сообщением, чем помочь. Я передам его продавцу.")
    await message.answer(
        "🛍 Нажми кнопку ниже, чтобы открыть магазин внутри Telegram:",
        reply_markup=store_inline_keyboard(),
    )


@dp.callback_query(F.data == "customer:orders")
async def customer_orders_callback(callback: CallbackQuery):
    orders = await get_customer_orders(callback.from_user.id, 10)
    await callback.answer()
    if not orders:
        return await callback.message.answer(
            "📦 Заказов пока нет.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🛍 Открыть магазин", web_app=WebAppInfo(url=STORE_URL))
            ]]),
        )
    lines = ["📦 ТВОИ ПОСЛЕДНИЕ ЗАКАЗЫ", ""]
    for order in orders:
        payment = "Оплачено" if order.get("payment_status") == "paid" else "Ожидает оплаты"
        lines.append(f"Заказ #{order['id']} · {order.get('status') or 'Статус уточняется'}\n{order.get('total', 0)} ₽ · {payment}")
        lines.append("")
    await callback.message.answer(
        "\n".join(lines).strip(),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📋 Подробная история", web_app=WebAppInfo(url=STORE_URL + "/account"))
        ]]),
    )


@dp.callback_query(F.data == "customer:support")
async def customer_support_callback(callback: CallbackQuery):
    support_waiting.add(callback.from_user.id)
    await callback.answer()
    await callback.message.answer("💬 Напиши одним сообщением, что случилось. Передам обращение продавцу.")


@dp.message(Command("subscribe"))
async def subscribe_cmd(message: Message):
    await set_customer_subscription(message.from_user.id, True)
    await register_customer(message.from_user.id, message.from_user.username, message.from_user.first_name)
    await message.answer("Вы подписаны на новости и акции CASE LAB GIFTS.")


@dp.message(Command("unsubscribe"))
async def unsubscribe_cmd(message: Message):
    await set_customer_subscription(message.from_user.id, False)
    await message.answer("Рассылка отключена. Вернуть её можно командой /subscribe.")


@dp.message(Command("support"))
@dp.message(F.text == "📩 Связаться с продавцом")
async def support_cmd(message: Message):
    support_waiting.add(message.from_user.id)
    await message.answer("Напишите одним сообщением, чем помочь. Я передам его продавцу.")


@dp.message(Command("help"))
@dp.message(F.text == "ℹ️ Помощь")
async def help_cmd(message: Message):
    await message.answer(
        "ℹ️ ЦЕНТР ПОМОЩИ CASE LAB GIFTS\n\n"
        "Здесь можно разобраться с заказом, оплатой и получением подарка. "
        "Открой справочник или напиши продавцу напрямую.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📖 Открыть центр помощи", web_app=WebAppInfo(url=STORE_URL + "/help"))],
            [InlineKeyboardButton(text="📦 Мои заказы", callback_data="customer:orders")],
            [InlineKeyboardButton(text="💬 Написать продавцу", callback_data="customer:support")],
            [InlineKeyboardButton(text="🛍 Открыть магазин", web_app=WebAppInfo(url=STORE_URL))],
        ]),
    )


@dp.message(Command("orders"))
@dp.message(Command("admin"))
@dp.message(F.text == "📦 Заказы")
async def admin(message: Message):
    user_id = message.from_user.id
    if user_id not in ADMIN_IDS:
        return await message.answer(
            "⛔ Доступ к заказам не открыт для этого аккаунта.\n"
            f"Ваш Telegram ID: {user_id}\n"
            "Передайте этот ID владельцу магазина для добавления в ADMIN_IDS.",
            reply_markup=main_menu(user_id),
        )

    orders = await get_orders(20)
    if not orders:
        return await message.answer(
            "📦 Пока заказов нет.",
            reply_markup=main_menu(user_id),
        )

    await message.answer(
        f"📦 Последние {len(orders)} заказ(ов). Кнопками под каждым заказом можно менять статус.",
        reply_markup=main_menu(user_id),
    )
    for order in orders:
        await message.answer(
            format_order(order),
            reply_markup=order_status_keyboard(order["id"]),
        )


@dp.callback_query(F.data.startswith("orddel:"))
async def confirm_order_delete(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("Нет доступа.", show_alert=True)
    try:
        order_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        return await callback.answer("Некорректный номер заказа.", show_alert=True)
    await callback.answer()
    if callback.message:
        await callback.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"orddel_yes:{order_id}"),
                    InlineKeyboardButton(text="↩ Не удалять", callback_data=f"orddel_no:{order_id}"),
                ]
            ])
        )


@dp.callback_query(F.data.startswith("orddel_yes:"))
async def delete_order_from_telegram(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("Нет доступа.", show_alert=True)
    try:
        order_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        return await callback.answer("Некорректный номер заказа.", show_alert=True)
    async with _get_pool().acquire() as db:
        deleted = await db.fetchrow("DELETE FROM orders WHERE id=$1 RETURNING id", order_id)
    if not deleted:
        return await callback.answer("Заказ уже удалён или не найден.", show_alert=True)
    await callback.answer("Заказ удалён.")
    if callback.message:
        await callback.message.edit_text(f"🗑 Заказ #{order_id} удалён администратором.")


@dp.callback_query(F.data.startswith("orddel_no:"))
async def cancel_order_delete(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("Нет доступа.", show_alert=True)
    try:
        order_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        return await callback.answer("Некорректный номер заказа.", show_alert=True)
    await callback.answer("Удаление отменено.")
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=order_status_keyboard(order_id))


@dp.callback_query(F.data.startswith("ost:"))
async def update_order_status(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id not in ADMIN_IDS:
        return await callback.answer("Нет доступа к управлению заказами.", show_alert=True)

    try:
        _, order_id_raw, status_key = callback.data.split(":", 2)
        order_id = int(order_id_raw)
        status = ORDER_STATUSES[status_key]
    except (ValueError, KeyError, AttributeError):
        return await callback.answer("Некорректная команда.", show_alert=True)

    try:
        updated_order = await set_status(order_id, status)
        if updated_order and status == "Передан клиенту":
            await award_order_rewards(order_id)
        if updated_order and updated_order.get("telegram_user_id") and bot:
            try:
                await bot.send_message(
                    updated_order["telegram_user_id"],
                    f"📦 Статус вашего заказа #{order_id} изменён: {status}.\n"
                    "Спасибо, что выбрали CASE LAB GIFTS!",
                )
            except Exception:
                logger.exception("Could not notify customer about order %s", order_id)
        if callback.message:
            current_text = callback.message.text or ""
            lines = current_text.splitlines()
            lines = [
                f"Статус: {status}" if line.startswith("Статус:") else line
                for line in lines
            ]
            if not any(line.startswith("Статус:") for line in lines):
                lines.append(f"Статус: {status}")
            updated_text = "\n".join(lines)
            # Telegram raises BadRequest when both text and markup are unchanged.
            # A repeated tap on the already-selected status is a valid no-op.
            if updated_text != current_text:
                await callback.message.edit_text(
                    updated_text,
                    reply_markup=order_status_keyboard(order_id),
                )
        await callback.answer(f"Статус заказа #{order_id}: {status}")
    except Exception:
        logger.exception("Could not update order %s status", order_id)
        await callback.answer("Не удалось изменить статус. Попробуйте ещё раз.", show_alert=True)


async def notify_admins(order: dict):
    if not bot:
        return
    for user_id in ADMIN_IDS:
        try:
            await bot.send_message(
                user_id,
                "🆕 Новый заказ!\n" + format_order(order),
                reply_markup=order_status_keyboard(order["id"]),
            )
        except Exception:
            logger.exception(
                "Could not notify admin %s about order %s",
                user_id,
                order.get("id"),
            )


@dp.message(F.text)
async def unknown_text(message: Message):
    if message.from_user.id in ADMIN_IDS and message.reply_to_message and message.text:
        import re
        match = re.search(r"CLIENT_ID:(\d+)", message.reply_to_message.text or "")
        if match and bot:
            try:
                await bot.send_message(int(match.group(1)), "Ответ продавца:\n" + message.text)
                await message.answer("Ответ отправлен клиенту.")
            except Exception:
                logger.exception("Could not send support reply")
                await message.answer("Не удалось отправить ответ клиенту.")
            return
    if message.from_user.id in support_waiting and message.text:
        support_waiting.discard(message.from_user.id)
        forwarded = 0
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(
                    admin_id,
                    "📩 Сообщение от клиента " + (message.from_user.full_name or "") + "\n"
                    + "CLIENT_ID:" + str(message.from_user.id) + "\n\n" + message.text[:3000],
                )
                forwarded += 1
            except Exception:
                logger.exception("Could not forward support message to admin %s", admin_id)
        await message.answer("Сообщение передано продавцу." if forwarded else "Продавец временно недоступен. Попробуйте позже.")
        return
    await message.answer(
        "Выбери действие с помощью кнопок ниже. Если меню пропало, отправь /start.",
        reply_markup=main_menu(message.from_user.id),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await init_commerce_db()
    await init_engagement_db()
    reminder_task = None
    if bot:
        try:
            await bot.set_my_short_description(BOT_SHORT_DESCRIPTION)
            await bot.set_my_description(BOT_DESCRIPTION)
            await bot.set_my_commands(
                [
                    BotCommand(command="start", description="Открыть главное меню"),
                    BotCommand(command="help", description="Центр помощи покупателю"),
                    BotCommand(command="myorders", description="Мои последние заказы"),
                    BotCommand(command="support", description="Связаться с продавцом"),
                    BotCommand(command="orders", description="Заказы администратора"),
                ]
            )
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Магазин",
                    web_app=WebAppInfo(url=STORE_URL),
                )
            )
            logger.info(
                "Telegram bot profile and commands configured; admin accounts: %s",
                len(ADMIN_IDS),
            )
        except Exception:
            logger.exception("Could not configure Telegram bot profile or commands.")

        try:
            webhook_url = f"{BOT_WEBHOOK_BASE_URL}/telegram/webhook"
            await bot.set_webhook(
                url=webhook_url,
                secret_token=BOT_WEBHOOK_SECRET,
                allowed_updates=dp.resolve_used_update_types(),
                drop_pending_updates=False,
            )
            logger.info("Telegram webhook configured: %s", webhook_url)
        except Exception:
            logger.exception("Could not configure Telegram webhook.")
    else:
        logger.error("BOT_TOKEN is missing; Telegram webhook is disabled.")

    async def abandoned_cart_worker():
        while True:
            try:
                await send_abandoned_cart_reminders(bot)
            except Exception:
                logger.exception("Abandoned-cart reminder worker failed")
            await asyncio.sleep(300)

    if bot:
        reminder_task = asyncio.create_task(abandoned_cart_worker())
    try:
        yield
    finally:
        if reminder_task:
            reminder_task.cancel()
            try:
                await reminder_task
            except asyncio.CancelledError:
                pass
        if bot:
            await bot.session.close()
        await close_db()


app = FastAPI(title="CASE LAB GIFTS", lifespan=lifespan)
app.include_router(commerce_router)
app.include_router(engagement_router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/")
async def home():
    return FileResponse("app/static/index.html")


@app.head("/")
async def home_head():
    return Response(status_code=200)


@app.get("/account")
async def account_page():
    return FileResponse("app/static/account.html")


@app.get("/admin")
async def admin_page():
    return FileResponse("app/static/admin.html")


@app.get("/help")
async def help_page():
    return FileResponse("app/static/help.html")


@app.get("/health")
async def health():
    try:
        async with _get_pool().acquire() as db:
            await db.fetchval("SELECT 1")
    except Exception:
        logger.exception("Health check failed: PostgreSQL is unavailable.")
        raise HTTPException(503, "Database unavailable")
    return {
        "status": "ok",
        "database": "ok",
        "bot_configured": bool(BOT_TOKEN),
        "bot_mode": "webhook",
        "webapp_configured": bool(STORE_URL),
        "admin_configured": bool(ADMIN_IDS),
    }


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    if not bot:
        raise HTTPException(503, "Telegram bot is not configured")
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != BOT_WEBHOOK_SECRET:
        raise HTTPException(403, "Invalid Telegram webhook secret")
    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
        return {"ok": True}
    except Exception:
        logger.exception("Failed to process Telegram webhook update.")
        raise HTTPException(500, "Could not process Telegram update")


@app.post("/api/orders")
async def order_api(request: Request):
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный JSON")
    if not isinstance(data, dict):
        raise HTTPException(400, "Некорректный запрос")
    if not BOT_TOKEN:
        raise HTTPException(503, "Telegram-бот временно не настроен")
    init_data = request.headers.get("x-telegram-init-data", "")
    if not init_data:
        logger.warning("Order rejected: Telegram initData is missing.")
        raise HTTPException(403, "Откройте магазин через кнопку в Telegram")
    auth = parse_and_validate_init_data(init_data, BOT_TOKEN)
    if not auth:
        logger.warning("Order rejected: Telegram initData signature or auth_date is invalid.")
        raise HTTPException(403, "Авторизация Telegram устарела или недействительна. Закройте магазин и откройте его заново через бота.")
    await register_customer(auth["user"]["id"], auth["user"].get("username"), auth["user"].get("first_name"))

    name = str(data.get("name", "")).strip()[:100]
    phone = str(data.get("phone", "")).strip()[:40]
    items = data.get("items", [])
    if not name or not phone or not isinstance(items, list) or not items:
        raise HTTPException(400, "Заполните имя, телефон и корзину")
    fulfillment = str(data.get("fulfillment", "Самовывоз")).strip()
    if fulfillment not in {"Самовывоз", "Доставка"}:
        raise HTTPException(400, "Выберите корректный способ получения")
    address = str(data.get("address", "")).strip()[:500]
    if fulfillment == "Доставка" and len(address) < 8:
        raise HTTPException(400, "Для доставки укажите полный адрес")
    request_id = str(data.get("request_id", "")).strip()
    if not request_id or len(request_id) > 80:
        raise HTTPException(400, "Обновите страницу магазина и повторите заказ")

    products = await get_active_products()
    by_id = {product["id"]: product for product in products}
    by_title = {product["title"]: product for product in products}
    clean = []
    stock_lines = []
    subtotal = 0
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(400, "Некорректный товар в корзине")
        product = by_id.get(str(item.get("id") or item.get("product_id") or ""))
        if product is None:
            product = by_title.get(str(item.get("title", "")))
        if not product:
            raise HTTPException(400, "Товар больше недоступен. Обновите каталог.")
        try:
            quantity = int(item.get("quantity", 1))
        except (ValueError, TypeError):
            raise HTTPException(400, "Некорректное количество")
        if quantity < 1 or quantity > 20:
            raise HTTPException(400, "Количество товара должно быть от 1 до 20")
        subtotal += int(product["price"]) * quantity
        clean.append(f'{product["title"]} × {quantity}')
        stock_lines.append((product["id"], quantity))

    config = await get_store_config()
    if fulfillment == "Доставка" and not config["delivery_enabled"]:
        raise HTTPException(400, "Доставка временно недоступна")
    delivery_fee = config["delivery_fee"] if fulfillment == "Доставка" else 0
    threshold = config["free_delivery_threshold"]
    if fulfillment == "Доставка" and threshold > 0 and subtotal >= threshold:
        delivery_fee = 0

    promo_code = str(data.get("promo_code", "")).strip().upper()[:32]
    promo = await get_promo_discount(promo_code, subtotal) if promo_code else None
    if promo_code and not promo:
        raise HTTPException(400, "Промокод недействителен или условия не выполнены")
    promo_discount = int(promo["discount"]) if promo else 0
    loyalty = await calculate_loyalty_discount(auth["user"]["id"], subtotal)
    loyalty_discount = int(loyalty["discount"])
    discount = min(subtotal, promo_discount + loyalty_discount)
    total = max(0, subtotal - discount) + delivery_fee

    payment_method = str(data.get("payment_method", "manual")).strip()
    if payment_method not in {"manual", "online"}:
        raise HTTPException(400, "Выберите корректный способ оплаты")
    if payment_method == "online" and not online_payment_is_configured():
        raise HTTPException(503, "Онлайн-оплата ещё не подключена. Выберите оплату по договорённости.")
    await reserve_product_stock(stock_lines)
    try:
        order = await create_order(
            name,
            phone,
            ", ".join(clean),
            total,
            fulfillment[:40],
            address,
            telegram_user_id=auth["user"]["id"],
            request_id=request_id,
            subtotal=subtotal,
            discount=discount,
            delivery_fee=delivery_fee,
            promo_code=promo_code or None,
            payment_method=payment_method,
        )
    except Exception:
        await release_product_stock(stock_lines)
        raise
    if order is None or not order.get("_created"):
        await release_product_stock(stock_lines)
    if order is None:
        raise HTTPException(500, "Не удалось сохранить заказ")
    if order.get("telegram_user_id") != auth["user"]["id"]:
        raise HTTPException(409, "Этот номер заказа уже использован. Обновите магазин.")
    if order.get("_created"):
        # The cart reminder is cleared only after a successfully persisted order.
        async with _get_pool().acquire() as db:
            await db.execute("DELETE FROM abandoned_carts WHERE telegram_user_id=$1", auth["user"]["id"])
        if promo_code:
            await consume_promo(promo_code)
        await notify_admins(order)
    payment_url = None
    if payment_method == "online":
        try:
            payment = await create_yookassa_payment(order["id"], order["total"])
            payment_url = payment["payment_url"]
        except Exception:
            logger.exception("Could not create online payment for order %s", order["id"])
    return {
        "ok": True,
        "order_id": order["id"],
        "total": order["total"],
        "subtotal": order.get("subtotal", subtotal),
        "discount": order.get("discount", discount),
        "loyalty_discount": loyalty_discount,
        "delivery_fee": order.get("delivery_fee", delivery_fee),
        "payment_url": payment_url,
        "payment_details": {
            "phone": config.get("payment_phone", ""),
            "bank": config.get("payment_bank", ""),
            "card": config.get("payment_card", ""),
        } if payment_method == "manual" else None,
        "message": "Заказ принят. Переведите оплату по реквизитам ниже. После перевода нажмите «Я оплатил»." if not payment_url else "Перенаправляем на безопасную страницу оплаты.",
    }


@app.post("/api/orders/{order_id}/payment-notice")
async def customer_payment_notice(order_id: int, request: Request):
    init_data = request.headers.get("x-telegram-init-data", "")
    auth = parse_and_validate_init_data(init_data, BOT_TOKEN)
    if not auth:
        raise HTTPException(403, "Откройте магазин через Telegram")
    async with _get_pool().acquire() as db:
        order = await db.fetchrow(
            """UPDATE orders SET payment_status='awaiting_confirmation'
               WHERE id=$1 AND telegram_user_id=$2 AND payment_method='manual'
                 AND payment_status <> 'paid'
               RETURNING id,total,telegram_user_id""",
            order_id, auth["user"]["id"],
        )
    if not order:
        raise HTTPException(404, "Заказ не найден или уже оплачен")
    if bot:
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(
                    admin_id,
                    f"💸 Клиент сообщил об оплате заказа #{order_id} на сумму {order['total']} ₽. Проверь поступление и подтверди оплату в админ-панели.",
                )
            except Exception:
                logger.exception("Could not notify admin %s about payment notice for order %s", admin_id, order_id)
    return {"ok": True, "payment_status": "awaiting_confirmation"}


@app.get("/api/profile")
async def customer_profile(request: Request):
    init_data = request.headers.get("x-telegram-init-data", "")
    auth = parse_and_validate_init_data(init_data, BOT_TOKEN)
    if not auth:
        raise HTTPException(403, "Откройте магазин через Telegram")
    user = auth["user"]
    stored = await get_customer_profile(user["id"])
    return {
        "telegram_id": user["id"],
        "username": user.get("username"),
        "first_name": user.get("first_name"),
        "customer_name": stored.get("customer_name") or user.get("first_name"),
        "phone": stored.get("phone") or "",
    }


@app.get("/api/orders/mine")
async def customer_orders(request: Request):
    init_data = request.headers.get("x-telegram-init-data", "")
    auth = parse_and_validate_init_data(init_data, BOT_TOKEN)
    if not auth:
        raise HTTPException(403, "Откройте магазин через Telegram")
    orders = await get_customer_orders(auth["user"]["id"])
    return {"orders": orders}


def require_admin(request: Request):
    # Telegram Mini App sends signed initData; verify it server-side and
    # authorize only IDs explicitly listed in ADMIN_IDS.
    init_data = request.headers.get("x-telegram-init-data", "")
    auth = parse_and_validate_init_data(init_data, BOT_TOKEN)
    if auth and int(auth.get("user", {}).get("id", 0)) in ADMIN_IDS:
        return
    # Preserve the existing password route for trusted non-Telegram access.
    admin_key = os.getenv("ADMIN_KEY", "")
    if admin_key and hmac.compare_digest(request.headers.get("x-admin-key", ""), admin_key):
        return
    raise HTTPException(401, "Нет доступа")


@app.get("/api/admin/orders")
async def admin_orders(request: Request):
    require_admin(request)
    query = str(request.query_params.get("q", "")).strip()[:100]
    status = str(request.query_params.get("status", "")).strip() or None
    if status and status not in {"Активные", "Новый", "Подтверждён", "Готовится", "Готов к выдаче", "Передан клиенту", "Отменён"}:
        raise HTTPException(400, "Некорректный фильтр статуса")
    return {"orders": await search_orders(query, status, 100)}


@app.get("/api/admin/stats")
async def admin_stats(request: Request):
    require_admin(request)
    return await get_order_stats()


@app.post("/api/admin/broadcast")
async def admin_broadcast(request: Request):
    require_admin(request)
    if not bot:
        raise HTTPException(503, "Telegram-бот не настроен")
    payload = await request.json()
    message_text = str(payload.get("message", "")).strip()
    if not message_text or len(message_text) > 3500:
        raise HTTPException(400, "Введите сообщение до 3500 символов")
    sent = 0
    failed = 0
    for user_id in await get_subscriber_ids():
        try:
            await bot.send_message(user_id, message_text)
            sent += 1
        except Exception:
            failed += 1
            logger.exception("Broadcast failed for customer %s", user_id)
    return {"ok": True, "sent": sent, "failed": failed}


@app.patch("/api/admin/orders/{order_id}/payment")
async def admin_update_payment(order_id: int, request: Request):
    require_admin(request)
    payload = await request.json()
    paid = payload.get("paid") is True
    new_status = "paid" if paid else "pending"
    async with _get_pool().acquire() as db:
        order = await db.fetchrow(
            """UPDATE orders SET payment_status=$1
               WHERE id=$2 AND payment_method='manual'
               RETURNING id,total,telegram_user_id""",
            new_status, order_id,
        )
    if not order:
        raise HTTPException(404, "Заказ не найден или не использует ручную оплату")
    if order["telegram_user_id"] and bot:
        try:
            await bot.send_message(
                order["telegram_user_id"],
                (f"✅ Оплата заказа #{order_id} на сумму {order['total']} ₽ подтверждена. Спасибо!" if paid
                 else f"⚠️ Оплата заказа #{order_id} пока не подтверждена. Проверьте перевод и свяжитесь с продавцом."),
            )
        except Exception:
            logger.exception("Could not notify customer about payment status for order %s", order_id)
    return {"ok": True, "payment_status": new_status}


@app.patch("/api/admin/orders/{order_id}")
async def admin_update(order_id: int, request: Request):
    require_admin(request)
    payload = await request.json()
    status = str(payload.get("status", ""))
    if status not in {"Новый", "Подтверждён", "Готовится", "Готов к выдаче", "Передан клиенту", "Отменён"}:
        raise HTTPException(400, "Некорректный статус")
    updated = await set_status(order_id, status)
    if not updated:
        raise HTTPException(404, "Заказ не найден")
    if status == "Передан клиенту":
        await award_order_rewards(order_id)
    if updated.get("telegram_user_id") and bot:
        try:
            await bot.send_message(
                updated["telegram_user_id"],
                f"📦 Статус вашего заказа #{order_id} изменён: {status}.\nСпасибо, что выбрали CASE LAB GIFTS!",
            )
        except Exception:
            logger.exception("Could not notify customer about order %s", order_id)
    return {"ok": True}
