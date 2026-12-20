'use strict';

let tg = null;

function getTelegramWebApp() {
  const webApp = window.Telegram && window.Telegram.WebApp
    ? window.Telegram.WebApp
    : null;
  if (webApp && webApp !== tg) {
    tg = webApp;
    if (typeof tg.ready === 'function') tg.ready();
    if (typeof tg.expand === 'function') tg.expand();
  }
  return webApp;
}

// Initialize immediately when Telegram's SDK is available. The accessor also
// retries during auth polling in case the SDK bridge becomes ready slightly later.
getTelegramWebApp();

const byId = id => document.getElementById(id);
const money = value => Number(value || 0).toLocaleString('ru-RU') + ' ₽';
const cart = Object.create(null);
const favoriteIds = new Set(JSON.parse(localStorage.getItem('caseLabFavorites')||'[]').map(String));
let products = [];
let settings = {delivery_fee:0,free_delivery_threshold:0,delivery_enabled:true,online_payment_enabled:false};
let promo = null;
let loyalty = {qualified:false,completed_orders:0,required_orders:3,discount_percent:0};
let checkoutInProgress = false;
let productSearch = '';
let pendingRequestId = newRequestId();
let cartSaveTimer=null;
let repeatOrderCart=null;
try{repeatOrderCart=JSON.parse(localStorage.getItem('caseLabRepeatCart')||'null');localStorage.removeItem('caseLabRepeatCart');}catch(_){repeatOrderCart=null;}


function newRequestId() {
  return window.crypto && crypto.randomUUID
    ? crypto.randomUUID()
    : 'req-' + Date.now() + '-' + Math.random().toString(16).slice(2);
}
function showNotice(message, error=false) {
  const box=byId('notice'); box.replaceChildren(); box.textContent=message; box.classList.toggle('error',Boolean(error));
}
async function reportManualPayment(orderId, button) {
  button.disabled=true;button.textContent='Отправляем…';
  try {
    const initData=await telegramInitData(15000);
    if(!initData)throw new Error('Откройте магазин через кнопку в чате с ботом.');
    const response=await fetch('/api/orders/'+orderId+'/payment-notice',{method:'POST',cache:'no-store',headers:{'X-Telegram-Init-Data':initData}});
    const data=await response.json().catch(()=>({}));
    if(!response.ok)throw new Error(data.detail||'Не удалось отправить уведомление');
    button.textContent='Отправлено администратору ✓';
  } catch(error) {button.disabled=false;button.textContent='Я оплатил';showNotice(error.message,true);}
}
function showPaymentInstructions(orderId,total,details) {
  const box=byId('notice');box.replaceChildren();box.classList.remove('error');
  const heading=document.createElement('b');heading.textContent='Заказ #'+orderId+' принят. К оплате: '+money(total);
  const intro=document.createElement('p');intro.textContent='Переведите точную сумму через СБП на телефон или по номеру карты:';
  const bank=document.createElement('p');bank.textContent='Банк: '+(details.bank||'Ozon Банк');
  const phone=document.createElement('p');phone.textContent='Телефон СБП: '+(details.phone||'не указан');
  const card=document.createElement('p');card.textContent='Карта: '+(details.card||'не указана');
  const copyPhone=document.createElement('button');copyPhone.type='button';copyPhone.className='add';copyPhone.textContent='Скопировать телефон';
  copyPhone.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(details.phone||'');copyPhone.textContent='Скопировано ✓';}catch(_){copyPhone.textContent='Не удалось скопировать';}});
  const copyCard=document.createElement('button');copyCard.type='button';copyCard.className='add';copyCard.textContent='Скопировать карту';
  copyCard.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(details.card||'');copyCard.textContent='Скопировано ✓';}catch(_){copyCard.textContent='Не удалось скопировать';}});
  const paid=document.createElement('button');paid.type='button';paid.className='primary';paid.textContent='Я оплатил';
  paid.addEventListener('click',()=>reportManualPayment(orderId,paid));
  const note=document.createElement('p');note.className='hint';note.textContent='После перевода нажмите «Я оплатил». Заказ будет ожидать ручного подтверждения продавцом.';
  box.append(heading,intro,bank,phone,copyPhone,card,copyCard,paid,note);
}
async function telegramInitData(timeoutMs=15000) {
  const started=Date.now();
  while(Date.now()-started<timeoutMs) {
    const webApp=getTelegramWebApp();
    const data=webApp&&webApp.initData;
    if(typeof data==='string' && data.length>0) return data;
    await new Promise(resolve=>setTimeout(resolve,200));
  }
  return '';
}
function getSubtotal() {
  return Object.entries(cart).reduce((sum,[id,qty])=>{
    const product=products.find(item=>item.id===id);
    return sum+(product?product.price*qty:0);
  },0);
}
function getDeliveryFee() {
  if(!byId('fulfillment') || byId('fulfillment').value!=='Доставка') return 0;
  if(!settings.delivery_enabled) return 0;
  const subtotal=getSubtotal();
  if(settings.free_delivery_threshold>0 && subtotal>=settings.free_delivery_threshold) return 0;
  return settings.delivery_fee;
}
function createPhotoGallery(images,title) {
  const gallery=document.createElement('div'); gallery.className='product-gallery';
  if(Array.isArray(images) && images.length) {
    images.slice(0,6).forEach((src,index)=>{
      const img=document.createElement('img'); img.src=src; img.alt=title+' · фото '+(index+1);
      img.loading='lazy'; img.addEventListener('click',()=>window.open(src,'_blank','noopener,noreferrer'));
      gallery.append(img);
    });
  } else {
    const placeholder=document.createElement('div'); placeholder.className='photo-placeholder';
    placeholder.textContent='Фотография товара будет добавлена продавцом';
    gallery.append(placeholder);
  }
  return gallery;
}
async function showProductDetails(product){
  const dialog=byId('product-dialog');
  if(!dialog)return;
  const content=byId('product-dialog-content');content.replaceChildren();
  const close=document.createElement('button');close.type='button';close.className='product-dialog-close';close.textContent='×';close.setAttribute('aria-label','Закрыть');close.addEventListener('click',()=>dialog.close());
  const title=document.createElement('h2');title.textContent=product.title;
  const gallery=document.createElement('div');gallery.className='product-dialog-gallery';
  if(Array.isArray(product.images)&&product.images.length){
    product.images.slice(0,6).forEach((src,index)=>{const img=document.createElement('img');img.src=src;img.alt=product.title+' · фото '+(index+1);img.loading='lazy';gallery.append(img);});
  }else{const empty=document.createElement('div');empty.className='photo-placeholder';empty.textContent='Фотография товара будет добавлена продавцом';gallery.append(empty);}
  const price=document.createElement('b');price.className='product-dialog-price';price.textContent=money(product.price);
  const description=document.createElement('p');description.textContent=product.description||'Описание скоро появится.';
  const details=document.createElement('p');details.className='product-dialog-details';details.textContent=product.details||'Подробности уточняйте у продавца.';
  const stock=document.createElement('p');stock.className='product-dialog-stock';stock.textContent=Number(product.stock??9999)>0?'В наличии: '+Number(product.stock??9999):'Нет в наличии';
  const reviewsTitle=document.createElement('h3');reviewsTitle.textContent='Отзывы покупателей';
  const reviews=document.createElement('div');reviews.className='product-dialog-reviews';reviews.textContent='Загружаем отзывы…';
  const add=document.createElement('button');add.type='button';add.className='primary';add.textContent='Добавить в корзину';add.disabled=Number(product.stock??9999)<=0;
  add.addEventListener('click',()=>{const id=String(product.id),available=Number(product.stock??9999);if((cart[id]||0)>=available){showNotice('Доступно только '+available+' шт. этого товара.',true);return;}cart[id]=(cart[id]||0)+1;promo=null;byId('promo-result').textContent='';renderCart();add.textContent='Добавлено ✓';});
  content.append(close,gallery,title,price,description,details,stock,reviewsTitle,reviews,add);
  if(typeof dialog.showModal==='function')dialog.showModal();else dialog.setAttribute('open','');
  try{
    const response=await fetch('/api/products/'+encodeURIComponent(product.id)+'/reviews',{cache:'no-store'});
    const data=await response.json().catch(()=>({}));
    reviews.replaceChildren();
    if(!response.ok||!Array.isArray(data.reviews)||!data.reviews.length){reviews.textContent='Пока нет опубликованных отзывов.';return;}
    data.reviews.forEach(review=>{const row=document.createElement('article');row.className='product-dialog-review';const stars=document.createElement('b');stars.textContent='★'.repeat(Number(review.rating||0));const text=document.createElement('p');text.textContent=review.text||'Покупатель оставил оценку без комментария.';row.append(stars,text);reviews.append(row);});
  }catch(_){reviews.textContent='Не удалось загрузить отзывы.';}
}
function renderProducts() {
  const root=byId('products'); root.replaceChildren();
  const query=productSearch.trim().toLocaleLowerCase('ru-RU');
  const visibleProducts=products.filter(product=>!query || [product.title,product.description,product.details].join(' ').toLocaleLowerCase('ru-RU').includes(query));
  const counter=byId('search-count');
  if(counter)counter.textContent=query?('Найдено: '+visibleProducts.length):('Товаров: '+products.length);
  if(!products.length) {
    const empty=document.createElement('p'); empty.textContent='Каталог пока пуст. Загляните позже.'; root.append(empty); return;
  }
  if(!visibleProducts.length) {
    const empty=document.createElement('p');empty.className='catalog-empty';empty.textContent='Ничего не найдено. Попробуйте изменить запрос.';root.append(empty);return;
  }
  visibleProducts.forEach(product=>{
    const card=document.createElement('article'); card.className='product';
    const gallery=createPhotoGallery(product.images,product.title); card.append(gallery);
    fetch('/api/products/'+encodeURIComponent(product.id)+'/reviews',{cache:'no-store'}).then(response=>response.ok?response.json():null).then(data=>{
      if(!data||!Array.isArray(data.reviews)||!data.reviews.length)return;
      const average=data.reviews.reduce((sum,review)=>sum+Number(review.rating||0),0)/data.reviews.length;
      const rating=document.createElement('p');rating.className='product-rating';
      rating.textContent='★ '+average.toFixed(1)+' · '+data.reviews.length+' '+(data.reviews.length===1?'отзыв':'отзывов');
      card.insertBefore(rating,card.children[1]||null);
      data.reviews.slice(0,2).forEach(review=>{
        if(!review.text)return;
        const snippet=document.createElement('p');snippet.className='product-review-snippet';
        snippet.textContent='★'.repeat(Number(review.rating||0))+' · '+review.text;
        card.append(snippet);
      });
    }).catch(()=>{});
    const title=document.createElement('h3'); title.textContent=product.title;
    const desc=document.createElement('p'); desc.textContent=product.description||'';
    const details=document.createElement('p'); details.className='product-details'; details.textContent=product.details||'';
    const bottom=document.createElement('div'); bottom.className='price-row';
    const price=document.createElement('span'); price.className='price'; price.textContent=money(product.price);
    const favorite=document.createElement('button');favorite.type='button';favorite.className='add favorite-toggle';favorite.textContent=favoriteIds.has(String(product.id))?'♥':'♡';favorite.setAttribute('aria-label',favoriteIds.has(String(product.id))?'Убрать из избранного':'Добавить в избранное');favorite.title=favoriteIds.has(String(product.id))?'В избранном':'В избранное';
    gallery.append(favorite);
    favorite.addEventListener('click',()=>{const id=String(product.id);if(favoriteIds.has(id))favoriteIds.delete(id);else favoriteIds.add(id);localStorage.setItem('caseLabFavorites',JSON.stringify([...favoriteIds]));favorite.textContent=favoriteIds.has(id)?'♥':'♡';favorite.setAttribute('aria-label',favoriteIds.has(id)?'Убрать из избранного':'Добавить в избранное');favorite.title=favoriteIds.has(id)?'В избранном':'В избранное';renderFavorites();});
    const stock=document.createElement('p');stock.className='product-details';stock.textContent=Number(product.stock??9999)>0?'В наличии: '+Number(product.stock??9999):'Нет в наличии';
    const add=document.createElement('button');
    add.type='button'; add.className='add'; add.dataset.add=String(product.id);
    add.textContent='＋ В корзину'; add.setAttribute('aria-label','Добавить '+product.title+' в корзину');
    add.addEventListener('click',()=>{
      const id=String(product.id);
      if(!products.some(item=>String(item.id)===id)) {
        showNotice('Этот товар больше недоступен. Обновите каталог.',true); return;
      }
      const available=Number(product.stock??9999);
      if((cart[id]||0)>=available){showNotice('Доступно только '+available+' шт. этого товара.',true);return;}
      cart[id]=(cart[id]||0)+1;
      promo=null; byId('promo-result').textContent='';
      renderCart();
      add.textContent='Добавлено ✓';
      window.setTimeout(()=>{add.textContent='＋ В корзину';},900);
    });
    add.disabled=Number(product.stock??9999)<=0;
    if(add.disabled)add.textContent='Нет в наличии';
    bottom.append(price,add);
    const info=document.createElement('div'); info.className='product-info';
    const more=document.createElement('button');more.type='button';more.className='product-more';more.textContent='Подробнее о товаре';more.addEventListener('click',()=>showProductDetails(product));
    info.append(title,desc,details,stock,more,bottom); card.append(info); root.append(card);
  });
}
function productThumb(product){
  const wrap=document.createElement('div');wrap.className='mini-product-thumb';
  const src=Array.isArray(product.images)&&product.images.length?product.images[0]:'';
  if(src){const img=document.createElement('img');img.src=src;img.alt=product.title;img.loading='lazy';wrap.append(img);}
  else{wrap.textContent='CL';}
  return wrap;
}
function renderFavorites(){
  const root=byId('favorite-items');if(!root)return;root.replaceChildren();
  const saved=products.filter(p=>favoriteIds.has(String(p.id)));
  if(!saved.length){root.textContent='Пока ничего не сохранено. Нажмите ♡ у понравившегося товара.';return;}
  saved.forEach(p=>{
    const row=document.createElement('div');row.className='favorite-row';
    const thumb=productThumb(p);
    const info=document.createElement('div');info.className='favorite-info';
    const name=document.createElement('span');name.textContent=p.title;
    const price=document.createElement('b');price.textContent=money(p.price);
    info.append(name,price);
    const actions=document.createElement('div');actions.className='favorite-actions';
    const heart=document.createElement('span');heart.className='favorite-heart';heart.textContent='♥';
    const remove=document.createElement('button');remove.type='button';remove.textContent='Убрать';
    remove.addEventListener('click',()=>{favoriteIds.delete(String(p.id));localStorage.setItem('caseLabFavorites',JSON.stringify([...favoriteIds]));renderProducts();renderFavorites();});
    actions.append(heart,remove);row.append(thumb,info,actions);root.append(row);
  });
}
async function saveAbandonedCartSnapshot(){
  const initData=await telegramInitData(2500);if(!initData)return;
  const items=Object.entries(cart).filter(([,quantity])=>quantity>0).map(([id,quantity])=>({id,quantity}));
  fetch('/api/cart/snapshot',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-Telegram-Init-Data':initData},body:JSON.stringify({items})}).catch(error=>console.warn('Cart snapshot not saved',error));
}
function scheduleCartSnapshot(){
  if(cartSaveTimer)window.clearTimeout(cartSaveTimer);
  cartSaveTimer=window.setTimeout(saveAbandonedCartSnapshot,1200);
}
function renderCart() {
  const root=byId('cart-items'); root.replaceChildren();
  const lines=Object.entries(cart).filter(([,qty])=>qty>0);
  let count=0;
  if(!lines.length) {
    const empty=document.createElement('span'); empty.textContent='Добавьте товары из каталога'; root.append(empty);
  } else {
    lines.forEach(([id,qty])=>{
      const product=products.find(item=>item.id===id); if(!product) return;
      count+=qty;
      const line=document.createElement('div'); line.className='cart-line';
      const item=document.createElement('div');item.className='cart-item-main';
      item.append(productThumb(product));
      const name=document.createElement('span'); name.textContent=product.title+' × '+qty;item.append(name);
      const right=document.createElement('div');right.className='cart-line-controls';
      const price=document.createElement('b'); price.textContent=money(product.price*qty);
      const controls=document.createElement('div');controls.className='quantity-controls';
      const remove=document.createElement('button');remove.type='button';remove.textContent='−';remove.setAttribute('aria-label','Уменьшить количество '+product.title);
      remove.addEventListener('click',()=>{if(!cart[id])return;cart[id]-=1;if(cart[id]<=0)delete cart[id];promo=null;byId('promo-result').textContent='';renderCart();});
      const quantity=document.createElement('span');quantity.textContent=String(qty);quantity.setAttribute('aria-label','Количество');
      const add=document.createElement('button');add.type='button';add.textContent='+';add.setAttribute('aria-label','Увеличить количество '+product.title);
      add.disabled=qty>=Number(product.stock??9999);
      add.addEventListener('click',()=>{if((cart[id]||0)>=Number(product.stock??9999)){showNotice('Больше нет в наличии.',true);return;}cart[id]=(cart[id]||0)+1;promo=null;byId('promo-result').textContent='';renderCart();});
      controls.append(remove,quantity,add);right.append(price,controls);line.append(item,right);root.append(line);
    });
  }
  byId('cart-count').textContent=String(count);
  const navCartCount=byId('nav-cart-count');if(navCartCount)navCartCount.textContent=String(count);
  const subtotal=getSubtotal();
  const loyaltyDiscount=loyalty.qualified?Math.floor(subtotal*loyalty.discount_percent/100):0;
  const discount=Math.min(subtotal,(promo?promo.discount:0)+loyaltyDiscount);
  const delivery=getDeliveryFee();
  byId('subtotal').textContent=money(subtotal);
  byId('discount-total').textContent='− '+money(discount);
  byId('delivery-total').textContent=money(delivery);
  byId('total').textContent=money(Math.max(0,subtotal-discount)+delivery);
  if(promo) byId('promo-result').textContent='Промокод '+promo.code+' применён: скидка '+money(discount);
  const address=byId('address');
  const needsAddress=byId('fulfillment').value==='Доставка';
  address.required=needsAddress;
  address.disabled=!needsAddress;
  address.placeholder=needsAddress?'Полный адрес доставки (обязательно)':'Адрес не требуется при самовывозе';
  byId('delivery-note').textContent=!settings.delivery_enabled?'Доставка сейчас недоступна.':(settings.free_delivery_threshold>0?'Бесплатная доставка от '+money(settings.free_delivery_threshold):'');
  byId('loyalty-note').textContent=settings.loyalty_discount_percent>0?(loyalty.qualified?'Ваша скидка постоянного клиента: '+loyalty.discount_percent+'% после '+loyalty.completed_orders+' готовых заказов.':'Скидка постоянного клиента '+settings.loyalty_discount_percent+'% действует после '+settings.loyalty_min_orders+' готовых заказов.'):'Программа скидок постоянным клиентам пока выключена.';
  byId('payment-online').disabled=!settings.online_payment_enabled;
  if(!settings.online_payment_enabled) byId('payment-online').textContent='Онлайн-оплата (пока не подключена)';
  scheduleCartSnapshot();
}
async function loadLoyalty() {
  const initData=await telegramInitData();
  if(!initData)return;
  try {
    const response=await fetch('/api/loyalty/status',{cache:'no-store',headers:{'X-Telegram-Init-Data':initData}});
    if(response.ok)loyalty=await response.json();
  } catch(error) { console.warn('Could not load loyalty status',error); }
}
async function loadStore() {
  try {
    const [catalog,config]=await Promise.all([
      fetch('/api/products',{cache:'no-store'}),
      fetch('/api/store/settings',{cache:'no-store'})
    ]);
    if(!catalog.ok || !config.ok) throw new Error('Сервер магазина временно недоступен');
    const productData=await catalog.json(); settings=await config.json();
    products=Array.isArray(productData.products)?productData.products:[];
    if(repeatOrderCart&&typeof repeatOrderCart==='object'){
      Object.entries(repeatOrderCart).forEach(([id,quantity])=>{
        const product=products.find(item=>String(item.id)===String(id));
        if(!product)return;
        const max=Math.max(0,Number(product.stock??9999));
        const count=Math.min(max,Math.max(0,Number(quantity)||0),20);
        if(count>0)cart[String(id)]=count;
      });
      repeatOrderCart=null;
    }
    // Показываем каталог сразу: загрузка персональной скидки не должна
    // задерживать отображение товаров, если Telegram долго отдаёт initData.
    renderProducts();
    renderFavorites();
    renderCart();
    byId('support-link').href=settings.support_url;
    byId('support-link').textContent='Связаться с продавцом';
    // Персональные данные загружаются в фоне и обновляют только расчёт корзины.
    loadLoyalty().then(renderCart);
  } catch(error) { showNotice(error.message||'Не удалось загрузить каталог. Обновите страницу.',true); }
}
// Кнопки товаров и корзины получают собственные обработчики при создании DOM-элементов.

byId('fulfillment').addEventListener('change',()=>{promo=null;byId('promo-result').textContent='';renderCart();});
byId('product-search').addEventListener('input',event=>{productSearch=event.target.value||'';renderProducts();});
byId('apply-promo').addEventListener('click',async()=>{
  const code=byId('promo-code').value.trim().toUpperCase();
  const subtotal=getSubtotal();
  if(!code){promo=null;byId('promo-result').textContent='Введите промокод.';renderCart();return;}
  if(subtotal<=0){byId('promo-result').textContent='Сначала добавьте товары в корзину.';return;}
  const initData=await telegramInitData();
  if(!initData){byId('promo-result').textContent='Telegram не передал данные авторизации. Откройте магазин кнопкой в чате с ботом.';return;}
  const params=new URLSearchParams({code,subtotal:String(subtotal)});
  try {
    const response=await fetch('/api/promo/validate?'+params,{headers:{'X-Telegram-Init-Data':initData},cache:'no-store'});
    const result=await response.json().catch(()=>({}));
    if(!response.ok) throw new Error(result.detail||'Промокод не принят');
    promo=result; renderCart();
  } catch(error) { promo=null; byId('promo-result').textContent=error.message; renderCart(); }
});
async function loadMyOrders() {
  const target=byId('my-orders'); if(!target)return;
  target.textContent='Загрузка…';
  const initData=await telegramInitData();
  if(!initData){target.textContent='Откройте магазин из чата с ботом, чтобы посмотреть свои заказы.';return;}
  try {
    const response=await fetch('/api/orders/mine',{cache:'no-store',headers:{'X-Telegram-Init-Data':initData}});
    const data=await response.json().catch(()=>({}));
    if(!response.ok) throw new Error(data.detail||'Не удалось загрузить заказы');
    target.replaceChildren();
    if(!data.orders||!data.orders.length){target.textContent='У вас пока нет заказов.';return;}
    data.orders.forEach(order=>{
      const card=document.createElement('article');card.className='order-history-card';
      const title=document.createElement('b');title.textContent='Заказ #'+order.id+' · '+order.status;
      const items=document.createElement('p');items.textContent=order.items;
      const total=document.createElement('p');total.textContent='Итого: '+money(order.total);
      const status=document.createElement('p');status.textContent='Оплата: '+(order.payment_status==='paid'?'получена':(order.payment_status||'по договорённости'));
      const date=document.createElement('small');date.textContent=order.created_at?new Date(order.created_at).toLocaleString('ru-RU'):'';
      card.append(title,items,total,status,date);target.append(card);
    });
  } catch(error){target.textContent=error.message||'Ошибка загрузки заказов';}
}

const form=byId('checkout');
form.addEventListener('submit',async event=>{
  event.preventDefault();
  if(checkoutInProgress || !form.reportValidity()) return;
  const lines=Object.entries(cart).filter(([,qty])=>qty>0);
  if(!lines.length){showNotice('Сначала добавьте товар в корзину.',true);return;}
  const fulfillment=byId('fulfillment').value;
  if(fulfillment==='Доставка'&&!settings.delivery_enabled){showNotice('Доставка сейчас недоступна.',true);return;}
  const button=form.querySelector('button[type="submit"]');
  checkoutInProgress=true;button.disabled=true;button.textContent='Проверяем Telegram…';
  try {
    const initData=await telegramInitData(20000);
    if(!initData)throw new Error('Telegram не передал данные авторизации за 20 секунд. Закройте Mini App и откройте магазин кнопкой «Открыть магазин» в чате с @caselab_shop_bot.');
    const data=new FormData(form);
    const payload={
      name:String(data.get('name')||'').trim(),
      phone:String(data.get('phone')||'').trim(),
      fulfillment,
      address:String(data.get('address')||'').trim(),
      promo_code:promo?promo.code:'',
      payment_method:String(data.get('payment_method')||'manual'),
      request_id:pendingRequestId,
      items:lines.map(([id,quantity])=>({id,quantity}))
    };
    button.textContent='Отправляем заказ…';
    const response=await fetch('/api/orders',{
      method:'POST',cache:'no-store',
      headers:{'Content-Type':'application/json','X-Telegram-Init-Data':initData},
      body:JSON.stringify(payload)
    });
    const result=await response.json().catch(()=>({}));
    if(!response.ok) {
      const error=new Error(result.detail||'Ошибка оформления заказа: '+response.status);
      error.status=response.status;
      throw error;
    }
    if(payload.payment_method==='manual' && result.payment_details)showPaymentInstructions(result.order_id,result.total,result.payment_details);
    else showNotice('Заказ №'+result.order_id+' принят. К оплате: '+money(result.total)+'. Продавец свяжется с вами.');
    pendingRequestId=newRequestId();Object.keys(cart).forEach(id=>delete cart[id]);
    promo=null;byId('promo-code').value='';byId('promo-result').textContent='';
    form.reset();renderCart();
    if(tg&&typeof tg.showAlert==='function')tg.showAlert('Заказ №'+result.order_id+' принят!');
  } catch(error) {
    console.error('CASE LAB checkout failed',error.status||'network',error.message);
    showNotice(error.message||'Не удалось отправить заказ. Проверьте интернет и повторите попытку.',true);
  } finally {
    checkoutInProgress=false;button.disabled=false;button.textContent='Оформить заказ';
  }
});
window.addEventListener('error',event=>{
  console.error('CASE LAB frontend error',event.message,event.filename,event.lineno);
  showNotice('Ошибка интерфейса. Обновите магазин через кнопку в чате с ботом.',true);
});
window.addEventListener('unhandledrejection',event=>{
  console.error('CASE LAB unhandled promise rejection',event.reason);
  showNotice('Не удалось выполнить действие. Проверьте соединение и повторите.',true);
});
loadStore();

(async()=>{
  const entry=byId('admin-entry');
  if(!entry)return;
  const initData=await telegramInitData(5000);
  if(!initData)return;
  try{
    const response=await fetch('/api/admin/stats',{cache:'no-store',headers:{'X-Telegram-Init-Data':initData}});
    if(response.ok)entry.hidden=false;
  }catch(error){console.warn('Admin entry unavailable',error);}
})();
