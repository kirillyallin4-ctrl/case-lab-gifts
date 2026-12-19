const products=[
  {title:'Подарочный набор (чехол + брелок)',price:1500,desc:'Стильный набор для подарка',art:'🎁'},
  {title:'Чехол для AirPods',price:1200,desc:'Аккуратная защита на каждый день',art:'🎧'},
  {title:'Чехол на iPhone',price:1000,desc:'Минималистичный дизайн',art:'📱'},
  {title:'Набор наклеек',price:1000,desc:'Детали, которые выделяют',art:'✨'}
];
const cart={};
const tg=window.Telegram?.WebApp;
tg?.ready();
tg?.expand();
const money=n=>n.toLocaleString('ru-RU')+' ₽';
const notice=document.querySelector('#notice');
function showNotice(message){
  notice.textContent=message;
  notice.scrollIntoView({behavior:'smooth',block:'nearest'});
}
function render(){
  document.querySelector('#products').innerHTML=products.map((p,i)=>`<article class="product"><div class="art">${p.art}</div><h3>${p.title}</h3><p>${p.desc}</p><div class="price-row"><span class="price">${money(p.price)}</span><button class="add" type="button" onclick="add(${i})">＋ В корзину</button></div></article>`).join('');
  const lines=Object.entries(cart).filter(([,q])=>q>0);
  document.querySelector('#cart-count').textContent=lines.reduce((s,[,q])=>s+q,0);
  document.querySelector('#cart-items').innerHTML=lines.length?lines.map(([i,q])=>`<div class="cart-line"><span>${products[i].title} × ${q}</span><span><b>${money(products[i].price*q)}</b> <button type="button" onclick="removeOne(${i})">−</button></span></div>`).join(''):'Добавь товары из каталога';
  document.querySelector('#total').textContent=money(lines.reduce((s,[i,q])=>s+products[i].price*q,0));
}
function add(i){cart[i]=(cart[i]||0)+1;notice.textContent='';render()}
function removeOne(i){cart[i]--;if(cart[i]<=0)delete cart[i];render()}
window.add=add;
window.removeOne=removeOne;
render();

document.querySelector('#checkout').addEventListener('submit',async e=>{
  e.preventDefault();
  const lines=Object.entries(cart).filter(([,q])=>q>0);
  if(!lines.length){
    showNotice('Сначала добавьте хотя бы один товар в корзину.');
    return;
  }
  const webApp=window.Telegram?.WebApp;
  const initData=webApp?.initData||'';
  if(!initData){
    showNotice('Откройте магазин через кнопку «Открыть магазин» в Telegram, затем повторите заказ.');
    webApp?.showAlert?.('Для оформления заказа откройте магазин внутри Telegram.');
    return;
  }
  const f=new FormData(e.target);
  const payload={
    name:String(f.get('name')||'').trim(),
    phone:String(f.get('phone')||'').trim(),
    fulfillment:f.get('fulfillment'),
    address:f.get('address'),
    items:lines.map(([i,quantity])=>({title:products[i].title,quantity}))
  };
  const btn=e.target.querySelector('button[type="submit"]');
  btn.disabled=true;
  btn.textContent='Отправляем заказ…';
  notice.textContent='';
  try{
    const r=await fetch('/api/orders',{
      method:'POST',
      headers:{'Content-Type':'application/json','X-Telegram-Init-Data':initData},
      body:JSON.stringify(payload)
    });
    const d=await r.json().catch(()=>({}));
    if(!r.ok){
      if(r.status===403) throw Error('Telegram не подтвердил запуск магазина. Закройте магазин и откройте его заново кнопкой в боте.');
      throw Error(d.detail||'Не удалось отправить заказ. Попробуйте ещё раз.');
    }
    showNotice(`Заказ №${d.order_id} принят! Администратор свяжется с вами.`);
    Object.keys(cart).forEach(k=>delete cart[k]);
    e.target.reset();
    render();
    webApp?.showAlert?.(`Заказ №${d.order_id} принят!`);
  }catch(err){
    showNotice(err.message||'Ошибка отправки заказа. Попробуйте ещё раз.');
  }finally{
    btn.disabled=false;
    btn.textContent='Оформить заказ';
  }
});
