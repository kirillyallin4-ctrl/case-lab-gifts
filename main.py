import asyncio
import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.api import router
from app.database import init_db

load_dotenv()
logging.basicConfig(level=logging.INFO)

TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
SHOP_NAME = os.getenv("SHOP_NAME", "CASE LAB GIFTS")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}

bot = Bot(TOKEN) if TOKEN else None
dp = Dispatcher()

@dp.message(CommandStart())
async def start(message: Message):
    if WEBAPP_URL and WEBAPP_URL.startswith("https://"):
        kb = InlineKeyboardBuilder()
        kb.button(text="Открыть магазин", web_app=WebAppInfo(url=WEBAPP_URL))
        await message.answer(f"Добро пожаловать в {SHOP_NAME}!\nВыбирайте аксессуары, добавляйте их в корзину и оформляйте заказ.", reply_markup=kb.as_markup())
    else:
        await message.answer(f"Добро пожаловать в {SHOP_NAME}!\n\nМагазин ещё настраивается. Администратор должен указать публичный HTTPS-адрес Mini App в WEBAPP_URL.")

@dp.message(Command("orders"))
async def orders_command(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    from app.database import get_recent_orders
    orders = get_recent_orders(15)
    if not orders:
        await message.answer("Заказов пока нет.")
        return
    chunks = [f'№{o["id"]} · {o["status"]}\n{o["customer_name"]} · {o["phone"]}\n{o["total"]} ₽ · {o["created_at"]}' for o in orders]
    await message.answer("\n\n".join(chunks))

@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer("Команды:\n/start — открыть магазин\n/help — помощь\n/orders — последние заказы (только администратор)")

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(dp.start_polling(bot)) if bot else None
    if not bot:
        logging.warning("BOT_TOKEN не задан: веб-магазин запустится, но Telegram-бот работать не будет.")
    yield
    if task:
        await dp.stop_polling()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    if bot:
        await bot.session.close()

app = FastAPI(title=SHOP_NAME, lifespan=lifespan)
app.include_router(router, prefix="/api")
app.mount("/", StaticFiles(directory="app/static", html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
