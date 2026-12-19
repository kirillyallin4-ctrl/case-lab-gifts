import os, asyncio, logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, WebAppInfo, ReplyKeyboardMarkup, KeyboardButton
from app.database import init_db, close_db, create_order, get_orders, set_status, acquire_bot_polling_lock, release_bot_polling_lock
from app.security import validate_init_data

BOT_TOKEN=os.getenv("BOT_TOKEN","").strip()
ADMIN_IDS={int(x) for x in os.getenv("ADMIN_IDS","").replace(" ","").split(",") if x.isdigit()}
WEBAPP_URL=os.getenv("WEBAPP_URL","").rstrip("/")
bot=Bot(BOT_TOKEN) if BOT_TOKEN else None
dp=Dispatcher()
logger=logging.getLogger(__name__)
BOT_POLLING_ACTIVE=False

BOT_SHORT_DESCRIPTION="Подарочные наборы, сладости и стильное оформление. Собери подарок под свой вкус и бюджет!"
BOT_DESCRIPTION="🎁 CASE LAB GIFTS — подарки, которые вызывают эмоции!\n\nСтильные подарочные наборы, сладости и приятные сюрпризы, красивое оформление и индивидуальная комплектация под твой вкус и бюджет.\n\n💰 Подарки от 1 000 до 2 000 ₽\n🚚 Доставка и самовывоз.\n\nВыбирай готовый набор или собери свой и радуй близких!"

async def bot_polling_loop(stop_event:asyncio.Event):
    global BOT_POLLING_ACTIVE
    while not stop_event.is_set():
        lock_connection=None
        try:
            lock_connection=await acquire_bot_polling_lock()
            if lock_connection is None:
                logger.info("Another instance owns Telegram polling; waiting for its lock.")
            else:
                BOT_POLLING_ACTIVE=True
                logger.info("Telegram polling started; this instance owns the polling lock.")
                await dp.start_polling(bot,handle_signals=False,close_bot_session=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Telegram polling stopped unexpectedly; it will retry.")
        finally:
            BOT_POLLING_ACTIVE=False
            if lock_connection is not None:
                try:
                    await release_bot_polling_lock(lock_connection)
                except Exception:
                    logger.exception("Could not release Telegram polling lock cleanly.")
        if not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(),timeout=5)
            except asyncio.TimeoutError:
                pass

def main_menu(user_id:int):
    rows=[]
    if WEBAPP_URL.startswith("https://"):
        rows.append([KeyboardButton(text="🛍 Открыть магазин",web_app=WebAppInfo(url=WEBAPP_URL))])
    else:
        rows.append([KeyboardButton(text="🛍 Магазин скоро откроется")])
    rows.append([KeyboardButton(text="ℹ️ Помощь")])
    if user_id in ADMIN_IDS:
        rows.append([KeyboardButton(text="📦 Заказы")])
    return ReplyKeyboardMarkup(keyboard=rows,resize_keyboard=True,persistent=True)

@dp.message(CommandStart())
async def start(message:Message):
    text="🎁 CASE LAB GIFTS — ПОДАРКИ, КОТОРЫЕ ВЫЗЫВАЮТ ЭМОЦИИ!\n\nНе знаешь, что подарить близкому человеку? Мы уже всё придумали за тебя! ❤️\n\n✨ У нас ты найдёшь:\n🎁 Стильные и оригинальные подарочные наборы.\n🍫 Вкусные сладости и приятные сюрпризы.\n🎀 Эстетичное оформление, которое приятно дарить.\n💝 Индивидуальную комплектацию под твой вкус и бюджет.\n\n💰 Подарки от 1 000 до 2 000 ₽\n🚚 Доставка и самовывоз.\n\nНе трать время на поиски идеального подарка. Выбирай готовый набор или собери свой!\n\n🔥 Подари не просто коробку, а настоящие эмоции!\n\n👇 Нажми «Открыть магазин», выбирай свой идеальный подарок и оформляй заказ!\n\nCASE LAB GIFTS — маленькие детали, большие эмоции! ❤️"
    if not WEBAPP_URL.startswith("https://"):
        text += "\n\nМагазин ещё настраивается."
    await message.answer(text,reply_markup=main_menu(message.from_user.id))

@dp.message(Command("help"))
@dp.message(F.text == "ℹ️ Помощь")
async def help_cmd(message:Message):
    await message.answer("🛍 Чтобы оформить заказ, нажми «Открыть магазин», выбери товары и заполни данные для доставки или самовывоза. Если нужна помощь с заказом, дождись связи администратора.")

@dp.message(Command("admin"))
@dp.message(F.text == "📦 Заказы")
async def admin(message:Message):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("Доступ запрещён.")
    orders=await get_orders(20)
    if not orders:
        return await message.answer("Пока заказов нет.",reply_markup=main_menu(message.from_user.id))
    for o in orders:
        await message.answer(f"🛍 Заказ #{o['id']}\nИмя: {o['customer_name']}\nТелефон: {o['phone']}\nТовары: {o['items']}\nСумма: {o['total']} ₽\nПолучение: {o['fulfillment']}\nАдрес: {o['address'] or '—'}\nСтатус: {o['status']}",reply_markup=main_menu(message.from_user.id))

async def notify_admins(o):
    if not bot: return
    msg=f"🛍 Новый заказ #{o['id']}\nИмя: {o['customer_name']}\nТелефон: {o['phone']}\nТовары: {o['items']}\nСумма: {o['total']} ₽\nПолучение: {o['fulfillment']}\nАдрес: {o['address'] or '—'}"
    for uid in ADMIN_IDS:
        try:
            await bot.send_message(uid,msg)
        except Exception:
            logger.exception("Could not notify admin %s about order %s",uid,o.get('id'))

@asynccontextmanager
async def lifespan(app:FastAPI):
    await init_db()
    if bot:
        try:
            await bot.set_my_short_description(BOT_SHORT_DESCRIPTION)
            await bot.set_my_description(BOT_DESCRIPTION)
            logger.info("Telegram profile descriptions updated.")
        except Exception:
            logger.exception("Could not update Telegram profile descriptions.")
    stop_event=asyncio.Event()
    task=asyncio.create_task(bot_polling_loop(stop_event)) if bot else None
    if not bot:
        logger.error("BOT_TOKEN is missing; Telegram bot polling is disabled.")
    try:
        yield
    finally:
        stop_event.set()
        if task:
            try:
                await dp.stop_polling()
            except RuntimeError:
                pass
            try:
                await asyncio.wait_for(task,timeout=20)
            except asyncio.TimeoutError:
                task.cancel()
                try: await task
                except asyncio.CancelledError: pass
        if bot:
            await bot.session.close()
        await close_db()

app=FastAPI(title="CASE LAB GIFTS",lifespan=lifespan)
app.mount("/static",StaticFiles(directory="app/static"),name="static")

@app.get("/")
async def home(): return FileResponse("app/static/index.html")
@app.get("/admin")
async def admin_page(): return FileResponse("app/static/admin.html")
@app.get("/health")
async def health(): return {"status":"ok","bot_configured":bool(BOT_TOKEN),"bot_polling":BOT_POLLING_ACTIVE,"webapp_configured":bool(WEBAPP_URL)}

@app.post("/api/orders")
async def order_api(request:Request):
    try:
        data=await request.json()
    except Exception:
        raise HTTPException(400,"Некорректный JSON")
    if not isinstance(data,dict): raise HTTPException(400,"Некорректный запрос")
    if not BOT_TOKEN:
        raise HTTPException(503,"Telegram-бот временно не настроен")
    if not validate_init_data(request.headers.get("x-telegram-init-data",""),BOT_TOKEN):
        raise HTTPException(403,"Откройте магазин через Telegram")
    name=str(data.get("name","")).strip()[:100]
    phone=str(data.get("phone","")).strip()[:40]
    items=data.get("items",[])
    if not name or not phone or not isinstance(items,list) or not items: raise HTTPException(400,"Заполните имя, телефон и корзину")
    allowed={"Подарочный набор (чехол + брелок)":1500,"Чехол для AirPods":1200,"Чехол на iPhone":1000,"Набор наклеек":1000}
    clean=[]; total=0
    for item in items:
        if not isinstance(item,dict): raise HTTPException(400,"Некорректный товар в корзине")
        title=str(item.get("title",""))
        try: qty=max(1,min(20,int(item.get("quantity",1))))
        except (ValueError,TypeError): raise HTTPException(400,"Некорректное количество")
        if title not in allowed: raise HTTPException(400,"Неизвестный товар")
        total+=allowed[title]*qty; clean.append(f"{title} × {qty}")
    order=await create_order(name,phone,", ".join(clean),total,str(data.get("fulfillment","Самовывоз"))[:40],str(data.get("address","")).strip()[:500])
    await notify_admins(order)
    return {"ok":True,"order_id":order["id"],"total":total,"message":"Заказ принят. Администратор свяжется с вами для подтверждения и оплаты."}

@app.get("/api/admin/orders")
async def admin_orders(request:Request):
    if not os.getenv("ADMIN_KEY") or request.headers.get("x-admin-key","")!=os.getenv("ADMIN_KEY"): raise HTTPException(401,"Нет доступа")
    return {"orders":await get_orders(100)}

@app.patch("/api/admin/orders/{order_id}")
async def admin_update(order_id:int,request:Request):
    if not os.getenv("ADMIN_KEY") or request.headers.get("x-admin-key","")!=os.getenv("ADMIN_KEY"): raise HTTPException(401,"Нет доступа")
    status=str((await request.json()).get("status",""))
    if status not in {"Новый","Подтверждён","Выполняется","Готов","Отменён"}: raise HTTPException(400,"Некорректный статус")
    await set_status(order_id,status)
    return {"ok":True}
