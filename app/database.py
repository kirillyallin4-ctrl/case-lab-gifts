import os
import aiosqlite
DB_PATH=os.getenv('DB_PATH','/data/case_lab_gifts.db')
async def init_db():
 os.makedirs(os.path.dirname(DB_PATH) or '.',exist_ok=True)
 async with aiosqlite.connect(DB_PATH) as db:
  await db.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY AUTOINCREMENT, customer_name TEXT NOT NULL, phone TEXT NOT NULL, items TEXT NOT NULL, total INTEGER NOT NULL, fulfillment TEXT NOT NULL, address TEXT, status TEXT NOT NULL DEFAULT 'Новый', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
  await db.commit()
async def create_order(name,phone,items,total,fulfillment,address):
 async with aiosqlite.connect(DB_PATH) as db:
  cur=await db.execute('INSERT INTO orders(customer_name,phone,items,total,fulfillment,address) VALUES(?,?,?,?,?,?)',(name,phone,items,total,fulfillment,address)); await db.commit(); oid=cur.lastrowid
 return {'id':oid,'customer_name':name,'phone':phone,'items':items,'total':total,'fulfillment':fulfillment,'address':address,'status':'Новый'}
async def get_orders(limit=100):
 async with aiosqlite.connect(DB_PATH) as db:
  db.row_factory=aiosqlite.Row; cur=await db.execute('SELECT * FROM orders ORDER BY id DESC LIMIT ?', (limit,)); return [dict(x) for x in await cur.fetchall()]
async def set_status(order_id,status):
 async with aiosqlite.connect(DB_PATH) as db:
  await db.execute('UPDATE orders SET status=? WHERE id=?',(status,order_id)); await db.commit()
