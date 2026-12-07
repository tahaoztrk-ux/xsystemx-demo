import { actions, alertUser, allowed, api, button, channels, dateCol, empty, entry, field, fieldGrid,
  form, h, label, locations, money, moneyCol, number, numberCol, optionsOf, pad, panel, paymentName,
  query, repeat, rows, show, split, stack, statusCol, table, tabs, today } from './ui.js';
import { registerPanel } from './finance.js';

const sellable = locations.slice(0, 2);
const conditions = [['good', 'Sağlam'], ['damaged', 'Hasarlı']];
const saleLineFields = (products, initial) => [
  field('product_id', 'Ürün', { options: products, value: initial.product_id, required: true }),
  field('quantity', 'Adet', { type: 'number', min: 1, step: 1, value: initial.quantity ?? 1, required: true }),
  field('source_location', 'Stok konumu', { options: sellable, value: initial.source_location ?? 'DISPLAY', required: true }),
  field('discount_amount', 'Satır indirimi (TL)', { type: 'number', min: 0, step: '.01', value: initial.discount_amount ?? 0 }),
];
const customerOptions = async () => optionsOf(rows(await api('/api/customers/lookup'), 'customers'), 'customer_id', 'name');
const productOptions = async () => optionsOf(rows(await api('/api/products'), 'products'), 'product_id', (item) => `${item.stock_code} · ${item.name}`);
const paymentFields = (item) => [
  field('channel', 'Kanal', { options: channels, value: item.channel, required: true }),
  field('amount', 'Tutar (TL)', { type: 'number', min: '.01', step: '.01', value: item.amount, required: true }),
  field('external_reference', 'Banka / POS referansı', { maxlength: 100, value: item.external_reference }),
];
function refundFields() {
  return fieldGrid(field('reason', 'İade / işlem nedeni', { required: true, maxlength: 200 }),
    field('description', 'Açıklama', { maxlength: 500 }),
    field('channel', 'Ödeme kanalı (boşsa asıl kanal)', { options: channels }),
    allowed('refunds.override') && field('channel_reason', 'Kanal değişikliği gerekçesi', { maxlength: 200 }),
    field('external_reference', 'Banka / POS referansı', { maxlength: 100 }),
    field('payment_completed', 'İade tutarı ödendi', { type: 'checkbox' }));
}

async function pointOfSale() {
  let customers = await customerOptions();
  const cart = new Map();
  const selected = h('div');
  const hits = h('div');
  const search = h('input', { type: 'search', id: 'barcode-search', placeholder: 'Barkod veya ürün adı', autocomplete: 'off' });
  const total = h('strong', {}, money(0));
  const estimate = () => [...cart.values()].reduce((sum, entry) => sum +
    (entry.count * Number(entry.product.sale_price) - entry.discount) * (1 + Number(entry.product.tax_rate ?? 0) / 100), 0);
  const renderCart = () => {
    total.textContent = money(estimate());
    selected.replaceChildren(table([
      ['Ürün', (item) => item.product.name], moneyCol('Birim fiyat', (item) => item.product.sale_price),
      ['Adet', (item) => h('input', { 'aria-label': `${item.product.name} adedi`, type: 'number', min: 1, value: item.count,
        onchange: (event) => { item.count = Math.max(1, Number(event.target.value) || 1); total.textContent = money(estimate()); } })],
      ['Konum', (item) => {
        const select = h('select', { 'aria-label': `${item.product.name} satış konumu`, onchange: (event) => {item.location = event.target.value;} },
          sellable.map(([code, text]) => h('option', { value: code }, text)));
        select.value = item.location;
        return select;
      }],
      ['İndirim (TL)', (item) => h('input', { 'aria-label': `${item.product.name} satır indirimi`, type: 'number', min: 0, step: '.01', value: item.discount,
        onchange: (event) => { item.discount = Math.max(0, Number(event.target.value) || 0); total.textContent = money(estimate()); } })],
      ['', (item) => button('Kaldır', () => { cart.delete(item.product.product_id); renderCart(); })],
    ], [...cart.values()], 'Sepet boş.'));
  };
  const add = (product) => {
    const existing = cart.get(product.product_id);
    if (existing) existing.count += 1;
    else cart.set(product.product_id, { product, count: 1, discount: 0, location: 'DISPLAY' });
    renderCart();
    search.value = '';
    hits.replaceChildren();
    search.focus();
  };
  let searchVersion = 0;
  const lookup = async (selectFirst) => {
    const term = search.value.trim();
    const version = ++searchVersion;
    if (!term) { hits.replaceChildren(); return; }
    try {
      const results = rows(await api(`/api/products?q=${encodeURIComponent(term)}`), 'products');
      if (version !== searchVersion) return;
      if (selectFirst && results.length) add(results.find((item) => item.barcode === term) || results[0]);
      else hits.replaceChildren(table([
        ['Ürün', 'name'], ['Stok kodu', 'stock_code'], numberCol('Vitrin', 'display_quantity'),
        numberCol('Depo', 'warehouse_quantity'), moneyCol('Satış fiyatı', 'sale_price'),
        ['', (item) => button('Sepete Ekle', () => add(item))],
      ], results.slice(0, 12), 'Ürün bulunamadı.'));
    } catch (error) { if (version === searchVersion) alertUser(error.message, true); }
  };
  let timer;
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => lookup(false), 240); });
  search.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); clearTimeout(timer); lookup(true); }
  });
  const checkout = button('Satışı Tamamla', async () => {
    if (!cart.size) { alertUser('Sepete ürün ekleyin.', true); search.focus(); return; }
    const lines = [...cart.values()].map(({ product, count, location, discount }) => ({
      product_id: product.product_id, quantity: count, source_location: location, discount_amount: String(discount),
    }));
    const { total_amount: totalAmount } = await api('/api/sales/quote', { lines });
    show('Satış Ödemesi', form([
      fieldGrid(field('customer_id', 'Müşteri (vadeli satışta zorunlu)', { options: customers }),
        field('due_date', 'Vade tarihi', { type: 'date' }),
        field('sale_location', 'Satış yeri', { options: [['store', 'Mağaza'], ['other', 'Diğer']], value: 'store', required: true })),
      pad(h('strong', {}, `Ödenecek tutar ${money(totalAmount)}`)),
      repeat('payments', 'Peşin / bölünmüş ödemeler', paymentFields, Number(totalAmount) > 0 ? [{ channel: 'cash', amount: totalAmount }] : [], 0),
    ], async (data) => {
      const result = await api('/api/sales', { ...data, lines, payments: data.payments || [], expected_total: totalAmount });
      cart.clear(); renderCart();
      const warnings = rows(result.warnings).map((item) => `${item.name} azalıyor, ${number(item.sellable_quantity)} adet kaldı.`);
      alertUser(warnings.length ? `Satış kaydedildi. ${warnings.join(' ')}` : 'Satış kaydedildi.');
      await saleDetail(result.sale_id);
    }, 'Satışı Kaydet'));
  }, true);
  renderCart();
  queueMicrotask(() => search.focus());
  return stack(panel('Ürün Ara', pad(stack(h('label', { for: 'barcode-search' }, 'Barkod veya ürün adı'), search, hits))),
    split(panel('Sepet', selected), panel('Ödeme', pad(stack(h('div', { class: 'metric' }, h('small', {}, 'Tahmini toplam'), total), checkout)),
      allowed('customer.write') && button('Yeni Müşteri', () => entry('Yeni Müşteri', [fieldGrid(
        field('name', 'Adı', { required: true }), field('phone', 'Telefon'), field('email', 'E-posta', { type: 'email' }),
      )], '/api/finance/counterparties', async () => { customers = await customerOptions(); }, {
        transform: (data) => ({ ...data, type: 'customer' }),
      })))));
}

async function saleDetail(id) {
  const data = await api(`/api/sales/${id}`);
  const sale = data.sale || data;
  const lines = rows(data.lines ?? sale.lines);
  const returns = rows(data.returns ?? sale.returns);
  const payments = rows(data.payments ?? sale.payments);
  const refundPayments = rows(data.refunds ?? sale.refunds);
  const refresh = () => saleDetail(id);
  const returnOptions = optionsOf(lines.filter((item) => Number(item.returnable_quantity ?? item.remaining_quantity ?? item.quantity) > 0),
    'sale_line_id', (item) => `${item.name ?? item.product_name ?? item.stock_code} · ${number(item.returnable_quantity ?? item.remaining_quantity ?? item.quantity)} adet`);
  const lineFields = (item) => [
    field('sale_line_id', 'Asıl fiş satırı', { options: returnOptions, value: item.sale_line_id, required: true }),
    field('quantity', 'Adet', { type: 'number', min: 1, value: 1, required: true }),
    field('condition', 'Ürün durumu', { options: conditions, value: 'good', required: true }),
    field('destination_location', 'Sağlam ürün hedefi', { options: sellable, value: 'WAREHOUSE' }),
  ];
  const returnButton = button('İade Aç', () => entry('Satış İadesi', [repeat('lines', 'İade satırları', lineFields), refundFields()], `/api/sales/${id}/returns`, refresh));
  const exchangeButton = button('Değişim Aç', async () => {
    const products = await productOptions();
    entry('Ürün Değişimi', [repeat('lines', 'İade satırları', lineFields),
      repeat('new_lines', 'Yeni satış satırları', (item) => saleLineFields(products, item)), refundFields()], `/api/sales/${id}/exchange`, refresh);
  });
  const inspectionButton = button('Kusur İncelemesi', async () => {
    const users = optionsOf(rows(await api('/api/users/lookup')), 'user_id', 'display_name');
    entry('Kusur İncelemesi Aç', [fieldGrid(
      field('sale_line_id', 'Asıl fiş satırı', { options: returnOptions, required: true }),
      field('quantity', 'Adet', { type: 'number', min: 1, value: 1, required: true }),
      field('responsible_user_id', 'Sorumlu', { options: users, required: true }),
      field('due_date', 'Dönüş tarihi', { type: 'date', value: today(), required: true }),
      field('reason', 'Neden', { required: true }), field('description', 'Açıklama'),
    )], '/api/inspections', refresh);
  });
  show(`Fiş ${sale.sale_number ?? sale.receipt_number ?? id}`, stack(
    actions(button('Dahili Fişi Yazdır', () => print()),
      allowed('returns.write') && returnOptions.length > 0 && [returnButton, exchangeButton, inspectionButton],
      allowed('cancel') && button('Satışı İptal Et', () => entry('Satış İptali', [refundFields()], `/api/sales/${id}/cancel`, refresh))),
    h('section', { class: 'receipt stack' }, h('h3', {}, 'xSYSTEMx · Dahili satış fişi'),
      h('p', {}, `${sale.sale_number ?? sale.receipt_number ?? id} · ${money(sale.total_amount)}`),
      table([['Ürün', (item) => item.name ?? item.product_name], numberCol('Adet', 'quantity'),
        moneyCol('İndirim', 'discount_amount'), moneyCol('Satır tutarı', (item) => item.line_total ?? item.total_amount),
        numberCol('İade edilebilir', (item) => item.returnable_quantity ?? item.remaining_quantity)], lines),
      panel('Ödemeler', table([['Kanal', (item) => paymentName(item.payment_channel ?? item.channel)],
        moneyCol('Tutar', 'amount')], payments)),
      panel('İadeler', table([['Neden', 'reason'], moneyCol('Tutar', (item) => item.total_amount ?? item.refund_amount)], returns)),
      panel('İade Ödemeleri', table([['Kanal', (item) => paymentName(item.payment_channel)], moneyCol('Tutar', 'amount'),
        statusCol('Durum'), ['', (item) => allowed('returns.write') && item.status === 'pending' &&
          button('İadeyi Kaydet', () => entry('Gerçekleşen İade', [field('external_reference', 'Banka / POS referansı')],
            `/api/sales/refunds/${item.sale_return_payment_id}/complete`, refresh))]], refundPayments)))));
}

async function saleHistory() {
  const results = rows(await api('/api/sales'), 'sales');
  return panel('Satış Geçmişi', table([['Fiş', (item) => item.sale_number ?? item.receipt_number ?? item.sale_id],
    dateCol('Tarih', 'sold_at'), ['Müşteri', (item) => item.customer_name], moneyCol('Toplam', 'total_amount'), statusCol('Durum'),
    ['', (item) => button('Fişi Aç', () => saleDetail(item.sale_id))]], results));
}

async function inspections() {
  const all = rows(await api('/api/inspections'), 'inspections');
  const results = query.has('inspection') ? all.filter((item) => String(item.inspection_id) === query.get('inspection')) : all;
  const view = panel('Kusur İncelemeleri', table([['Ürün', (item) => item.name ?? item.product_name], numberCol('Adet', 'quantity'),
    ['Neden', 'reason'], ['Sorumlu', 'responsible_name'], dateCol('Dönüş', 'due_date'), statusCol('Durum'),
    ['', (item) => ['pending', 'open'].includes(item.status) && button('Sonuçlandır', () => entry('İnceleme Sonucu', [
      fieldGrid(field('accepted', 'İade kabul edildi', { type: 'checkbox' }), field('condition', 'Ürün durumu', { options: conditions, value: 'damaged' }),
        field('destination_location', 'Sağlam ürün hedefi', { options: sellable, value: 'WAREHOUSE' })), refundFields(),
    ], `/api/inspections/${item.inspection_id}/resolve`, async () => view.replaceWith(await inspections()))) ]], results));
  return view;
}

export async function salesScreen() {
  const sections = [['Satış Geçmişi', saleHistory]];
  if (allowed('sales.write')) sections.unshift(['Yeni Satış', pointOfSale]);
  if (allowed('returns.write')) sections.push(['Kusur İncelemeleri', inspections]);
  if (allowed('register.write')) sections.push(['Fiziksel Kasa', registerPanel]);
  if (query.get('sale')) await saleDetail(Number(query.get('sale')));
  return tabs(sections, query.get('sale') ? 'Satış Geçmişi' : query.get('inspection') ? 'Kusur İncelemeleri' : sections[0][0]);
}
