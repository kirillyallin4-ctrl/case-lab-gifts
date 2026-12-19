'use strict';

const products = [
  { title: 'Подарочный набор (чехол + брелок)', price: 1500, desc: 'Стильный набор для подарка', art: '🎁' },
  { title: 'Чехол для AirPods', price: 1200, desc: 'Аккуратная защита на каждый день', art: '🎧' },
  { title: 'Чехол на iPhone', price: 1000, desc: 'Минималистичный дизайн', art: '📱' },
  { title: 'Набор наклеек', price: 1000, desc: 'Детали, которые выделяют', art: '✨' }
];

const cart = Object.create(null);
const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tg) {
  tg.ready();
  tg.expand();
}

const money = value => Number(value).toLocaleString('ru-RU') + ' ₽';
const byId = id => document.getElementById(id);
const form = byId('checkout');
const notice = byId('notice');
let checkoutInProgress = false;
const newRequestId = () => (window.crypto && crypto.randomUUID)
  ? crypto.randomUUID()
  : 'req-' + Date.now() + '-' + Math.random().toString(16).slice(2);
let pendingRequestId = newRequestId();

function showNotice(message, isError) {
  notice.textContent = message;
  notice.classList.toggle('error', Boolean(isError));
  notice.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function render() {
  byId('products').innerHTML = products.map((product, index) =>
    '<article class="product">' +
      '<div class="art">' + product.art + '</div>' +
      '<h3>' + product.title + '</h3>' +
      '<p>' + product.desc + '</p>' +
      '<div class="price-row"><span class="price">' + money(product.price) + '</span>' +
      '<button class="add" type="button" data-add="' + index + '">＋ В корзину</button></div>' +
    '</article>'
  ).join('');

  const lines = Object.keys(cart).filter(key => cart[key] > 0);
  byId('cart-count').textContent = lines.reduce((sum, key) => sum + cart[key], 0);
  byId('cart-items').innerHTML = lines.length ? lines.map(key =>
    '<div class="cart-line"><span>' + products[key].title + ' × ' + cart[key] + '</span>' +
    '<span><b>' + money(products[key].price * cart[key]) + '</b> ' +
    '<button type="button" data-remove="' + key + '" aria-label="Убрать один товар">−</button></span></div>'
  ).join('') : 'Добавь товары из каталога';

  byId('total').textContent = money(lines.reduce((sum, key) =>
    sum + products[key].price * cart[key], 0
  ));
}

byId('products').addEventListener('click', event => {
  const button = event.target.closest('[data-add]');
  if (!button) return;
  const index = Number(button.dataset.add);
  if (!Number.isInteger(index) || !products[index]) return;
  cart[index] = (cart[index] || 0) + 1;
  notice.textContent = '';
  render();
});

byId('cart-items').addEventListener('click', event => {
  const button = event.target.closest('[data-remove]');
  if (!button) return;
  const index = button.dataset.remove;
  if (!Object.prototype.hasOwnProperty.call(cart, index)) return;
  cart[index] -= 1;
  if (cart[index] <= 0) delete cart[index];
  render();
});

async function getTelegramInitData(timeoutMs = 1500) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const webApp = window.Telegram && window.Telegram.WebApp;
    if (webApp && typeof webApp.initData === 'string' && webApp.initData.length > 0) {
      return webApp.initData;
    }
    await new Promise(resolve => setTimeout(resolve, 150));
  }
  return '';
}

function showOpenBotLink() {
  const link = document.createElement('a');
  link.href = 'https://t.me/caselab_shop_bot?start=shop';
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.textContent = 'Открыть бота в Telegram';
  notice.append(' ', link);
}

async function submitOrder(event) {
  if (event) event.preventDefault();
  if (checkoutInProgress) return;

  if (!form.reportValidity()) return;

  const lines = Object.keys(cart).filter(key => cart[key] > 0);
  if (!lines.length) {
    showNotice('Сначала добавьте хотя бы один товар в корзину.', true);
    return;
  }

  const webApp = window.Telegram && window.Telegram.WebApp
    ? window.Telegram.WebApp
    : null;
  const initData = await getTelegramInitData();

  if (!initData) {
    showNotice('Не удалось получить авторизацию Telegram. Откройте магазин кнопкой «Магазин» в чате с ботом или через меню бота.', true);
    showOpenBotLink();
    if (webApp && typeof webApp.showAlert === 'function') {
      webApp.showAlert('Для оформления заказа откройте магазин из меню или кнопки в чате с @caselab_shop_bot.');
    }
    return;
  }

  const data = new FormData(form);
  const payload = {
    name: String(data.get('name') || '').trim(),
    phone: String(data.get('phone') || '').trim(),
    fulfillment: String(data.get('fulfillment') || 'Самовывоз'),
    address: String(data.get('address') || '').trim(),
    request_id: pendingRequestId,
    items: lines.map(key => ({
      title: products[key].title,
      quantity: cart[key]
    }))
  };

  const button = form.querySelector('button[type="submit"]');
  checkoutInProgress = true;
  button.disabled = true;
  button.textContent = 'Отправляем заказ…';
  showNotice('Отправляем заказ. Не закрывайте магазин…', false);

  try {
    const response = await fetch('/api/orders', {
      method: 'POST',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/json',
        'X-Telegram-Init-Data': initData
      },
      body: JSON.stringify(payload)
    });

    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message = result.detail ||
        (response.status === 403
          ? 'Не удалось подтвердить Telegram. Закройте магазин и откройте его заново через кнопку в боте.'
          : 'Сервер не принял заказ. Код ошибки: ' + response.status);
      throw new Error(message);
    }

    showNotice('Заказ №' + result.order_id + ' принят! Администратор свяжется с вами.', false);
    pendingRequestId = newRequestId();
    Object.keys(cart).forEach(key => delete cart[key]);
    form.reset();
    render();
    if (webApp && typeof webApp.showAlert === 'function') {
      webApp.showAlert('Заказ №' + result.order_id + ' принят!');
    }
  } catch (error) {
    showNotice(error && error.message
      ? error.message
      : 'Не удалось отправить заказ. Проверьте интернет и попробуйте ещё раз.', true);
  } finally {
    checkoutInProgress = false;
    button.disabled = false;
    button.textContent = 'Оформить заказ';
  }
}

// Handle both tapping the visible button and submitting the form from the keyboard.
// The in-progress guard prevents the two browser events from sending duplicate orders.
form.elements.fulfillment.addEventListener('change', () => {
  const addressField = form.elements.address;
  const needsAddress = form.elements.fulfillment.value === 'Доставка';
  addressField.required = needsAddress;
  addressField.placeholder = needsAddress ? 'Полный адрес доставки (обязательно)' : 'Адрес или комментарий';
});
form.addEventListener('submit', submitOrder);
form.querySelector('button[type="submit"]').addEventListener('click', submitOrder);

window.addEventListener('error', () => {
  showNotice('Не удалось загрузить часть магазина. Закройте окно и откройте магазин заново через бота.', true);
});


async function loadMyOrders() {
  const target = byId('my-orders');
  if (!target) return;
  const initData = await getTelegramInitData();
  if (!initData) {
    target.textContent = 'Откройте магазин через Telegram, чтобы увидеть свои заказы.';
    return;
  }
  target.textContent = 'Загрузка заказов…';
  try {
    const response = await fetch('/api/orders/mine', {
      cache: 'no-store',
      headers: { 'X-Telegram-Init-Data': initData }
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Не удалось загрузить заказы');
    target.textContent = '';
    if (!data.orders || !data.orders.length) {
      target.textContent = 'У вас пока нет заказов.';
      return;
    }
    data.orders.forEach(order => {
      const row = document.createElement('p');
      row.textContent = 'Заказ #' + order.id + ' · ' + order.status + ' · ' + money(order.total);
      target.append(row);
    });
  } catch (error) {
    target.textContent = error.message || 'Ошибка загрузки заказов';
  }
}
const historyButton = byId('load-my-orders');
if (historyButton) historyButton.addEventListener('click', loadMyOrders);

render();
