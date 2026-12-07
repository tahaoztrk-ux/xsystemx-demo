export const workspace = document.querySelector('#workspace');
export const content = document.querySelector('#screen-content');
export const pageActions = document.querySelector('#page-actions');
export const query = new URLSearchParams(location.search);
const permissions = new Set(JSON.parse(workspace.dataset.permissions));
const csrf = document.querySelector('meta[name=csrf-token]').content;
export const demo = document.querySelector('meta[name=erp-demo]')?.content === '1';
export const demoLock = document.querySelector('meta[name=erp-demo-lock]')?.content === '1';
const status = document.querySelector('#status');
const detail = document.querySelector('#detail');
const notice = document.querySelector('#notice');
const pending = new Map();
const lira = new Intl.NumberFormat('tr-TR', { style: 'currency', currency: 'TRY' });
const units = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 4 });
const clock = new Intl.DateTimeFormat('tr-TR', { dateStyle: 'medium', timeZone: 'Europe/Istanbul' });
export const money = (value) => value == null ? '—' : lira.format(Number(value));
export const number = (value) => value == null ? '—' : units.format(Number(value));
export const allowed = (permission) => permissions.has('*') || permissions.has(permission);
export const rows = (value, ...keys) => {
  if (Array.isArray(value)) return value;
  for (const key of [...keys, 'items', 'rows']) if (Array.isArray(value?.[key])) return value[key];
  return [];
};
export const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Istanbul' }).format(new Date());
export const date = (value) => {
  if (!value) return '—';
  const timestamp = new Date(value.length === 10 ? `${value}T12:00:00+03:00` : value);
  return Number.isNaN(timestamp.getTime()) ? String(value) : clock.format(timestamp);
};

export function h(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
    else if (value !== null && value !== undefined && value !== false) node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat(Infinity)) if (child != null && child !== false) node.append(child);
  return node;
}

export function alertUser(message, error = false) {
  status.textContent = message;
  status.classList.toggle('error', error);
  status.hidden = !message;
}

export const button = (text, action, primary = false, attributes = {}) => h('button', {
  type: 'button', class: primary ? 'primary' : '', ...attributes, onclick: async (event) => {
    try { await action(event); }
    catch (error) { alertUser(error.message, true); }
  },
}, text);

export const link = (text, href) => h('a', { href }, text);
export const actions = (...children) => h('div', { class: 'actions' }, children);
export const stack = (...children) => h('div', { class: 'stack' }, children);
export const split = (...children) => h('div', { class: 'split' }, children);
export const panel = (title, body, ...tools) => h('section', { class: 'panel' },
  title && h('div', { class: 'panel-header' }, h('h2', {}, title), tools.some(Boolean) && actions(tools)), body);
export const pad = (...children) => h('div', { class: 'pad' }, children);
export const empty = (label = 'Gösterilecek kayıt yok.') => h('p', { class: 'empty' }, label);

function uuid() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = [...bytes].map((byte) => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export async function api(path, data, method = data === undefined ? 'GET' : 'POST') {
  const headers = { Accept: 'application/json' };
  let signature;
  if (method !== 'GET') {
    signature = `${method} ${path} ${JSON.stringify(data)}`;
    if (!pending.has(signature)) pending.set(signature, uuid());
    headers['Content-Type'] = 'application/json';
    headers['X-CSRF-Token'] = csrf;
    headers['Idempotency-Key'] = pending.get(signature);
  }
  let response;
  try {
    response = await fetch(path, { method, headers, body: data === undefined ? undefined : JSON.stringify(data) });
  } catch {
    throw new Error('Bağlantı kesildi. Aynı işlemi yeniden deneyin.');
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || 'İşlem tamamlanamadı.');
  if (signature) pending.delete(signature);
  return result;
}

export function table(columns, items, noRows) {
  if (!items.length) return empty(noRows);
  return h('div', { class: 'table-scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, columns.map(([label, , className]) => h('th', { scope: 'col', class: className }, label)))),
    h('tbody', {}, items.map((item) => h('tr', {}, columns.map(([, cell, className]) => {
      const value = typeof cell === 'function' ? cell(item) : item[cell];
      return h('td', { class: className }, value === false ? '' : value == null || value === '' ? '—' : typeof value === 'object' ? value : String(value));
    }))))));
}

export function tabs(items, selected = items[0][0]) {
  const area = h('div', { role: 'tabpanel' });
  let revision = 0;
  const bar = h('div', { class: 'tabs', role: 'tablist' });
  const select = async (name, loader) => {
    const current = ++revision;
    for (const tab of bar.children) {
      const active = tab.textContent === name;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
    }
    area.replaceChildren(empty('Yükleniyor…'));
    try {
      const view = await loader();
      if (current === revision) area.replaceChildren(view);
    } catch (error) {
      if (current === revision) area.replaceChildren(empty(error.message));
    }
  };
  for (const [name, loader] of items) bar.append(button(name, () => select(name, loader), false, { role: 'tab' }));
  bar.addEventListener('keydown', (event) => {
    const controls = Array.from(bar.children);
    const index = controls.indexOf(event.target);
    if (index < 0) return;
    const offsets = { ArrowLeft: (index + controls.length - 1) % controls.length,
      ArrowRight: (index + 1) % controls.length, Home: 0, End: controls.length - 1 };
    const next = offsets[event.key];
    if (next === undefined) return;
    event.preventDefault();
    controls[next].focus();
    controls[next].click();
  });
  const initial = items.find(([name]) => name === selected) || items[0];
  select(...initial);
  return stack(bar, area);
}

document.querySelector('#close-detail').addEventListener('click', () => detail.close());
export function show(title, body) {
  document.querySelector('#detail-title').textContent = title;
  document.querySelector('#detail-body').replaceChildren(body);
  if (!detail.open) detail.showModal();
}
export function closeDetail() { if (detail.open) detail.close(); }

export function exceldenTopluAktar() { notice.showModal(); }
export function exceleAktar(ekran) { notice.showModal(); }
document.querySelectorAll('[data-excel=export]').forEach((control) => {
  control.addEventListener('click', () => exceleAktar(workspace.dataset.screen));
});

export const channels = [['cash', 'Nakit'], ['credit_card', 'Kredi kartı'], ['debit_card', 'Banka kartı'], ['bank_transfer', 'Havale / EFT']];
export const locations = [['DISPLAY', 'Vitrin'], ['WAREHOUSE', 'Depo'], ['DEFECTIVE', 'Defolu']];
export const paymentName = (key) => channels.find(([code]) => key === code)?.[1] ?? key;
const labels = {
  draft: 'Taslak', open: 'Açık', closed: 'Kapalı', approved: 'Onaylandı', canceled: 'İptal edildi',
  cancelled: 'İptal edildi', pending: 'Bekliyor', partial: 'Kısmen gerçekleşti', partially_received: 'Kısmen teslim alındı',
  received: 'Teslim alındı', completed: 'Tamamlandı', paid: 'Ödendi', collected: 'Tahsil edildi',
  posted: 'Kesinleşti', planned: 'Planlandı', missing: 'Eksik evrak', ready: 'Hazır', delivered: 'Teslim edildi',
  outbound: 'Çıkış', inbound: 'Giriş', in: 'Giriş', out: 'Çıkış', income: 'Gelir', expense: 'Gider',
  payment: 'Ödeme', collection: 'Tahsilat', task: 'Görev', payable: 'Borç', receivable: 'Alacak',
  warehouse: 'Depo', display: 'Vitrin', defective: 'Defolu', inspection: 'Kusur incelemesi', waiting: 'Bekliyor',
  purchase_order: 'Satın alma', goods_receipt: 'Mal kabul', shipment: 'Sevkiyat', document: 'Evrak',
  sale: 'Satış', supplier_invoice: 'Alış faturası', supplier_return: 'Tedarikçi iadesi',
  reversed: 'Ters kayıtla kapatıldı', in_transit: 'Yolda',
  I: 'Giriş', O: 'Çıkış', transfer: 'Transfer', display_fill: 'Vitrin tamamlama', write_off: 'Fire',
};
export const label = (value) => labels[value] || paymentName(value) || '—';

export function hint(text) {
  const note = h('span', { class: 'hint-note', hidden: true }, text);
  return h('span', { class: 'hint-wrap' }, h('button', {
    type: 'button', class: 'hint', title: 'Bu alan ne?', 'aria-label': text,
    onclick: (event) => { event.preventDefault(); event.stopPropagation(); note.hidden = !note.hidden; },
  }, 'i'), note);
}

export function field(name, title, config = {}) {
  const { options, type = 'text', value, required = false, placeholder, min, max, step, hint: hintText, ...other } = config;
  const attributes = { name, required, placeholder, min, max, step, ...other };
  const caption = h('span', { class: 'field-title' }, title, hintText && hint(hintText));
  if (options) {
    const select = h('select', attributes, !required && h('option', { value: '' }, 'Seçiniz'),
      options.map(([id, text]) => h('option', { value: id }, text)));
    if (value != null) select.value = String(value);
    return h('label', {}, caption, select);
  }
  if (type === 'checkbox') return h('label', { class: 'check' }, h('input', { ...attributes, type, checked: value }), caption);
  if (type === 'textarea') return h('label', {}, caption, h('textarea', attributes, value || ''));
  return h('label', {}, caption, h('input', { ...attributes, type, value }));
}

export async function upload(path, file) {
  const headers = { Accept: 'application/json', 'X-CSRF-Token': csrf, 'Idempotency-Key': uuid() };
  const body = new FormData();
  body.append('image', file);
  const response = await fetch(path, { method: 'POST', headers, body });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || 'Görsel yüklenemedi.');
  return result;
}

export function values(container) {
  const payload = {};
  for (const input of container.querySelectorAll('input[name],select[name],textarea[name]')) {
    if (input.closest('[data-repeat]') !== (container.matches('[data-repeat]') ? container : null)) continue;
    if (input.type === 'checkbox') payload[input.name] = input.checked;
    else if (input.value !== '') payload[input.name] = input.value;
  }
  return payload;
}

export function repeat(name, title, lines, initial = [{}], minimum = 1) {
  const bucket = stack();
  const add = (item = {}) => {
    const row = h('div', { class: 'repeat-row', 'data-repeat': name }, h('div', { class: 'form-grid' }, lines(item)));
    row.append(actions(button('Satırı Kaldır', () => { if (bucket.children.length > minimum) row.remove(); })));
    bucket.append(row);
  };
  initial.forEach(add);
  return stack(h('h3', {}, title), bucket, actions(button('Satır Ekle', () => add())));
}

export function form(fields, onSubmit, submit = 'Kaydet') {
  const submitButton = h('button', { class: 'primary', type: 'submit' }, submit);
  const errors = h('p', { class: 'status error', role: 'alert', hidden: true });
  const element = h('form', { class: 'stack', onsubmit: async (event) => {
    event.preventDefault();
    if (submitButton.disabled) return;
    submitButton.disabled = true;
    errors.hidden = true;
    try {
      const data = values(element);
      for (const group of element.querySelectorAll('[data-repeat]')) {
        const name = group.dataset.repeat;
        (data[name] ??= []).push(values(group));
      }
      await onSubmit(data, element);
    } catch (error) {
      errors.textContent = error.message;
      errors.hidden = false;
    } finally { submitButton.disabled = false; }
  } }, fields, errors, actions(submitButton));
  return element;
}

export function entry(title, fields, path, refresh, { method = 'POST', submit = 'Kaydet', transform = (data) => data } = {}) {
  show(title, form(fields, async (data) => {
    const result = await api(path, transform(data), method);
    closeDetail();
    alertUser('İşlem kaydedildi.');
    if (refresh) await refresh(result);
  }, submit));
}

export const fieldGrid = (...fields) => h('div', { class: 'form-grid' }, fields);
export const optionsOf = (items, id, name) => items.map((item) => [item[id], typeof name === 'function' ? name(item) : item[name]]);
export const moneyCol = (title, key) => [title, (item) => money(typeof key === 'function' ? key(item) : item[key]), 'num'];
export const numberCol = (title, key) => [title, (item) => number(typeof key === 'function' ? key(item) : item[key]), 'num'];
export const dateCol = (title, key) => [title, (item) => date(typeof key === 'function' ? key(item) : item[key])];
export const statusCol = (title, key = 'status') => [title, (item) => h('span', { class: 'badge' }, label(item[key]))];
