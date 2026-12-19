'use strict';
const ADMIN_STATUSES = ['Новый', 'Подтверждён', 'Выполняется', 'Готов', 'Отменён'];
const byId = id => document.getElementById(id);
const headers = () => ({'X-Admin-Key': byId('key').value.trim()});

async function api(path, options={}) {
  const response = await fetch(path, {cache:'no-store', ...options, headers:{...headers(), ...(options.headers||{})}});
  const data = await response.json().catch(()=>({}));
  if (!response.ok) throw new Error(data.detail || 'Ошибка запроса: ' + response.status);
  return data;
}
async function loadStats() {
  const data = await api('/api/admin/stats');
  byId('stats').textContent = 'Заказов: ' + data.orders_count + ' · Выручка без отменённых: ' + Number(data.revenue).toLocaleString('ru-RU') + ' ₽ · Новых: ' + data.new_orders + ' · Клиентов: ' + data.customers;
}
async function loadOrders() {
  const root=byId('orders'); root.textContent='Загрузка…';
  try {
    const params=new URLSearchParams();
    if(byId('search').value.trim()) params.set('q',byId('search').value.trim());
    if(byId('status').value) params.set('status',byId('status').value);
    const data=await api('/api/admin/orders?'+params.toString());
    root.replaceChildren();
    if(!data.orders.length){root.textContent='Заказов не найдено';return;}
    data.orders.forEach(order=>root.append(createOrderCard(order)));
  } catch(e){root.textContent=e.message;}
}
function createOrderCard(order) {
  const card=document.createElement('article'); card.className='product'; card.style.marginTop='12px';
  const title=document.createElement('b'); title.textContent='Заказ #'+order.id+' · '+order.status;
  const details=document.createElement('p'); details.textContent=[order.customer_name+' · '+order.phone,order.items,order.total+' ₽ · '+order.fulfillment,order.address||''].join('\n');
  const select=document.createElement('select');
  ADMIN_STATUSES.forEach(status=>{const option=document.createElement('option');option.value=status;option.textContent=status;option.selected=order.status===status;select.append(option);});
  select.addEventListener('change',async()=>{select.disabled=true;try{await api('/api/admin/orders/'+encodeURIComponent(order.id),{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:select.value})});title.textContent='Заказ #'+order.id+' · '+select.value;await loadStats();}catch(e){window.alert(e.message);select.value=order.status;}finally{select.disabled=false;}});
  card.append(title,details,select);return card;
}
async function loadDashboard() {
  byId('error').textContent='';
  try { await loadStats(); await loadOrders(); }
  catch(e) { byId('error').textContent=e.message; }
}
byId('load').addEventListener('click',loadDashboard);
byId('refresh').addEventListener('click',loadOrders);
byId('search').addEventListener('keydown',e=>{if(e.key==='Enter')loadOrders();});
byId('status').addEventListener('change',loadOrders);
byId('broadcast').addEventListener('click',async()=>{
  const message=byId('broadcast-message').value.trim();
  if(!message){byId('broadcast-result').textContent='Введите текст рассылки';return;}
  if(!window.confirm('Отправить это сообщение всем клиентам, оформившим заказ?'))return;
  const button=byId('broadcast');button.disabled=true;byId('broadcast-result').textContent='Отправка…';
  try{const data=await api('/api/admin/broadcast',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message})});byId('broadcast-result').textContent='Отправлено: '+data.sent+' · Ошибок: '+data.failed;}
  catch(e){byId('broadcast-result').textContent=e.message;}
  finally{button.disabled=false;}
});
