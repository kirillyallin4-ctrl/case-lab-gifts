'use strict';

const ADMIN_STATUSES = ['Новый', 'Подтверждён', 'Выполняется', 'Готов', 'Отменён'];

async function loadOrders() {
  const key = document.querySelector('#key').value;
  const root = document.querySelector('#orders');
  root.textContent = 'Загрузка…';
  try {
    const response = await fetch('/api/admin/orders', {
      cache: 'no-store',
      headers: { 'X-Admin-Key': key }
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Не удалось загрузить заказы');
    root.replaceChildren();
    if (!data.orders || !data.orders.length) {
      root.textContent = 'Заказов пока нет';
      return;
    }
    data.orders.forEach(order => root.append(createOrderCard(order, key)));
  } catch (error) {
    root.textContent = error.message || 'Ошибка загрузки заказов';
  }
}

function createOrderCard(order, key) {
  const card = document.createElement('article');
  card.className = 'product';
  card.style.marginTop = '12px';

  const title = document.createElement('b');
  title.textContent = 'Заказ #' + order.id;

  const details = document.createElement('p');
  details.textContent = [
    order.customer_name + ' · ' + order.phone,
    order.items,
    order.total + ' ₽ · ' + order.fulfillment,
    order.address || ''
  ].join('\n');

  const select = document.createElement('select');
  ADMIN_STATUSES.forEach(status => {
    const option = document.createElement('option');
    option.value = status;
    option.textContent = status;
    option.selected = order.status === status;
    select.append(option);
  });
  select.addEventListener('change', async () => {
    select.disabled = true;
    try {
      const response = await fetch('/api/admin/orders/' + encodeURIComponent(order.id), {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          'X-Admin-Key': key
        },
        body: JSON.stringify({ status: select.value })
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || 'Не удалось изменить статус');
    } catch (error) {
      window.alert(error.message || 'Не удалось изменить статус');
      select.value = order.status;
    } finally {
      select.disabled = false;
    }
  });

  card.append(title, details, select);
  return card;
}
