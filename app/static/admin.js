'use strict';
const ADMIN_STATUSES=['Новый','Подтверждён','Готовится','Готов к выдаче','Передан клиенту','Отменён'];
const byId=id=>document.getElementById(id);
const headers=()=>{
  const telegram=window.Telegram&&window.Telegram.WebApp;
  if(telegram&&telegram.initData)return {'X-Telegram-Init-Data':telegram.initData};
  const key=byId('key');
  return {'X-Admin-Key':key?key.value.trim():''};
};
let editingImages=[];
let productsCache=[];
async function api(path,options={}) {
  const response=await fetch(path,{cache:'no-store',...options,headers:{...headers(),...(options.headers||{})}});
  const data=await response.json().catch(()=>({}));
  if(!response.ok)throw new Error(data.detail||'Ошибка запроса: '+response.status);
  return data;
}
function message(id,text,error=false){byId(id).textContent=text;byId(id).classList.toggle('error',Boolean(error));}
async function loadStats(){
  const data=await api('/api/admin/stats');
  const root=byId('stats');root.replaceChildren();root.classList.add('stats-grid');
  const metrics=[
    ['Выручка за 7 дней',Number(data.revenue_7d||0).toLocaleString('ru-RU')+' ₽'],
    ['Заказы за 7 дней',String(data.orders_7d||0)],
    ['Выручка за 30 дней',Number(data.revenue_30d||0).toLocaleString('ru-RU')+' ₽'],
    ['Заказы за 30 дней',String(data.orders_30d||0)],
    ['Всего заказов',String(data.orders_count||0)],
    ['Новые заказы',String(data.new_orders||0)],
    ['Клиенты',String(data.customers||0)],
    ['Общая выручка',Number(data.revenue||0).toLocaleString('ru-RU')+' ₽']
  ];
  metrics.forEach(([label,value])=>{
    const card=document.createElement('article');card.className='stats-card';
    const name=document.createElement('small');name.textContent=label;
    const amount=document.createElement('b');amount.textContent=value;
    card.append(name,amount);root.append(card);
  });
}
function field(label,value,type='text'){
  const wrap=document.createElement('label');wrap.className='admin-field';wrap.textContent=label;
  const input=document.createElement(type==='textarea'?'textarea':'input');
  if(type!=='textarea')input.type=type;
  input.value=value==null?'':String(value);input.dataset.field=label;wrap.append(input);return input;
}
function createOrderCard(order){
  const card=document.createElement('article');card.className='product admin-order';
  const heading=document.createElement('h3');heading.textContent='Заказ #'+order.id+' · '+order.status;
  const details=document.createElement('p');details.textContent=order.items;
  const name=field('Имя',order.customer_name);
  const phone=field('Телефон',order.phone);
  const fulfillment=document.createElement('select');['Самовывоз','Доставка'].forEach(v=>{const o=document.createElement('option');o.value=v;o.textContent=v;o.selected=v===order.fulfillment;fulfillment.append(o);});
  const address=field('Адрес',order.address||'','textarea');
  const total=field('Сумма, ₽',order.total,'number');total.min='0';
  const status=document.createElement('select');ADMIN_STATUSES.forEach(v=>{const o=document.createElement('option');o.value=v;o.textContent=v;o.selected=v===order.status;status.append(o);});
  const payment=document.createElement('p');payment.textContent='Оплата: '+(order.payment_status==='paid'?'получена':(order.payment_status==='awaiting_confirmation'?'клиент сообщил об оплате':'ожидается'));
  const actions=document.createElement('div');actions.className='admin-actions';
  if(order.payment_method==='manual' && order.payment_status!=='paid'){
    const confirmPayment=document.createElement('button');confirmPayment.className='primary';confirmPayment.textContent='Подтвердить оплату';
    confirmPayment.addEventListener('click',async()=>{
      confirmPayment.disabled=true;
      try{await api('/api/admin/orders/'+order.id+'/payment',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({paid:true})});await loadDashboard();}
      catch(e){window.alert(e.message);confirmPayment.disabled=false;}
    });
    const rejectPayment=document.createElement('button');rejectPayment.className='add';rejectPayment.textContent='Не поступила';
    rejectPayment.addEventListener('click',async()=>{
      rejectPayment.disabled=true;
      try{await api('/api/admin/orders/'+order.id+'/payment',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({paid:false})});await loadDashboard();}
      catch(e){window.alert(e.message);rejectPayment.disabled=false;}
    });
    actions.append(confirmPayment,rejectPayment);
  }
  const save=document.createElement('button');save.className='primary';save.textContent='Сохранить изменения';
  save.addEventListener('click',async()=>{
    save.disabled=true;
    try{
      await api('/api/admin/orders/'+order.id+'/details',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({customer_name:name.value,phone:phone.value,fulfillment:fulfillment.value,address:address.value,total:Number(total.value)})});
      await api('/api/admin/orders/'+order.id,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:status.value})});
      message('error','Заказ #'+order.id+' сохранён.');await loadDashboard();
    }catch(e){window.alert(e.message);}
    finally{save.disabled=false;}
  });
  const remove=document.createElement('button');remove.className='danger';remove.textContent='Удалить заказ';
  remove.addEventListener('click',async()=>{
    if(!window.confirm('Удалить заказ #'+order.id+'? Это действие нельзя отменить.'))return;
    remove.disabled=true;
    try{await api('/api/admin/orders/'+order.id,{method:'DELETE'});await loadDashboard();}
    catch(e){window.alert(e.message);remove.disabled=false;}
  });
  actions.append(save,remove);card.append(heading,details,name,phone,fulfillment,address,total,status,payment,actions);return card;
}
async function loadOrders(){
  const root=byId('orders');root.textContent='Загрузка…';
  try{
    const params=new URLSearchParams();
    if(byId('search').value.trim())params.set('q',byId('search').value.trim());
    if(byId('status').value)params.set('status',byId('status').value);
    const data=await api('/api/admin/orders?'+params.toString());root.replaceChildren();
    if(!data.orders.length){root.textContent='Заказов не найдено';return;}
    data.orders.forEach(order=>root.append(createOrderCard(order)));
  }catch(e){root.textContent=e.message;}
}
function compressImage(file){
  return new Promise((resolve,reject)=>{
    const image=new Image(),url=URL.createObjectURL(file);
    image.onload=()=>{
      const scale=Math.min(1,1400/Math.max(image.width,image.height));
      const canvas=document.createElement('canvas');canvas.width=Math.round(image.width*scale);canvas.height=Math.round(image.height*scale);
      const ctx=canvas.getContext('2d');ctx.drawImage(image,0,0,canvas.width,canvas.height);
      URL.revokeObjectURL(url);
      const data=canvas.toDataURL('image/webp',0.78);
      if(data.length>1_050_000){reject(new Error('Фотография слишком большая даже после сжатия. Выберите другое фото.'));return;}
      resolve(data);
    };
    image.onerror=()=>{URL.revokeObjectURL(url);reject(new Error('Не удалось прочитать изображение'));};
    image.src=url;
  });
}
async function readSelectedImages(){
  const files=Array.from(byId('product-images').files||[]);
  const converted=await Promise.all(files.map(compressImage));
  return [...editingImages,...converted].slice(0,6);
}
async function loadProducts(){
  const root=byId('product-list');root.textContent='Загрузка…';
  try{
    const data=await api('/api/admin/products');productsCache=data.products||[];root.replaceChildren();
    if(!productsCache.length){root.textContent='Товаров пока нет';return;}
    productsCache.forEach(product=>{
      const card=document.createElement('div');card.className='admin-product-row';
      if(product.images&&product.images[0]){const img=document.createElement('img');img.src=product.images[0];img.alt='Фото товара';card.append(img);}
      const title=document.createElement('b');title.textContent=product.title+' · '+Number(product.price).toLocaleString('ru-RU')+' ₽ · остаток: '+Number(product.stock??9999)+(product.active?'':' · скрыт');
      const edit=document.createElement('button');edit.className='add';edit.textContent='Изменить';
      edit.addEventListener('click',()=>{
        byId('product-id').value=product.id;byId('product-title').value=product.title;byId('product-description').value=product.description||'';
        byId('product-details').value=product.details||'';byId('product-price').value=product.price;byId('product-stock').value=product.stock??9999;editingImages=product.images||[];
        byId('product-active').checked=Boolean(product.active);byId('product-form-title').textContent='Редактирование товара';
        renderImagePreviews();window.scrollTo({top:byId('product-form').offsetTop-20,behavior:'smooth'});
      });
      const remove=document.createElement('button');remove.className='danger';remove.textContent='Скрыть';
      remove.addEventListener('click',async()=>{if(!confirm('Скрыть товар из магазина?'))return;await api('/api/admin/products/'+encodeURIComponent(product.id),{method:'DELETE'});await loadProducts();});
      card.append(title,edit,remove);root.append(card);
    });
  }catch(e){root.textContent=e.message;}
}
function renderImagePreviews(){
  const root=byId('image-previews');root.replaceChildren();
  editingImages.forEach((src,index)=>{
    const img=document.createElement('img');img.src=src;img.alt='Фото '+(index+1);root.append(img);
  });
  byId('image-count').textContent='Фотографий: '+editingImages.length+' / 6';
}
byId('product-images').addEventListener('change',async()=>{
  try{
    const newImages=await Promise.all(Array.from(byId('product-images').files||[]).map(compressImage));
    editingImages=[...editingImages,...newImages].slice(0,6);renderImagePreviews();
  }catch(e){message('product-result',e.message,true);}
  byId('product-images').value='';
});
byId('save-product').addEventListener('click',async()=>{
  const button=byId('save-product');button.disabled=true;
  try{
    const data={
      id:byId('product-id').value||null,title:byId('product-title').value.trim(),
      description:byId('product-description').value.trim(),details:byId('product-details').value.trim(),
      price:Number(byId('product-price').value),stock:Number(byId('product-stock').value),images:editingImages,active:byId('product-active').checked
    };
    await api('/api/admin/products',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    message('product-result','Товар сохранён.');resetProductForm();await loadProducts();
  }catch(e){message('product-result',e.message,true);}
  finally{button.disabled=false;}
});
function resetProductForm(){
  byId('product-form').reset();byId('product-id').value='';editingImages=[];byId('product-form-title').textContent='Новый товар';renderImagePreviews();
}
byId('reset-product').addEventListener('click',resetProductForm);
async function loadPromos(){
  const data=await api('/api/admin/promos');const root=byId('promo-list');root.replaceChildren();
  (data.promos||[]).forEach(p=>{
    const row=document.createElement('div');row.className='admin-product-row';
    const label=document.createElement('span');label.textContent=p.code+' · '+(p.discount_percent?p.discount_percent+'%':p.discount_amount+' ₽')+' · использован '+p.used_count+' раз'+(p.active?'':' · отключён');
    const button=document.createElement('button');button.className='danger';button.textContent='Отключить';
    button.addEventListener('click',async()=>{await api('/api/admin/promos/'+encodeURIComponent(p.code),{method:'DELETE'});await loadPromos();});
    row.append(label,button);root.append(row);
  });
}
byId('save-promo').addEventListener('click',async()=>{
  const percent=Number(byId('promo-percent').value||0),amount=Number(byId('promo-amount').value||0);
  try{
    await api('/api/admin/promos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      code:byId('promo-new-code').value,discount_percent:percent,discount_amount:amount,
      min_total:Number(byId('promo-min-total').value||0),max_uses:byId('promo-max-uses').value||null
    })});
    message('promo-result','Промокод сохранён.');byId('promo-form').reset();await loadPromos();
  }catch(e){message('promo-result',e.message,true);}
});
async function loadDelivery(){
  const response=await fetch('/api/store/settings',{cache:'no-store'});const d=await response.json();
  byId('delivery-fee').value=d.delivery_fee;byId('free-delivery-threshold').value=d.free_delivery_threshold;
  byId('delivery-enabled').checked=d.delivery_enabled;
  byId('loyalty-percent').value=d.loyalty_discount_percent||0;
  byId('loyalty-min-orders').value=d.loyalty_min_orders||3;
  byId('payment-phone').value=d.payment_phone||'';
  byId('payment-bank').value=d.payment_bank||'';
  byId('payment-card').value=d.payment_card||'';
  byId('payment-status').textContent=d.online_payment_enabled?'ЮKassa настроена. Не забудьте добавить URL webhook в кабинете ЮKassa.':'ЮKassa не подключена. Добавьте YOOKASSA_SHOP_ID и YOOKASSA_SECRET_KEY в переменные Render.';
  byId('payment-webhook-url').textContent=location.origin+'/api/payments/yookassa/webhook';
}
byId('save-delivery').addEventListener('click',async()=>{
  try{
    await api('/api/admin/store/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      delivery_fee:Number(byId('delivery-fee').value||0),free_delivery_threshold:Number(byId('free-delivery-threshold').value||0),delivery_enabled:byId('delivery-enabled').checked,
      loyalty_discount_percent:Number(byId('loyalty-percent').value||0),loyalty_min_orders:Number(byId('loyalty-min-orders').value||3),
      payment_phone:byId('payment-phone').value.trim(),payment_bank:byId('payment-bank').value.trim(),payment_card:byId('payment-card').value.replace(/\D/g,'')
    })});
    message('delivery-result','Настройки доставки и реквизиты оплаты сохранены.');
  }catch(e){message('delivery-result',e.message,true);}
});
async function loadReviews(){
  const root=byId('review-list');if(!root)return;root.textContent='Загрузка…';
  try{
    const data=await api('/api/admin/engagement/reviews');root.replaceChildren();
    if(!data.reviews||!data.reviews.length){root.textContent='Новых отзывов нет.';return;}
    data.reviews.forEach(review=>{
      const card=document.createElement('article');card.className='admin-order';
      const title=document.createElement('b');title.textContent=review.title+' · '+'★'.repeat(review.rating);
      const body=document.createElement('p');body.textContent=review.text||'Без текста';
      const actions=document.createElement('div');actions.className='admin-actions';
      const approve=document.createElement('button');approve.className='primary';approve.textContent='Опубликовать';
      approve.addEventListener('click',async()=>{approve.disabled=true;try{await api('/api/admin/engagement/reviews/'+review.id,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({approved:true})});await loadReviews();}catch(e){window.alert(e.message);approve.disabled=false;}});
      const reject=document.createElement('button');reject.className='danger';reject.textContent='Отклонить';
      reject.addEventListener('click',async()=>{reject.disabled=true;try{await api('/api/admin/engagement/reviews/'+review.id,{method:'DELETE'});await loadReviews();}catch(e){window.alert(e.message);reject.disabled=false;}});
      actions.append(approve,reject);card.append(title,body,actions);root.append(card);
    });
  }catch(e){root.textContent=e.message;}
}
async function loadDashboard(){
  message('error','');
  try{await Promise.all([loadStats(),loadOrders(),loadProducts(),loadPromos(),loadDelivery(),loadReviews()]);}
  catch(e){message('error',e.message,true);}
}
byId('load').addEventListener('click',loadDashboard);
if(window.Telegram&&window.Telegram.WebApp&&window.Telegram.WebApp.initData){
  const login=byId('key')&&byId('key').closest('.cart-panel');
  if(login)login.hidden=true;
  loadDashboard().catch(e=>message('error',e.message,true));
}
byId('refresh').addEventListener('click',loadOrders);
byId('search').addEventListener('keydown',e=>{if(e.key==='Enter')loadOrders();});
byId('status').addEventListener('change',loadOrders);
byId('broadcast').addEventListener('click',async()=>{
  const text=byId('broadcast-message').value.trim();
  if(!text){message('broadcast-result','Введите текст рассылки',true);return;}
  if(!confirm('Отправить сообщение всем подписанным пользователям бота?'))return;
  const button=byId('broadcast');button.disabled=true;message('broadcast-result','Отправка…');
  try{const d=await api('/api/admin/broadcast',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:text})});message('broadcast-result','Отправлено: '+d.sent+' · Ошибок: '+d.failed);}
  catch(e){message('broadcast-result',e.message,true);}
  finally{button.disabled=false;}
});
