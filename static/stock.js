import { actions, alertUser, allowed, api, button, closeDetail, dateCol, demoLock, empty, entry, exceldenTopluAktar, field, form, upload,
  fieldGrid, h, label, locations, money, moneyCol, number, numberCol, optionsOf, pageActions, pad, panel,
  query, repeat, rows, show, stack, statusCol, table, tabs, today } from './ui.js';

const sellable = locations.slice(0, 2);
const positive = { type: 'number', min: '1', step: '1', required: true };
const currency = { type: 'number', min: 0, step: '.0001' };
const dateField = (name, label, required = false) => field(name, label, { type: 'date', value: required ? today() : undefined, required });
const productOptions = (products) => optionsOf(products, 'product_id', (item) => `${item.stock_code} · ${item.name}`);
const partyOptions = (parties) => optionsOf(parties, 'supplier_id', 'name');
const get = async (endpoint) => rows(await api(`/api/${endpoint}`));
const dict = (values, key) => new Map(values.map((item) => [String(item[key]), item]));

async function movements(id, name) {
  const records = await get(`products/${id}/movements`);
  show(`${name || 'Ürün'} · Stok Hareketleri`, table([
    dateCol('Tarih', 'moved_at'), ['İşlem', (item) => label(item.movement_type)], numberCol('Adet', 'quantity'),
    ['Kaynak', 'from_location'], ['Hedef', 'to_location'], ['Personel', 'user_name'], ['Açıklama', 'description'],
    ...(allowed('costs.read') ? [moneyCol('Maliyet', 'unit_cost')] : []),
  ], records));
}

function productFields(item = {}, categories = [], intake = false) {
  return fieldGrid(field('name', 'Ürün adı', { value: item.name, required: true, maxlength: 200 }),
    field('stock_code', 'Stok kodu', { value: item.stock_code, required: true, maxlength: 60, hint: 'Listede ürünü ayırt eden kısa kod. Örneğin GOMLEK-M.' }),
    field('barcode', 'Barkod', { value: item.barcode, maxlength: 80, hint: 'Barkod okuyucunun okuduğu numara. Barkod yoksa boş kalır.' }),
    field('category_id', 'Kategori', { options: categories, value: item.category_id }),
    field('sale_price', 'KDV hariç satış fiyatı', { ...currency, value: item.sale_price, required: true, hint: 'Müşteriye yazılacak fiyatın KDV hariç hali.' }),
    allowed('costs.read') && field('purchase_cost', 'Alış maliyeti', { ...currency, value: item.purchase_cost ?? 0, hint: 'Bir adetin sana maliyeti. Kâr, satış fiyatı ile bu tutardan hesaplanır.' }),
    field('tax_rate', 'KDV oranı (%)', { ...currency, max: 100, value: item.tax_rate ?? 0 }),
    field('display_target', 'Vitrin hedefi', { ...positive, min: 0, value: item.display_target ?? 0, hint: 'Vitrinde durmasını istediğin adet. Eksik kalırsa vitrin ekranı tamamlamayı söyler.' }),
    field('critical_stock', 'Kritik eşik', { ...positive, min: 0, value: item.critical_stock ?? 0, hint: 'Satılabilir stok bu adedin altına inince uyarı çıkar. 3 yazarsan 3 ve altında uyarır.' }),
    field('notes', 'Ürüne özel not', { type: 'textarea', value: item.notes, maxlength: 1000, hint: 'Yalnız bu ürüne ait bilgi. Kumaş, beden notu, tedarikçi notu.' }),
    intake && field('warehouse_quantity', 'Depo adedi', { type: 'number', min: 0, step: 1, value: 0, hint: 'Gelen malın depoya konacak adedi.' }),
    intake && field('display_quantity', 'Vitrin adedi', { type: 'number', min: 0, step: 1, value: 0, hint: 'Gelen malın vitrine konacak adedi.' }));
}

function productPhoto(item) {
  return item.image_name ? h('img', { class: 'product-photo', src: `/static/product-images/${item.image_name}`, alt: item.name }) : empty('Görsel yok.');
}

function productSheet(item) {
  show(`${item.name} fişi`, stack(productPhoto(item), table([
    ['Bilgi', 'label'], ['Değer', 'value'],
  ], [
    { label: 'Stok kodu', value: item.stock_code },
    { label: 'Barkod', value: item.barcode },
    { label: 'Satış fiyatı', value: money(item.sale_price) },
    ...(allowed('costs.read') ? [{ label: 'Alış maliyeti', value: money(item.purchase_cost) }] : []),
    { label: 'Depo', value: number(item.warehouse_quantity) },
    { label: 'Vitrin', value: number(item.display_quantity) },
    { label: 'Not', value: item.notes },
  ])));
}

function productDialog(title, item, categories, intake, refresh) {
  const image = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp,image/gif', 'aria-label': 'Ürün görseli' });
  show(title, form([productFields(item, categories, intake), h('label', {}, 'Ürün görseli', image)], async (data) => {
    const result = await api(item.product_id ? `/api/products/${item.product_id}` : '/api/products', data);
    if (image.files[0]) await upload(`/api/products/${result.product_id || item.product_id}/image`, image.files[0]);
    closeDetail();
    alertUser('İşlem kaydedildi.');
    await refresh();
  }));
}

function receiveStock(item, refresh) {
  entry('Gelen stok', [fieldGrid(
    field('warehouse', 'Depoya', { type: 'number', min: 0, step: 1, value: 0 }),
    field('display', 'Vitrine', { type: 'number', min: 0, step: 1, value: 0 }),
  )], `/api/products/${item.product_id}/receive`, refresh, { submit: 'Stok gir' });
}

async function catalog() {
  let categories = optionsOf(await get('categories'), 'category_id', 'name');
  const list = h('div');
  const search = h('input', { type: 'search', 'aria-label': 'Ürün ara', placeholder: 'Ürün, barkod veya stok kodu' });
  const archived = h('input', { type: 'checkbox' });
  const update = async () => {
    list.replaceChildren(empty('Yükleniyor…'));
    try {
      const records = await get(`products?q=${encodeURIComponent(search.value)}&archived=${+archived.checked}`);
      list.replaceChildren(table([
        ['Ürün', 'name'], ['Kategori', 'category_name'], ['Stok kodu', 'stock_code'], ['Barkod', 'barcode'],
        moneyCol('Satış', 'sale_price'), ...(allowed('costs.read') ? [moneyCol('Ort. maliyet', 'purchase_cost'), moneyCol('Son alış', 'last_purchase_cost')] : []),
        numberCol('Depo', 'warehouse_quantity'), numberCol('Vitrin', 'display_quantity'), numberCol('Hedef', 'display_target'),
        numberCol('Defolu', 'defective_quantity'), numberCol('Toplam', 'sellable_quantity'), numberCol('Kritik eşik', 'critical_stock'),
        numberCol('Yolda', 'incoming_quantity'), ['Durum', (item) => !item.is_active ? 'Arşivde' : Number(item.sellable_quantity) <= Number(item.critical_stock) ? 'Kritik stok' : 'Etkin'],
        ['', (item) => actions(
          allowed('inventory.read') && button('Hareketler', () => movements(item.product_id, item.name)),
          button('Fiş', () => productSheet(item)),
          allowed('products.write') && button('Düzenle', () => productDialog('Ürün Kartını Düzenle', item, categories, false, update)),
          allowed('inventory.write') && item.is_active && button('Stok gir', () => receiveStock(item, update)),
          allowed('products.write') && item.is_active && button('Arşivle', () => entry('Ürünü arşivliyorum', [field('reason', 'Bu yüzden arşivliyorum', { required: true, maxlength: 500 })], `/api/products/${item.product_id}/archive`, update, { submit: 'Arşivle' })),
          allowed('products.write') && button('Sil', () => entry('Ürünü siliyorum', [field('reason', 'Bu yüzden siliyorum', { required: true, maxlength: 500 })], `/api/products/${item.product_id}/delete`, update, { submit: 'Sil' })),
          allowed('purchase.write') && item.is_active && Number(item.sellable_quantity) <= Number(item.critical_stock) &&
            button('Sipariş Taslağı', () => orderEntry(update, item.product_id)),
        )],
      ], records));
    } catch (error) { list.replaceChildren(empty(error.message)); }
  };
  search.addEventListener('keydown', (event) => { if (event.key === 'Enter') update(); });
  archived.addEventListener('change', update);
  await update();
  const id = Number(query.get('product'));
  if (id > 0 && allowed('inventory.read')) await movements(id);
  if (id > 0 && query.get('order') && allowed('purchase.write')) await orderEntry(update, id);
  return panel('Ürün Kartları', stack(pad(h('div', { class: 'toolbar' }, search, button('Ara', update),
    allowed('products.write') && h('label', { class: 'check' }, archived, 'Arşivdekileri göster'))), list),
  allowed('products.write') && button('Kategori Ekle', () => entry('Yeni Kategori', [field('name', 'Kategori adı', { required: true })], '/api/categories', async () => {
    categories = optionsOf(await get('categories'), 'category_id', 'name');
  })), allowed('products.write') && button('Yeni Ürün', () => productDialog('Yeni Ürün', {}, categories, true, update), true));
}

async function orderEntry(refresh, productId) {
  const [suppliers, products] = await Promise.all([get('suppliers'), get('products')]);
  entry('Satın Alma Siparişi', [fieldGrid(
    field('supplier_id', 'Tedarikçi', { options: partyOptions(suppliers), required: true }),
    field('order_number', 'Sipariş numarası'), dateField('order_date', 'Sipariş tarihi', true),
    dateField('expected_date', 'Beklenen teslim'), field('draft', 'Taslak oluştur', { type: 'checkbox', value: true }),
  ), repeat('lines', 'Sipariş satırları', (item) => [
    field('product_id', 'Ürün', { options: productOptions(products), value: item.product_id, required: true }),
    field('quantity', 'Adet', { ...positive, value: 1 }), field('unit_cost', 'Birim fiyat', { ...currency, required: true }),
  ], [{ product_id: productId }])], '/api/purchase-orders', refresh);
}

const reason = () => field('reason', 'Gerekçe', { required: true, maxlength: 300 });
function cancelButton(path, title, refresh) {
  return allowed('cancel') && button('İptal Et', () => entry(title, [reason()], `${path}/cancel`, refresh, { submit: 'İptali Kaydet' }));
}

async function detailRecord(path, title, columns, ...tools) {
  const data = await api(path);
  show(title, stack(actions(tools), table(columns, rows(data.lines))));
}

async function orders() {
  const results = await get('purchase-orders');
  const refresh = async () => view.replaceWith(await orders());
  const view = panel('Satın Alma Siparişleri', table([
    ['Numara', 'order_number'], ['Tedarikçi', 'supplier_name'], dateCol('Tarih', 'ordered_at'), dateCol('Teslim', 'expected_at'),
    numberCol('Sipariş adedi', 'ordered_quantity'), numberCol('Gelen', 'received_quantity'),
    numberCol('Yolda', (item) => ['open', 'partial'].includes(item.status) ? Number(item.ordered_quantity) - Number(item.received_quantity) : 0),
    statusCol('Durum'), ['', (item) => actions(button('Ayrıntı', () => detailRecord(`/api/purchase-orders/${item.purchase_order_id}`,
      item.order_number, [['Ürün', (line) => line.name ?? line.product_name], numberCol('Sipariş', 'ordered_quantity'),
        numberCol('Gelen', 'received_quantity'), numberCol('Kalan', 'open_quantity'), ...(allowed('costs.read') ? [moneyCol('Birim fiyat', 'unit_cost')] : [])],
      allowed('purchase.write') && item.status === 'draft' && button('Siparişi Aç', () => entry('Siparişi Aç', [], `/api/purchase-orders/${item.purchase_order_id}/open`, refresh, { submit: 'Aç' })),
      item.status !== 'cancelled' && cancelButton(`/api/purchase-orders/${item.purchase_order_id}`, 'Siparişi İptal Et', refresh))))],
  ], results), allowed('purchase.write') && button('Tedarikçi Ekle', () => entry('Yeni Tedarikçi', [fieldGrid(
    field('name', 'Adı', { required: true }), field('phone', 'Telefon'), field('email', 'E-posta', { type: 'email' }), field('tax_number', 'Vergi numarası'),
  )], '/api/suppliers', refresh)), allowed('purchase.write') && button('Yeni Sipariş', () => orderEntry(refresh), true));
  const selected = Number(query.get('order_id'));
  if (selected > 0) await detailRecord(`/api/purchase-orders/${selected}`, 'Satın Alma Siparişi', [['Ürün', (item) => item.name ?? item.product_name], numberCol('Sipariş', 'ordered_quantity'), numberCol('Gelen', 'received_quantity')]);
  return view;
}

async function receiptEntry(refresh) {
  const [suppliers, products, ordersList] = await Promise.all([get('suppliers'), get('products'), get('purchase-orders')]);
  const openOrders = ordersList.filter((item) => ['open', 'partial'].includes(item.status));
  const orderMap = dict(openOrders, 'purchase_order_id');
  entry('Mal Kabul', [fieldGrid(
    field('purchase_order_id', 'Bağlı sipariş', { options: optionsOf(openOrders, 'purchase_order_id', 'order_number') }),
    field('supplier_id', 'Siparişsiz mal kabul tedarikçisi', { options: partyOptions(suppliers) }),
    field('receipt_number', 'Mal kabul numarası'), dateField('receipt_date', 'Teslim tarihi', true), field('delivery_note_number', 'İrsaliye numarası'),
  ), repeat('lines', 'Teslim alınan ürünler', () => [
    field('product_id', 'Ürün', { options: productOptions(products), required: true }),
    field('quantity', 'Gelen adet', positive), field('damaged_quantity', 'Hasarlı adet', { ...positive, min: 0, value: 0 }),
    field('unit_cost', 'Birim fiyat (siparişsiz alımda zorunlu)', currency),
  ])], '/api/goods-receipts', refresh, { transform: (data) => ({ ...data, supplier_id: data.supplier_id || orderMap.get(data.purchase_order_id)?.supplier_id }) });
}

const receiptColumns = [['Ürün', (line) => line.name ?? line.product_name], numberCol('Gelen', 'received_quantity'),
  numberCol('Hasarlı', 'damaged_quantity'), ...(allowed('costs.read') ? [moneyCol('Birim fiyat', 'unit_cost')] : [])];
async function receipts() {
  const records = await get('goods-receipts');
  const refresh = async () => view.replaceWith(await receipts());
  const view = panel('Mal Kabuller', table([
    ['Numara', 'receipt_number'], ['Tedarikçi', 'supplier_name'], dateCol('Teslim', 'received_at'), ['İrsaliye', 'delivery_note_number'],
    ['Teslim Alan', (item) => item.user_name ?? item.received_by_name], statusCol('Durum'),
    ['', (item) => button('Ayrıntı', () => detailRecord(`/api/goods-receipts/${item.goods_receipt_id}`, item.receipt_number,
      receiptColumns, item.status === 'posted' && cancelButton(`/api/goods-receipts/${item.goods_receipt_id}`, 'Mal Kabulü İptal Et', refresh)))],
  ], records), allowed('inventory.write') && button('Yeni Mal Kabul', () => receiptEntry(refresh), true));
  const selected = Number(query.get('receipt'));
  if (selected > 0) await detailRecord(`/api/goods-receipts/${selected}`, 'Mal Kabul', receiptColumns);
  return view;
}

async function receiptLines() {
  const headers = (await get('goods-receipts')).filter((item) => item.status === 'posted').slice(0, 60);
  const details = await Promise.all(headers.map(async (header) => {
    const result = await api(`/api/goods-receipts/${header.goods_receipt_id}`);
    return rows(result.lines).map((line) => ({ ...line, ...header }));
  }));
  return details.flat();
}

async function invoiceEntry(refresh) {
  const [lines, suppliers] = await Promise.all([receiptLines(), get('suppliers')]);
  entry('Alış Faturası', [fieldGrid(field('supplier_id', 'Tedarikçi', { options: partyOptions(suppliers), required: true }),
    field('invoice_number', 'Fatura numarası', { required: true }), dateField('invoice_date', 'Belge tarihi', true), dateField('due_date', 'Ödeme vadesi')),
  repeat('lines', 'Eşleştirilen mal kabul satırları', () => [
    field('goods_receipt_line_id', 'Mal kabul satırı', { options: optionsOf(lines, 'goods_receipt_line_id',
      (item) => `${item.receipt_number} · ${item.name ?? item.product_name} · ${number(item.received_quantity)}`), required: true }),
    field('quantity', 'Faturalanan adet', { ...positive, required: false }), field('unit_cost', 'Fatura birim fiyatı', currency),
  ])], '/api/supplier-invoices', refresh);
}

async function returnEntry(refresh, invoice, receipts = undefined) {
  const lines = await receiptLines();
  entry('Tedarikçiye İade', [fieldGrid(
    field('goods_receipt_id', 'Asıl mal kabul', { options: optionsOf(receipts || await get('goods-receipts'), 'goods_receipt_id', 'receipt_number') }),
    reason(),
  ), repeat('lines', 'İade satırları', () => [
    field('goods_receipt_line_id', 'Asıl mal kabul satırı', { options: optionsOf(lines, 'goods_receipt_line_id',
      (item) => `${item.receipt_number} · ${item.name ?? item.product_name}`), required: true }),
    field('quantity', 'Çıkış adedi', positive), field('from_location', 'Kaynak', { options: locations, value: 'WAREHOUSE', required: true }),
  ])], '/api/supplier-returns', refresh, { transform: (data) => ({ ...data, supplier_invoice_id: invoice?.supplier_invoice_id }) });
}

async function invoices() {
  const [records, returns] = await Promise.all([get('supplier-invoices'), get('supplier-returns')]);
  const refresh = async () => view.replaceWith(await invoices());
  const invoiceDetail = (item) => detailRecord(`/api/supplier-invoices/${item.supplier_invoice_id}`, item.invoice_number,
    [['Ürün', 'name'], ['Mal kabul', 'receipt_number'], numberCol('Adet', 'quantity'), moneyCol('Birim fiyat', 'unit_cost')],
    item.status !== 'reversed' && cancelButton(`/api/supplier-invoices/${item.supplier_invoice_id}`, 'Alış Faturasını İptal Et', refresh));
  const view = stack(panel('Alış Faturaları', table([
    ['Numara', 'invoice_number'], ['Tedarikçi', 'supplier_name'], dateCol('Belge tarihi', 'invoice_date'), dateCol('Vade', 'due_date'),
    ...(allowed('costs.read') ? [moneyCol('Toplam', 'total_amount')] : []), statusCol('Durum'),
    ['', (item) => actions(button('Ayrıntı', () => invoiceDetail(item)),
    allowed('purchase.write') && button('İade Aç', () => returnEntry(refresh, item)))],
  ], records), allowed('purchase.write') && button('Fatura Eşleştir', () => invoiceEntry(refresh), true)),
  panel('Tedarikçi İadeleri', table([['Numara', 'return_number'], ['Tedarikçi', 'supplier_name'], dateCol('Tarih', 'returned_at'),
    ['Gerekçe', 'reason'], ...(allowed('costs.read') ? [moneyCol('Cari düzeltme', 'total_credit')] : []), statusCol('Durum')], returns),
  allowed('purchase.write') && button('İade Aç', () => returnEntry(refresh))));
  const selected = records.find((item) => String(item.supplier_invoice_id) === query.get('invoice'));
  if (selected) await invoiceDetail(selected);
  return view;
}

async function shipmentEntry(refresh) {
  const [users, sources] = await Promise.all([get('users/lookup'), get('shipments/sources')]);
  const options = sources.map((item) => [`${item.source_type}:${item.source_id}`, `${label(item.source_type)} · ${item.reference_number}`]);
  entry('Yeni Sevkiyat', [fieldGrid(field('source', 'Yön ve bağlı işlem', { options, required: true }),
    field('carrier', 'Taşıyıcı', { required: true }), field('tracking_number', 'Takip / irsaliye numarası', { required: true }),
    dateField('expected_date', 'Beklenen teslim'), field('responsible_user_id', 'Sorumlu', { options: optionsOf(users, 'user_id', 'display_name') }),
    field('freight_cost', 'Nakliye bedeli', currency), field('status', 'Durum', { options: [['planned', 'Planlandı'], ['in_transit', 'Yolda']], value: 'planned' }),
  )], '/api/shipments', refresh, { transform: ({ source, ...data }) => {
    const [source_type, source_id] = source.split(':');
    return { ...data, source_type, source_id, direction: ['purchase_order', 'goods_receipt'].includes(source_type) ? 'incoming' : 'outgoing' };
  } });
}

async function shipments() {
  const records = await get('shipments');
  const selected = query.get('shipment');
  const shown = selected ? records.filter((item) => String(item.shipment_id) === selected) : records;
  const refresh = async () => view.replaceWith(await shipments());
  const view = panel('Sevkiyat', table([
    ['Takip / İrsaliye', 'tracking_number'], ['Yön', (item) => item.direction === 'incoming' ? 'Giriş' : 'Çıkış'],
    ['Taşıyıcı', 'carrier'], dateCol('Beklenen', 'expected_at'), dateCol('Gerçekleşen', 'delivered_at'), ['Sorumlu', 'responsible_name'],
    ...(allowed('costs.read') ? [moneyCol('Nakliye', 'freight_cost')] : []), statusCol('Durum'),
    ['', (item) => allowed('inventory.write') && ['planned', 'in_transit'].includes(item.status) && button('Teslimi Kaydet', () =>
      entry('Sevkiyat Teslimi', [dateField('delivered_date', 'Teslim tarihi', true)], `/api/shipments/${item.shipment_id}/complete`, refresh))],
  ], shown), allowed('inventory.write') && button('Yeni Sevkiyat', () => shipmentEntry(refresh), true));
  return view;
}

async function counts() {
  const [records, products] = await Promise.all([get('stock-counts'), get('products')]);
  const refresh = async () => view.replaceWith(await counts());
  const detail = (item) => detailRecord(`/api/stock-counts/${item.stock_count_id}`, item.count_number,
    [['Ürün', (line) => line.name ?? line.product_name], numberCol('Sistem', 'system_quantity'), numberCol('Sayılan', 'counted_quantity'),
      numberCol('Fark', (line) => Number(line.counted_quantity) - Number(line.system_quantity)), ['Gerekçe', 'reason']],
    item.status === 'draft' && allowed('counts.approve') && button('Farkı Onayla', () => entry('Sayım Farkını Onayla', [],
      `/api/stock-counts/${item.stock_count_id}/approve`, refresh, { submit: 'Onayla' })),
    item.status === 'approved' && cancelButton(`/api/stock-counts/${item.stock_count_id}`, 'Sayımı İptal Et', refresh));
  const view = panel('Stok Sayımları', table([
    ['Numara', 'count_number'], ['Konum', (item) => item.location_name ?? label(item.location_code)], dateCol('Tarih', 'counted_at'),
    statusCol('Durum'), ['Onaylayan', (item) => item.approved_by_name ?? item.approver_name], ['', (item) => button('Ayrıntı', () => detail(item))],
  ], records), allowed('inventory.write') && button('Yeni Sayım', () => entry('Yeni Sayım', [field('location', 'Konum', { options: locations, required: true }),
    repeat('lines', 'Sayım satırları', () => [field('product_id', 'Ürün', { options: productOptions(products), required: true }),
      field('counted_quantity', 'Sayılan adet', { ...positive, min: 0 }), field('reason', 'Fark gerekçesi')])], '/api/stock-counts', refresh), true));
  const selected = records.find((item) => String(item.stock_count_id) === query.get('count'));
  if (selected) await detail(selected);
  return view;
}

async function stockAdjustment(kind, refresh) {
  const products = await get('products');
  const types = {
    transfer: ['Stok Transferi', '/api/stock/transfer'], defective: ['Defoluya Ayır', '/api/stock/defective'],
    fire: ['Kesin Fire', '/api/stock/write-offs'],
  };
  const [title, path] = types[kind];
  entry(title, [fieldGrid(field('product_id', 'Ürün', { options: productOptions(products), required: true }), field('quantity', 'Adet', positive),
    kind !== 'fire' && field('from_location', 'Kaynak', { options: sellable, value: 'WAREHOUSE', required: true }),
    kind === 'transfer' && field('to_location', 'Hedef', { options: sellable, value: 'DISPLAY', required: true }), reason())], path, refresh);
}

export function stockScreen() {
  pageActions.prepend(button("Excel'den Toplu Aktar", exceldenTopluAktar, false, { class: 'excel', 'data-excel': 'import' }));
  const sections = [['Ürünler', catalog]];
  if (allowed('purchase.read')) sections.push(['Satın Alma', orders]);
  if (allowed('inventory.read')) sections.push(['Mal Kabul', receipts]);
  if (allowed('purchase.read') && allowed('costs.read')) sections.push(['Faturalar ve İadeler', invoices]);
  if (allowed('inventory.read')) sections.push(['Sevkiyat', shipments], ['Stok Sayımı', counts]);
  if (allowed('inventory.write')) {
    pageActions.prepend(button('Defoluya Ayır', () => stockAdjustment('defective')));
    if (allowed('counts.approve')) pageActions.prepend(button('Kesin Fire', () => stockAdjustment('fire')));
  }
  const selected = query.has('order_id') ? 'Satın Alma' : query.has('receipt') ? 'Mal Kabul' : query.has('shipment') ? 'Sevkiyat' :
    query.has('count') ? 'Stok Sayımı' : query.has('invoice') ? 'Faturalar ve İadeler' : 'Ürünler';
  return tabs(sections, selected);
}

function dayEndSale(records, refresh) {
  const open = records.filter((item) => Number(item.display_quantity) > 0);
  const amounts = new Map();
  show('Gün sonu satış', form([
    h('p', {}, 'Bugün satılan adetleri yazın. 0 kalanlar satışa girmez. Tutar vitrin fiyatından, nakit olarak işlenir.'),
    table([
      ['Ürün', 'name'], moneyCol('Fiyat', 'sale_price'), numberCol('Vitrin', 'display_quantity'),
      ['Satılan', (item) => {
        const input = h('input', { type: 'number', min: 0, max: item.display_quantity, step: 1, value: 0, 'aria-label': `${item.name} satılan adet` });
        amounts.set(item.product_id, input);
        return input;
      }],
    ], open, 'Vitrinde satılacak ürün yok.'),
  ], async () => {
    const lines = open.filter((item) => Number(amounts.get(item.product_id).value) > 0)
      .map((item) => ({ product_id: item.product_id, quantity: amounts.get(item.product_id).value }));
    if (!lines.length) throw new Error('Satılan adet girin.');
    const result = await api('/api/sales/display-batch', { lines });
    closeDetail();
    const warning = result.warnings?.length ? ` ${result.warnings.length} üründe stok azaldı.` : '';
    alertUser(`${lines.length} ürün satıldı. ${money(result.total_amount)}.${warning}`);
    await refresh();
  }, 'Satışları kaydet'));
}

function customerReturn(records, refresh, productId) {
  show('Müşteri geri getirdi', form([fieldGrid(
    field('product_id', 'Ürün', { options: productOptions(records), value: productId, required: true }),
    field('quantity', 'Adet', { type: 'number', min: 1, step: 1, value: 1, required: true }),
    field('reason', 'Gerekçe', { value: 'Müşteri geri getirdi', maxlength: 300 }),
  )], async (data) => {
    const result = await api('/api/sales/display-return', data);
    closeDetail();
    const name = records.find((item) => String(item.product_id) === String(data.product_id))?.name || 'Ürün';
    alertUser(`${name} iade alındı. ${money(result.refund_amount)} kasadan çıktı. Vitrinde ${number(result.display_quantity)} var.`);
    await refresh();
  }, 'İadeyi kaydet'));
}

function sellDisplayed(item, refresh) {
  show('Vitrinden satış', form([fieldGrid(
    field('quantity', 'Adet', { type: 'number', min: 1, step: 1, value: 1, required: true }),
    field('discount_amount', 'İndirim (TL)', { type: 'number', min: 0, step: '.01', value: 0 }),
  )], async (data) => {
    const result = await api('/api/sales/display', { ...data, product_id: item.product_id });
    closeDetail();
    const warning = result.low_stock ? ` Stok azalıyor, toplam ${number(result.sellable_quantity)} adet kaldı.` : '';
    alertUser(`${item.name} satıldı. ${money(result.total_amount)}. Vitrinde ${number(result.display_quantity)} kaldı.${warning}`);
    await refresh();
  }, 'Satıldı'));
}

export async function displayScreen() {
  const records = await get('display');
  const choice = new Set();
  const writable = allowed('inventory.write') && !demoLock;
  const selling = allowed('sales.write') && !demoLock;
  const returning = allowed('returns.write') && !demoLock;
  const complete = async (ids) => {
    if (!ids.length) { alertUser('Aktarılabilir ürün seçin.', true); return; }
    const result = await api('/api/display/complete', { product_ids: ids });
    alertUser(`Vitrine ${number(result.quantity)} adet aktarıldı.`);
    view.replaceWith(await displayScreen());
  };
  const refresh = async () => view.replaceWith(await displayScreen());
  const view = panel('Vitrin Stoğu', stack(
    demoLock && h('p', {}, 'Demo sürümünde vitrin işlemleri kapalı. Stok ve fiyatlar görülebilir.'),
    table([
    ...(writable ? [['Seç', (item) => Number(item.available_to_transfer) > 0 && h('input', { type: 'checkbox',
      'aria-label': `${item.name} seç`, onchange: (event) => {
        if (event.target.checked) choice.add(item.product_id); else choice.delete(item.product_id);
      } })]] : []),
    ['Ürün', 'name'], ['Stok kodu', 'stock_code'], moneyCol('Fiyat', 'sale_price'), numberCol('Mevcut', 'display_quantity'), numberCol('Hedef', 'display_target'),
    numberCol('Eksik', 'missing_quantity'), numberCol('Depo', 'warehouse_quantity'), numberCol('Aktarılabilir', 'available_to_transfer'),
    ['Uyarı', (item) => Number(item.display_quantity) > 0 && Number(item.display_quantity) <= 2 ? `Vitrinde ${number(item.display_quantity)} kaldı` : false],
    ['', (item) => actions(button('Hareketler', () => movements(item.product_id, item.name)),
      selling && Number(item.display_quantity) > 0 && button('Satıldı', () => sellDisplayed(item, refresh), true),
      returning && button('İade', () => customerReturn(records, refresh, item.product_id)),
      writable && Number(item.available_to_transfer) > 0 && button('Tamamla', () => complete([item.product_id]), true))],
  ], records)), writable && button('Transfer', () => stockAdjustment('transfer', refresh)),
  writable && button('Seçilenleri Tamamla', () => complete([...choice]), true),
  selling && button('Gün sonu satış', () => dayEndSale(records, refresh), true),
  returning && button('Müşteri geri getirdi', () => customerReturn(records, refresh)));
  return view;
}
