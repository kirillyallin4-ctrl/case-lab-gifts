'use strict';
const tg=window.Telegram&&window.Telegram.WebApp?window.Telegram.WebApp:null;
if(tg){tg.ready();tg.expand();}
const byId=id=>document.getElementById(id);
const money=value=>Number(value||0).toLocaleString('ru-RU')+' ₽';
document.querySelectorAll('.account-tab').forEach(tab=>{
  tab.addEventListener('click',()=>{
    const target=tab.dataset.tab;
    document.querySelectorAll('.account-tab').forEach(item=>{
      const active=item===tab;
      item.classList.toggle('active',active);
      item.setAttribute('aria-selected',active?'true':'false');
    });
    document.querySelectorAll('.account-panel').forEach(panel=>{
      panel.hidden=panel.id!=='panel-'+target;
    });
    if(target==='orders')loadOrders();
  });
});
let loading=false;
let reviewProducts=[];
async function getInitData(timeoutMs=15000){
  const started=Date.now();
  while(Date.now()-started<timeoutMs){
    const value=window.Telegram&&window.Telegram.WebApp&&window.Telegram.WebApp.initData;
    if(typeof value==='string'&&value.length)return value;
    await new Promise(resolve=>setTimeout(resolve,200));
  }
  return '';
}
function showProfileError(message){
  byId('profile-name').textContent='Не удалось загрузить';
  byId('profile-username').textContent='—';
  byId('profile-telegram-id').textContent='—';
  byId('profile-phone').textContent='Недоступен';
  byId('account-greeting').textContent=message;
}
function statusClass(status){
  if(status==='Готов к выдаче'||status==='Передан клиенту')return 'status-done';
  if(status==='Отменён')return 'status-cancel';
  if(status==='Новый')return 'status-new';
  return '';
}
function renderProfile(profile){
  byId('profile-name').textContent=profile.customer_name||profile.first_name||'—';
  byId('profile-username').textContent=profile.username?'@'+profile.username:'—';
  byId('profile-telegram-id').textContent=profile.telegram_id?String(profile.telegram_id):'—';
  byId('profile-phone').textContent=profile.phone||'Появится после первого заказа';
}
async function loadEngagement(){
  const initData=await getInitData();if(!initData)return;
  try{
    const response=await fetch('/api/engagement/summary',{cache:'no-store',headers:{'X-Telegram-Init-Data':initData}});
    const data=await response.json().catch(()=>({}));if(!response.ok)return;
    const root=byId('engagement-card');root.replaceChildren();
    const title=document.createElement('h2');title.textContent='Бонусный счёт';
    const points=document.createElement('p');points.textContent=Number(data.points||0).toLocaleString('ru-RU')+' баллов';points.className='account-points';
    const note=document.createElement('p');note.className='hint';note.textContent='1 балл за каждые 100 ₽ в полученном заказе. За приглашённого друга начисляется по 100 баллов вам обоим после его первой полученной покупки.';
    const link=document.createElement('input');link.readOnly=true;link.value=data.referral_link||'';
    const copy=document.createElement('button');copy.type='button';copy.className='add';copy.textContent='Скопировать ссылку';
    copy.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(link.value);copy.textContent='Скопировано ✓';}catch(_){link.select();copy.textContent='Выделите ссылку для копирования';}});
    const invited=document.createElement('p');invited.className='hint';invited.textContent='Приглашено друзей: '+Number(data.invited_count||0);
    root.append(title,points,note,link,copy,invited);
  }catch(error){console.warn('Engagement data unavailable',error);}
}
function renderOrders(orders){
  const root=byId('account-orders');root.replaceChildren();
  byId('orders-count').textContent=orders.length+' '+(orders.length===1?'заказ':(orders.length>=2&&orders.length<=4?'заказа':'заказов'));
  if(!orders.length){
    const empty=document.createElement('div');empty.className='account-empty';
    empty.textContent='У вас пока нет заказов. Выберите подарок в магазине, и он появится здесь после оформления.';
    root.append(empty);return;
  }
  orders.forEach(order=>{
    const card=document.createElement('article');card.className='order-history-card';
    const meta=document.createElement('div');meta.className='order-meta';
    const title=document.createElement('h3');title.textContent='Заказ №'+order.id;
    const chip=document.createElement('span');chip.className='status-chip '+statusClass(order.status);chip.textContent=order.status||'Статус уточняется';
    meta.append(title,chip);
    const items=document.createElement('p');items.textContent='Состав: '+(order.items||'—');
    const total=document.createElement('p');total.textContent='Итого: '+money(order.total);
    const fulfillment=document.createElement('p');fulfillment.textContent='Получение: '+(order.fulfillment||'—');
    const payment=document.createElement('p');payment.textContent='Оплата: '+(order.payment_status==='paid'?'получена':(order.payment_status==='pending'?'ожидается':(order.payment_status||'по договорённости')));
    const date=document.createElement('small');date.textContent=order.created_at?'Создан: '+new Date(order.created_at).toLocaleString('ru-RU'):'';
    card.append(meta,items,total,fulfillment,payment,date);
    if(order.status!=='Отменён'){
      const repeat=document.createElement('button');repeat.type='button';repeat.className='add repeat-order-button';repeat.textContent='Повторить заказ';
      repeat.addEventListener('click',()=>{
        const basket=Object.create(null);
        const orderText=String(order.items||'');
        reviewProducts.forEach(product=>{
          const marker=product.title+' × ';
          const index=orderText.indexOf(marker);
          if(index<0)return;
          const raw=orderText.slice(index+marker.length);
          const quantity=parseInt(raw,10);
          if(Number.isFinite(quantity)&&quantity>0)basket[String(product.id)]=Math.min(20,quantity);
        });
        if(!Object.keys(basket).length){window.alert('Не удалось восстановить состав заказа.');return;}
        try{localStorage.setItem('caseLabRepeatCart',JSON.stringify(basket));window.location.href='/';}
        catch(_){window.alert('Не удалось подготовить повторный заказ.');}
      });
      card.append(repeat);
    }
    if(order.status==='Передан клиенту'){
      const purchased=reviewProducts.filter(product=>String(order.items||'').includes(product.title+' × '));
      if(purchased.length){
        const form=document.createElement('div');form.className='review-form';
        const heading=document.createElement('b');heading.textContent='Оставить отзыв о покупке';
        const productSelect=document.createElement('select');productSelect.setAttribute('aria-label','Товар для отзыва');
        purchased.forEach(product=>{const option=document.createElement('option');option.value=product.id;option.textContent=product.title;productSelect.append(option);});
        const rating=document.createElement('select');rating.setAttribute('aria-label','Оценка');
        for(let score=5;score>=1;score--){const option=document.createElement('option');option.value=String(score);option.textContent=score+' из 5 звёзд';rating.append(option);}
        const reviewText=document.createElement('textarea');reviewText.maxLength=1000;reviewText.placeholder='Расскажите о товаре (необязательно)';
        const submit=document.createElement('button');submit.type='button';submit.className='primary';submit.textContent='Отправить отзыв';
        const result=document.createElement('small');result.className='hint';result.setAttribute('role','status');
        submit.addEventListener('click',async()=>{
          submit.disabled=true;result.textContent='Отправляем…';
          try{
            const initData=await getInitData();if(!initData)throw new Error('Нет данных авторизации Telegram.');
            const response=await fetch('/api/reviews',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-Telegram-Init-Data':initData},body:JSON.stringify({product_id:productSelect.value,order_id:order.id,rating:Number(rating.value),text:reviewText.value.trim()})});
            const data=await response.json().catch(()=>({}));if(!response.ok)throw new Error(data.detail||'Не удалось отправить отзыв.');
            result.textContent='Отзыв отправлен на модерацию.';submit.textContent='Отправлено';
          }catch(error){result.textContent=error.message;submit.disabled=false;}
        });
        form.append(heading,productSelect,rating,reviewText,submit,result);card.append(form);
      }
    }
    root.append(card);
  });
}
async function loadOrders(){
  if(loading)return;loading=true;
  const button=byId('refresh-orders');button.disabled=true;button.textContent='Загружаем…';
  const root=byId('account-orders');root.textContent='Проверяем подключение к Telegram…';
  try{
    const initData=await getInitData();
    if(!initData){
      const message='Telegram не передал данные авторизации. Закройте личный кабинет и откройте его кнопкой «Личный кабинет» в чате с @caselab_shop_bot. Не открывайте ссылку отдельно в браузере.';
      showProfileError(message);
      throw new Error(message);
    }
    const user=tg&&tg.initDataUnsafe&&tg.initDataUnsafe.user;
    if(user)byId('account-greeting').textContent='Здравствуйте'+(user.first_name?', '+user.first_name:'')+'! Здесь собраны ваши покупки и их статусы.';
    else byId('account-greeting').textContent='Загружаем данные вашего Telegram-аккаунта…';
    const headers={'X-Telegram-Init-Data':initData};
    const [profileResponse,ordersResponse]=await Promise.all([
      fetch('/api/profile',{cache:'no-store',headers}),
      fetch('/api/orders/mine',{cache:'no-store',headers})
    ]);
    const [profile,data]=await Promise.all([
      profileResponse.json().catch(()=>({})),
      ordersResponse.json().catch(()=>({}))
    ]);
    if(!profileResponse.ok)throw new Error(profile.detail||'Сервер отклонил авторизацию профиля (HTTP '+profileResponse.status+').');
    if(!ordersResponse.ok)throw new Error(data.detail||'Не удалось загрузить заказы (HTTP '+ordersResponse.status+').');
    renderProfile(profile);
    const displayName=profile.customer_name||profile.first_name||(user&&user.first_name)||'';
    byId('account-greeting').textContent='Здравствуйте'+(displayName?', '+displayName:'')+'! Здесь собраны ваши покупки и их статусы.';
    const catalogResponse=await fetch('/api/products',{cache:'no-store'});
    const catalog=await catalogResponse.json().catch(()=>({}));
    reviewProducts=Array.isArray(catalog.products)?catalog.products:[];
    renderOrders(Array.isArray(data.orders)?data.orders:[]);
    loadEngagement();
  }catch(error){
    const message=error.message||'Ошибка загрузки личного кабинета.';
    if(byId('profile-name').textContent==='Загрузка…'||byId('profile-name').textContent==='Не удалось загрузить')showProfileError(message);
    root.replaceChildren();const box=document.createElement('div');box.className='account-error';box.textContent=message;root.append(box);
    byId('orders-count').textContent='—';
  }finally{
    loading=false;button.disabled=false;button.textContent='Обновить заказы';
  }
}
byId('refresh-orders').addEventListener('click',loadOrders);
loadOrders();
document.addEventListener('visibilitychange',()=>{if(!document.hidden)loadOrders();});
window.setInterval(()=>{if(!document.hidden)loadOrders();},45000);
