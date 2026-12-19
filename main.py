import os
import asyncio
import logging
import hashlib
import hmac
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse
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

from app.database import init_db, close_db, create_order, get_orders, set_status, get_customer_orders, get_order_stats, search_orders, get_customer_ids
from app.security import parse_and_validate_init_data


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {
    int(value)
    for value in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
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
    "working": "Выполняется",
    "ready": "Готов",
    "cancel": "Отменён",
}


def main_menu(user_id: int) -> ReplyKeyboardMarkup:
    rows = [
        [
            KeyboardButton(
                text="🛍 Открыть магазин",
                web_app=WebAppInfo(url=STORE_URL),
            )
        ],
        [KeyboardButton(text="ℹ️ Помощь")],
    ]
    if user_id in ADMIN_IDS:
        rows.append([KeyboardButton(text="📦 Заказы")])

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выберите действие",
    )


def store_inline_keyboard() -> InlineKeyboardMarkup:
    """A second, explicit Mini App launch button for Telegram private chats."""
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(
                text="🛍 Открыть магазин",
                web_app=WebAppInfo(url=STORE_URL),
            )
        ]]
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
                    text="🔧 В работе",
                    callback_data=f"ost:{order_id}:working",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎁 Готов",
                    callback_data=f"ost:{order_id}:ready",
                ),
                InlineKeyboardButton(
                    text="❌ Отменить",
                    callback_data=f"ost:{order_id}:cancel",
                ),
            ],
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


@dp.message(CommandStart())
async def start(message: Message):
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
    await message.answer(
        "🛍 Нажми кнопку ниже, чтобы открыть магазин внутри Telegram:",
        reply_markup=store_inline_keyboard(),
    )


@dp.message(Command("help"))
@dp.message(F.text == "ℹ️ Помощь")
async def help_cmd(message: Message):
    await message.answer(
        "🛍 Нажми «Открыть магазин», выбери товары и добавь их в корзину. "
        "Затем заполни имя, телефон и способ получения. После отправки заказа "
        "администратор свяжется с тобой для подтверждения.\n\n"
        "Если кнопка магазина не открывается, обнови Telegram и снова нажми /start.",
        reply_markup=main_menu(message.from_user.id),
    )
    await message.answer(
        "Открыть магазин внутри Telegram:",
        reply_markup=store_inline_keyboard(),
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
            await callback.message.edit_text(
                "\n".join(lines),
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
    await message.answer(
        "Выбери действие с помощью кнопок ниже. Если меню пропало, отправь /start.",
        reply_markup=main_menu(message.from_user.id),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    if bot:
        try:
            await bot.set_my_short_description(BOT_SHORT_DESCRIPTION)
            await bot.set_my_description(BOT_DESCRIPTION)
            await bot.set_my_commands(
                [
                    BotCommand(command="start", description="Открыть главное меню"),
                    BotCommand(command="help", description="Помощь покупателю"),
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

    try:
        yield
    finally:
        if bot:
            await bot.session.close()
        await close_db()


app = FastAPI(title="CASE LAB GIFTS", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/")
async def home():
    return FileResponse("app/static/index.html")


@app.get("/admin")
async def admin_page():
    return FileResponse("app/static/admin.html")


@app.get("/health")
async def health():
    return {
        "status": "ok",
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

    allowed = {
        "Подарочный набор (чехол + брелок)": 1500,
        "Чехол для AirPods": 1200,
        "Чехол на iPhone": 1000,
        "Набор наклеек": 1000,
    }
    clean = []
    total = 0
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(400, "Некорректный товар в корзине")
        title = str(item.get("title", ""))
        try:
            quantity = max(1, min(20, int(item.get("quantity", 1))))
        except (ValueError, TypeError):
            raise HTTPException(400, "Некорректное количество")
        if title not in allowed:
            raise HTTPException(400, "Неизвестный товар")
        total += allowed[title] * quantity
        clean.append(f"{title} × {quantity}")

    order = await create_order(
        name,
        phone,
        ", ".join(clean),
        total,
        fulfillment[:40],
        address,
        telegram_user_id=auth["user"]["id"],
        request_id=request_id,
    )
    if order is None:
        raise HTTPException(500, "Не удалось сохранить заказ")
    if order.get("telegram_user_id") != auth["user"]["id"]:
        raise HTTPException(409, "Этот номер заказа уже использован. Обновите магазин.")
    if order.get("created_at") and order.get("id"):
        await notify_admins(order)
    return {
        "ok": True,
        "order_id": order["id"],
        "total": total,
        "message": "Заказ принят. Администратор свяжется с вами для подтверждения и оплаты.",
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
    admin_key = os.getenv("ADMIN_KEY", "")
    if not admin_key or not hmac.compare_digest(request.headers.get("x-admin-key", ""), admin_key):
        raise HTTPException(401, "Нет доступа")


@app.get("/api/admin/orders")
async def admin_orders(request: Request):
    require_admin(request)
    query = str(request.query_params.get("q", "")).strip()[:100]
    status = str(request.query_params.get("status", "")).strip() or None
    if status and status not in {"Новый", "Подтверждён", "Выполняется", "Готов", "Отменён"}:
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
    for user_id in await get_customer_ids():
        try:
            await bot.send_message(user_id, message_text)
            sent += 1
        except Exception:
            failed += 1
            logger.exception("Broadcast failed for customer %s", user_id)
    return {"ok": True, "sent": sent, "failed": failed}


@app.patch("/api/admin/orders/{order_id}")
async def admin_update(order_id: int, request: Request):
    admin_key = os.getenv("ADMIN_KEY", "")
    if not admin_key or request.headers.get("x-admin-key", "") != admin_key:
        raise HTTPException(401, "Нет доступа")
    payload = await request.json()
    status = str(payload.get("status", ""))
    if status not in {"Новый", "Подтверждён", "Выполняется", "Готов", "Отменён"}:
        raise HTTPException(400, "Некорректный статус")
    updated = await set_status(order_id, status)
    if updated and updated.get("telegram_user_id") and bot:
        try:
            await bot.send_message(
                updated["telegram_user_id"],
                f"📦 Статус вашего заказа #{order_id} изменён: {status}.\nСпасибо, что выбрали CASE LAB GIFTS!",
            )
        except Exception:
            logger.exception("Could not notify customer about order %s", order_id)
    return {"ok": True}
