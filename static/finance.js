import { actions, allowed, api, button, channels, date, dateCol, entry, field, fieldGrid, h, label,
  link, money, moneyCol, number, numberCol, optionsOf, pad, panel, paymentName, query, rows, show, split, stack,
  statusCol, table, tabs, today } from './ui.js';

const amount = { type: 'number', min: '.01', step: '.01', required: true };
const paymentDate = (name = 'paid_at', title = 'Gerçekleşme tarihi') => field(name, title, { type: 'date', value: today() });
const financeWrite = () => allowed('finance.write');
const financePath = '/kasa-ve-finans';
const sourceLinks = {
  sale: ['/hizli-satis', 'sale', 'sales.read'], inspection: ['/hizli-satis', 'inspection', 'returns.write'],
  purchase_order: ['/urunler-ve-stok', 'order_id', 'purchase.read'], goods_receipt: ['/urunler-ve-stok', 'receipt', 'inventory.read'],
  shipment: ['/urunler-ve-stok', 'shipment', 'inventory.read'], stock_count: ['/urunler-ve-stok', 'count', 'inventory.read'],
  document: [financePath, 'document', 'documents.read'], supplier_invoice: ['/urunler-ve-stok', 'invoice', 'purchase.read'],
  expense: [financePath, 'expense', 'finance.read'], income: [financePath, 'income', 'finance.read'],
  product: ['/urunler-ve-stok', 'product', 'products.read'],
};
function sourceLink(kind, id, text = 'Bağlı Kaydı Aç') {
  const target = sourceLinks[kind];
  return id && target && allowed(target[2]) && link(text, `${target[0]}?${target[1]}=${encodeURIComponent(id)}`);
}

const summaryKeys = [
  ['Net satış cirosu', 'sales_revenue'], ['Brüt kâr', 'gross_profit'],
  ['İşletme giderleri', 'operating_expenses'], ['Net kâr', 'net_profit'],
];
function metrics(summary, keys = summaryKeys) {
  return h('div', { class: 'metrics' }, keys.map(([title, key]) => h('div', { class: 'panel metric' }, h('small', {}, title), h('strong', {}, money(summary[key])))));
}

const channelTable = (records) => table([
  ['Kanal', (item) => item.name ?? paymentName(item.payment_channel)], moneyCol('Giriş', 'incoming'),
  moneyCol('Çıkış', 'outgoing'), moneyCol('Net', 'net'),
], rows(records));

const flowStatus = (item) => actions(h('span', { class: 'badge' }, label(item.plan_status ?? item.status)),
  item.overdue && h('span', { class: 'badge' }, 'Gecikti'));

function settle(path, item, refresh) {
  entry(item.flow_type === 'collection' || item.balance_type === 'receivable' ? 'Tahsilat Kaydet' : 'Ödeme Kaydet', [fieldGrid(
    field('amount', 'Tutar', { ...amount, value: item.open_amount, max: item.open_amount }),
    field('channel', 'Kanal', { options: channels, required: true }), paymentDate(),
    field('external_reference', 'Banka / POS referansı', { maxlength: 120 }),
  )], path, refresh);
}

function financeEntry(data, refresh, kind = 'expense', plan) {
  const isExpense = kind === 'expense';
  const title = isExpense ? 'Gider' : 'Gelir';
  const formFields = fieldGrid(
    field('description', 'Açıklama', { required: true, maxlength: 300, value: plan?.description }),
    field('category_id', 'Kategori', { required: isExpense, options: optionsOf(isExpense ? data.expense_categories : data.income_categories, 'id', 'name') }),
    field('counterparty_id', isExpense ? 'Tedarikçi' : 'Müşteri', { options: optionsOf(isExpense ? data.suppliers : data.customers, 'id', 'name'),
      value: isExpense ? plan?.supplier_id : plan?.customer_id }),
    field('document_number', 'Belge numarası'), paymentDate('document_date', 'Belge tarihi'), paymentDate('period_date', 'Ait olduğu dönem'),
    field('amount', 'Belge tutarı', { ...amount, value: plan?.amount }),
    field('mode', 'Gerçekleşme', { options: [['now', isExpense ? 'Şimdi ödendi' : 'Şimdi tahsil edildi'], ['deferred', 'Vadeli']], value: plan ? 'deferred' : 'now', required: true }),
    field('due_date', 'Vade tarihi', { type: 'date', value: plan?.due_date }), field('channel', 'Gerçekleşen kanal', { options: channels }), paymentDate(),
    field('external_reference', 'Banka / POS referansı'), isExpense ? field('is_operating', 'İşletme gideri', { type: 'checkbox', value: true }) :
      field('income_type', 'Gelir türü', { options: [['other', 'Satış dışı gelir'], ['external', 'Harici / toptan gelir']], value: 'other' }),
  );
  const mode = formFields.querySelector('[name=mode]');
  const toggle = () => {
    for (const name of ['channel', 'paid_at', 'external_reference']) formFields.querySelector(`[name=${name}]`).closest('label').hidden = mode.value !== 'now';
    formFields.querySelector('[name=channel]').required = mode.value === 'now';
    formFields.querySelector('[name=due_date]').required = mode.value === 'deferred';
    formFields.querySelector('[name=counterparty_id]').required = mode.value === 'deferred';
  };
  mode.addEventListener('change', toggle);
  toggle();
  entry(`${title} Kaydı`, [formFields], '/api/finance/entries', refresh,
    { transform: (values) => ({ ...values, type: kind, plan_id: plan?.planned_cashflow_id ?? plan?.event_id }) });
}

const documentTypes = [['invoice', 'Fatura'], ['delivery_note', 'İrsaliye'], ['receipt', 'Makbuz'], ['payment_proof', 'Dekont'], ['other', 'Diğer']];
const documentStates = [['missing', 'Eksik evrak'], ['ready', 'Hazır'], ['delivered', 'Teslim edildi']];
const documentName = (key) => documentTypes.find(([code]) => code === key)?.[1] || key;
function documentEntry(data, refresh, item = {}) {
  const id = item.document_id;
  const options = [...optionsOf(data.customers, 'id', 'name').map(([id, title]) => [`customer:${id}`, `Müşteri · ${title}`]),
    ...optionsOf(data.suppliers, 'id', 'name').map(([id, title]) => [`supplier:${id}`, `Tedarikçi · ${title}`])];
  entry(id ? 'Evrakı Düzenle' : 'Yeni Evrak', [fieldGrid(
    field('document_type', 'Tür', { options: documentTypes, value: item.document_type, required: true }),
    field('document_number', 'Belge numarası', { value: item.document_number }),
    field('document_date', 'Belge tarihi', { type: 'date', value: item.document_date }),
    field('period_date', 'Ait olduğu dönem', { type: 'date', value: item.period_date }),
    field('party', 'Cari', { options, value: item.counterparty_id ? `${item.counterparty_type}:${item.counterparty_id}` : undefined }),
    field('reference_type', 'Bağlı işlem türü', { options: Object.keys(sourceLinks).map((kind) => [kind, label(kind)]), value: item.reference_type }),
    field('reference_id', 'Bağlı kayıt numarası', { type: 'number', min: 1, value: item.reference_id }),
    field('delivery_status', 'Evrak durumu', { options: documentStates, value: item.delivery_status ?? 'missing', required: true }),
    field('delivery_due_date', 'Teslim vadesi', { type: 'date', value: item.delivery_due_date }),
    field('received_by', 'Teslim alan', { value: item.received_by }),
    field('delivered_at', 'Teslim tarihi', { type: 'date', value: item.delivered_at?.slice(0, 10) }),
  )], id ? `/api/finance/documents/${id}` : '/api/finance/documents', refresh, {
    method: id ? 'PATCH' : 'POST', transform: ({ party, ...value }) => {
      const [counterparty_type, counterparty_id] = (party || '').split(':');
      return { ...value, counterparty_type: counterparty_type || null, counterparty_id: counterparty_id || null,
        reference_type: value.reference_type || null, reference_id: value.reference_id || null };
    },
  });
}

const documentColumns = [['Tür', (item) => documentName(item.document_type)], ['Numara', 'document_number'],
  dateCol('Belge tarihi', 'document_date'), dateCol('Dönem', 'period_date'), ['Cari', 'counterparty_name'],
  dateCol('Teslim vadesi', 'delivery_due_date'), statusCol('Durum', 'delivery_status'), dateCol('Teslim', 'delivered_at'), ['Teslim alan', 'received_by']];
const obligationColumns = [['Cari', 'counterparty_name'], ['Tür', (item) => label(item.balance_type)], dateCol('Vade', 'due_date'),
  moneyCol('Belge tutarı', 'original_amount'), moneyCol('Gerçekleşen', 'settled_amount'), moneyCol('Düzeltme', 'adjusted_amount'),
  moneyCol('Açık bakiye', 'open_amount'), ['Durum', flowStatus]];
const movementColumns = [dateCol('Tarih', 'movement_at'), ['Kanal', (item) => paymentName(item.payment_channel)],
  ['Yön', (item) => label(item.direction)], moneyCol('Tutar', 'amount'), ['Açıklama', 'description'], ['Referans', 'external_reference']];

function reversal(title, path, refresh) {
  entry(title, [fieldGrid(field('reason', 'Gerekçe', { required: true, maxlength: 500 }),
    field('refunded', 'Para karşı hareketi haricen gerçekleşti', { type: 'checkbox' }), paymentDate(), field('external_reference', 'Referans'))],
  path, refresh, { submit: 'Ters Kaydı Oluştur' });
}

export async function registerPanel() {
  const result = await api('/api/finance/register');
  const active = result.register ?? result;
  const refresh = async () => view.replaceWith(await registerPanel());
  const view = panel('Fiziksel Kasa', pad(stack(active.register_session_id ? h('div', { class: 'grid' },
    h('span', {}, active.closed_at ? 'Kasa kapalı' : 'Kasa açık'), h('span', {}, `Açılış ${money(active.opening_cash)}`),
    h('span', {}, `Beklenen ${money(active.expected_cash)}`), active.closed_at && h('span', {}, `Sayım ${money(active.counted_cash)} · Fark ${money(active.difference)}`)) : h('p', {}, 'Kasa açılışı yapılmadı.'))),
  allowed('register.write') && (!active.register_session_id || active.closed_at) && button('Kasa Aç', () => entry('Kasa Açılışı', [
    field('opening_cash', 'Açılış nakdi', { ...amount, min: 0 }),
  ], '/api/finance/register/open', refresh), true), allowed('register.write') && active.register_session_id && !active.closed_at &&
    button('Kasa Kapat', () => entry('Kasa Kapanışı', [fieldGrid(field('counted_cash', 'Sayım tutarı', { ...amount, min: 0 }),
      field('note', 'Açıklama', { maxlength: 500 }))], '/api/finance/register/close', refresh), true));
  return view;
}

async function statement(kind, item) {
  const data = await api(`/api/finance/counterparties/${kind}/${item.id}/statement`);
  show(item.name, stack(h('p', {}, [item.phone, item.email].filter(Boolean).join(' · ')), panel('Belge Bazlı Cari Ekstre',
    table([...obligationColumns, ['', (record) => sourceLink(record.source_type, record.source_id)]], rows(data.obligations ?? data.statement, 'obligations'))),
  panel('Cari Evrakları', table([...documentColumns.slice(0, 4), statusCol('Durum', 'delivery_status'),
    ['', (record) => sourceLink('document', record.document_id)]], rows(data.documents)))));
}

function planActions(item, refresh, financeData) {
  const planId = item.planned_cashflow_id ?? item.event_id;
  if (!financeWrite() || !planId || !['waiting', 'partial'].includes(item.status)) return null;
  if (item.financial_obligation_id && Number(item.open_amount) > 0) {
    return button(item.flow_type === 'collection' ? 'Tahsil Et' : 'Öde', () => settle(`/api/finance/plans/${planId}/settle`, item, refresh));
  }
  if (item.event_type !== 'plan' || item.flow_type === 'task') return null;
  return button('Kesinleşmiş Belge Oluştur', async () => {
    const data = financeData || await api('/api/finance');
    financeEntry(data, refresh, item.flow_type === 'collection' ? 'income' : 'expense', item);
  });
}

function movementView(data, refresh) {
  return stack(panel('Hesaplar', table([['Hesap', 'name'], moneyCol('Kaydedilen hareketlerin bakiyesi', 'balance')], data.accounts),
  financeWrite() && button('Hesaplar Arası Aktar', () =>
    entry('Hesaplar Arası Transfer', [fieldGrid(field('from_channel', 'Kaynak hesap', { options: channels, required: true }),
      field('to_channel', 'Hedef hesap', { options: channels, value: 'bank_transfer', required: true }),
      field('amount', 'Tutar', amount), field('commission', 'POS komisyonu', { ...amount, min: 0, required: false }), paymentDate(),
      field('external_reference', 'Referans'))], '/api/finance/transfers', refresh))),
  panel('Seçilen Tarihlerde Ödeme Kanalları', channelTable(data.channels)), panel('Kasa, Banka ve POS Hareketleri', table(movementColumns, data.movements)),
  panel('Ödeme ve Tahsilatlar', table([
    dateCol('Tarih', 'settlement_date'), ['Kanal', (item) => paymentName(item.payment_channel)], moneyCol('Tutar', 'amount'), ['Referans', 'external_reference'],
    ['', (item) => allowed('cancel') && !item.reversed && button('Ters Kayıt', () => reversal('Ödeme / Tahsilat İptali', `/api/finance/settlements/${item.financial_settlement_id}/reverse`, refresh))],
  ], data.settlements)));
}

async function profitPanel(range) {
  const result = await api(`/api/reports?${range}`);
  const items = rows(result.products);
  const gain = items.reduce((sum, item) => sum + Math.max(0, Number(item.gross_profit)), 0);
  const loss = items.reduce((sum, item) => sum + Math.min(0, Number(item.gross_profit)), 0);
  return stack(
    h('p', {}, 'Gelir, bu tarihlerde satılan ürünlerden gelir. Maliyet, ürün kartındaki alış maliyetinin satış anındaki halidir.'),
    metrics(result.summary, [['Satış geliri', 'sales_revenue'], ['Satılan malın maliyeti', 'cost'], ['Ürün sonucu', 'gross_profit'], ['İşletme gideri', 'operating_expenses'], ['Net', 'period_result']]),
    panel('Ürün ürün kâr ve zarar', pad(stack(table([
      ['Ürün', 'name'], numberCol('Satılan', 'quantity'), moneyCol('Gelir', 'sales_revenue'), moneyCol('Maliyet', 'cost'),
      ['Sonuç', (item) => {
        const value = Number(item.gross_profit);
        if (!value) return 'Başabaş';
        return `${value > 0 ? 'Kâr' : 'Zarar'} ${money(Math.abs(value))}`;
      }, 'num'],
    ], items, 'Bu dönemde satış yok. Kâr, satılan üründen hesaplanır.'),
    h('p', {}, `Ayrı ayrı kâr ${money(gain)}, zarar ${money(Math.abs(loss))}. Ürünlerin toplam sonucu ${money(gain + loss)}. Gider düşünce net ${money(result.summary.period_result)}.`)))),
  );
}

function entryView(data, refresh) {
  const columns = [['Belge', 'document_number'], ['Kategori', 'category_name'], ['Açıklama', 'description'],
    dateCol('Belge tarihi', 'document_date'), dateCol('Dönem', 'period_date'), dateCol('Vade', 'due_date'), moneyCol('Tutar', 'amount'), statusCol('Durum')];
  const transaction = (kind, items) => table([...columns, ['', (item) => allowed('cancel') && item.status === 'posted' &&
    button('Ters Kayıt', () => reversal('Belge İptali', `/api/finance/entries/${kind}/${item[`${kind}_id`]}/reverse`, refresh))]], items);
  return stack(panel('İşletme Giderleri', transaction('expense', data.expenses), financeWrite() && button('Gider Kaydet', () => financeEntry(data, refresh), true)),
    panel('Satış Dışı Gelirler', transaction('income', data.incomes), financeWrite() && button('Gelir Kaydet', () => financeEntry(data, refresh, 'income'), true)));
}

function contactsView(data, refresh) {
  const showParty = (kind, records) => table([
    ['Ad', 'name'], ['Telefon', 'phone'], ['E-posta', 'email'], ['', (item) => button('Ekstre', () => statement(kind, item))],
  ], records);
  const create = (kind) => entry(kind === 'supplier' ? 'Yeni Tedarikçi' : 'Yeni Müşteri', [fieldGrid(
    field('name', 'Adı', { required: true }), field('phone', 'Telefon'), field('email', 'E-posta', { type: 'email' }),
    kind === 'supplier' && field('tax_number', 'Vergi numarası'),
  )], '/api/finance/counterparties', refresh, { transform: (payload) => ({ ...payload, type: kind }) });
  return stack(panel('Borç ve Alacaklar', table([...obligationColumns, ['', (item) => actions(sourceLink(item.source_type, item.source_id),
    financeWrite() && Number(item.open_amount) > 0 && button(item.balance_type === 'payable' ? 'Öde' : 'Tahsil Et', () =>
      settle(`/api/finance/obligations/${item.financial_obligation_id}/settle`, item, refresh))) ]], data.obligations)),
  panel('Bekleyen Ödemeler ve Tahsilatlar', eventTable(data.plans, refresh, data)),
  split(panel('Müşteriler', showParty('customer', data.customers), button('Müşteri Ekle', () => create('customer'))),
    panel('Tedarikçiler', showParty('supplier', data.suppliers), button('Tedarikçi Ekle', () => create('supplier')))));
}

async function reportView(range) {
  const result = await api(`/api/reports?${range}`);
  const columns = [['Ad', 'name'], numberCol('Adet', 'quantity'), moneyCol('Net ciro', 'sales_revenue'), moneyCol('Maliyet', 'cost'), moneyCol('Brüt kâr', 'gross_profit')];
  return stack(metrics(result.summary), metrics(result.summary, [['Satış dışı gelir', 'other_income'], ['Diğer giderler', 'other_expenses'], ['Dönem sonucu', 'period_result']]),
    split(panel('Ödeme Kanalları', channelTable(result.channels)), panel('Gider Dağılımı', table([['Kategori', 'name'], moneyCol('Tutar', 'amount')], result.expense_distribution))),
    panel('Kategori Kârlılığı', table(columns, result.categories)), split(panel('Ürün Kârlılığı', table(columns, result.products)),
      panel('En Çok Satanlar', table(columns, result.best_sellers))),
    panel('Gecikmiş Borç ve Alacaklar', table(obligationColumns, result.overdue)),
    panel('Dönemin Ödeme ve Tahsilatları', table(movementColumns, result.movements)),
    panel('Eksik Evrak', table(documentColumns.slice(0, 4), rows(result.missing_documents))),
    actions(button('Muhasebe Özetini Yazdır', () => print())));
}

export async function financeScreen() {
  const current = today();
  const dates = {
    start: query.get('start') || `${current.slice(0, 7)}-01`, end: query.get('end') || current,
  };
  const target = h('div');
  let tab = query.has('document') ? 'Evrak' : query.has('expense') || query.has('income') ? 'Gelir ve Gider' : 'Kâr ve Zarar';
  let linkedDocument = query.get('document');
  const refresh = async () => {
    const range = new URLSearchParams(dates);
    const data = await api(`/api/finance?${range}`);
    const remember = (name, load) => [name, () => { tab = name; return load(); }];
    const sections = [];
    if (allowed('finance.report')) sections.push(remember('Kâr ve Zarar', () => profitPanel(range)));
    sections.push(remember('Kasa Hareketleri', () => movementView(data, refresh)), remember('Gelir ve Gider', () => entryView(data, refresh)),
      remember('Cariler ve Vadeler', () => contactsView(data, refresh)), remember('Kasa Açılış / Kapanış', registerPanel));
    if (allowed('documents.read')) sections.push(remember('Evrak', () => panel('Evrak Takibi', table([
      ...documentColumns, ['', (item) => actions(sourceLink(item.reference_type, item.reference_id),
        allowed('documents.write') && button('Düzenle', () => documentEntry(data, refresh, item)))],
    ], data.documents), allowed('documents.write') && button('Yeni Evrak', () => documentEntry(data, refresh), true))));
    if (allowed('finance.report')) sections.push(remember('Dönem Raporları', () => reportView(range)));
    target.replaceChildren(tabs(sections, tab));
    if (linkedDocument && allowed('documents.read')) {
      const id = linkedDocument;
      linkedDocument = null;
      const selected = data.documents.find((item) => String(item.document_id) === id) || await api(`/api/finance/documents/${encodeURIComponent(id)}`);
      if (allowed('documents.write')) documentEntry(data, refresh, selected);
      else show('Evrak', table(documentColumns, [selected]));
    }
  };
  const from = field('start', 'Başlangıç', { type: 'date', value: dates.start, required: true });
  const to = field('end', 'Bitiş', { type: 'date', value: dates.end, required: true });
  await refresh();
  const applyDates = (start, end) => {
    dates.start = start;
    dates.end = end;
    from.querySelector('input').value = start;
    to.querySelector('input').value = end;
    return refresh();
  };
  return stack(panel(null, pad(h('div', { class: 'toolbar' }, from, to,
    button('Gün sonu', () => applyDates(current, current)),
    button('Ay sonu', () => applyDates(`${current.slice(0, 7)}-01`, current)),
    button('Tarihleri Uygula', () => applyDates(from.querySelector('input').value, to.querySelector('input').value))))), target);
}

const tasks = [['check', 'Çek / senet'], ['purchase_order', 'Sipariş / mal kabul'], ['shipment', 'Sevkiyat'],
  ['document', 'Evrak teslimi'], ['stock_count', 'Sayım'], ['display', 'Vitrin görevi'], ['other', 'Diğer']];

function eventTable(events, refresh, financeData) {
  return table([[ 'Kayıt', (item) => item.description ?? item.title ], ['Tür', (item) => label(item.task_type ?? item.flow_type)],
    dateCol('Tarih', 'due_date'), ['Cari', 'counterparty_name'], ['Sorumlu', 'assignee'],
    ...(allowed('finance.read') ? [moneyCol('Açık / planlanan tutar', (item) => item.open_amount ?? item.amount)] : []),
    ['Durum', flowStatus], ['', (item) => actions(sourceLink(item.source_type, item.source_id), planActions(item, refresh, financeData),
      allowed('calendar.write') && item.event_type === 'plan' && item.flow_type === 'task' && item.status === 'waiting' &&
      button('Tamamlandı', () => entry('Görevi Tamamla', [], `/api/calendar/plans/${item.event_id}/complete`, refresh, { submit: 'Tamamla' })))],
  ], rows(events));
}

function schedule(data, refresh, recurring = false, rule = {}) {
  const id = rule.recurrence_rule_id;
  const flowTypes = [...(financeWrite() ? [['payment', 'Ödeme'], ['collection', 'Tahsilat']] : []),
    ...(!recurring ? [['task', 'Operasyon görevi']] : [])];
  entry(recurring ? id ? 'Aylık Tekrarı Düzenle' : 'Aylık Tekrar Oluştur' : 'Yeni Plan', [fieldGrid(
    field('type', 'Plan türü', { options: flowTypes, value: rule.flow_type, required: true }),
    !recurring && field('task_type', 'Görev türü', { options: tasks, value: rule.task_type }),
    field('description', 'Açıklama', { value: rule.description, required: true, maxlength: 300 }),
    !recurring && field('due_date', 'Vade / görev günü', { type: 'date', value: data.selected, required: true }),
    recurring && field('due_day', 'Ayın günü (1–31)', { type: 'number', min: 1, max: 31, value: rule.due_day ?? 1, required: true }),
    recurring && field('start_date', 'Başlangıç', { type: 'date', value: rule.start_date ?? today(), required: true }),
    recurring && field('end_date', 'Bitiş', { type: 'date', value: rule.end_date }),
    financeWrite() && field('amount', 'Planlanan tutar', { ...amount, min: 0, value: rule.amount, required: false }),
    field('assigned_to', 'Sorumlu', { options: optionsOf(data.assignees, 'user_id', 'display_name'), value: rule.assigned_to }),
    field('customer_id', 'Müşteri', { options: optionsOf(data.customers || [], 'id', 'name'), value: rule.customer_id }),
    field('supplier_id', 'Tedarikçi', { options: optionsOf(data.suppliers || [], 'id', 'name'), value: rule.supplier_id }),
    !recurring && field('source_type', 'Bağlı işlem türü', { options: Object.keys(sourceLinks).map((kind) => [kind, label(kind)]) }),
    !recurring && field('source_id', 'Bağlı kayıt numarası', { type: 'number', min: 1 }),
  )], recurring ? `/api/calendar/recurrences${id ? `/${id}` : ''}` : '/api/calendar/plans', refresh, {
    method: id ? 'PATCH' : 'POST', transform: (payload) => ({ ...payload,
      task_type: payload.type === 'task' ? payload.task_type : undefined,
      ...(id ? { end_date: payload.end_date ?? null, amount: payload.amount ?? null, assigned_to: payload.assigned_to ?? null,
        customer_id: payload.customer_id ?? null, supplier_id: payload.supplier_id ?? null } : {}),
    }),
  });
}

export async function calendarScreen() {
  let month = query.get('month') || today().slice(0, 7);
  let selected = query.get('selected') || (month === today().slice(0, 7) ? today() : `${month}-01`);
  const target = h('div');
  const fetchCalendar = async () => {
    const data = await api(`/api/calendar?${new URLSearchParams({ month, selected })}`);
    const [year, monthNumber] = month.split('-').map(Number);
    const first = new Date(year, monthNumber - 1, 1);
    const last = new Date(year, monthNumber, 0).getDate();
    const count = new Map();
    for (const item of data.events) count.set(item.due_date, (count.get(item.due_date) || 0) + 1);
    const move = (change) => {
      const shifted = new Date(year, monthNumber - 1 + change, 1);
      month = `${shifted.getFullYear()}-${String(shifted.getMonth() + 1).padStart(2, '0')}`;
      selected = `${month}-01`;
      return fetchCalendar();
    };
    const weekdays = ['Pzt', 'Sal', 'Çar', 'Per', 'Cum', 'Cmt', 'Paz'];
    const calendar = h('div', { class: 'calendar' }, weekdays.map((name) => h('span', { class: 'weekday' }, name)),
      Array.from({ length: (first.getDay() + 6) % 7 }, () => h('span')),
      Array.from({ length: last }, (_, index) => {
        const day = `${month}-${String(index + 1).padStart(2, '0')}`;
        return button(String(index + 1) + (count.has(day) ? ` · ${count.get(day)}` : ''), () => { selected = day; return fetchCalendar(); }, false,
          { 'aria-label': `${date(day)}${count.has(day) ? `, ${count.get(day)} kayıt` : ''}`, 'aria-current': day === selected ? 'date' : null });
      }));
    const loadPlan = async (recurring = false, rule) => {
      if (allowed('finance.read')) Object.assign(data, await api('/api/finance'));
      schedule(data, fetchCalendar, recurring, rule);
    };
    const header = new Intl.DateTimeFormat('tr-TR', { month: 'long', year: 'numeric' }).format(first);
    target.replaceChildren(stack(split(panel(header, pad(calendar), button('Önceki Ay', () => move(-1)), button('Sonraki Ay', () => move(1))),
      panel(date(selected), eventTable(data.day, fetchCalendar), allowed('calendar.write') && button('Yeni Plan', () => loadPlan(), true))),
    split(panel('Gelecek Yedi Gün', eventTable(data.upcoming, fetchCalendar)), panel('Gecikenler', eventTable(data.overdue, fetchCalendar))),
    allowed('finance.read') && panel('Aylık Tekrarlar', table([['Açıklama', 'description'], ['Tür', (rule) => label(rule.flow_type)],
      numberCol('Ayın günü', 'due_day'), moneyCol('Tutar', 'amount'), dateCol('Başlangıç', 'start_date'), dateCol('Bitiş', 'end_date'),
      ['', (rule) => financeWrite() && button('Düzenle', () => loadPlan(true, rule))]], data.recurrences),
    financeWrite() && button('Aylık Tekrar Ekle', () => loadPlan(true)), financeWrite() && button('Bu Ayı Oluştur', async () => {
      await api('/api/calendar/recurrences/generate', { month });
      await fetchCalendar();
    }))));
  };
  await fetchCalendar();
  return target;
}

export async function dashboardScreen() {
  const result = await api('/api/dashboard');
  const refresh = async () => view.replaceWith(await dashboardScreen());
  const warnings = rows(result.low_stock);
  const view = stack(result.summary && metrics(result.summary),
    allowed('finance.write') && actions(button('Gider gir', () => entry('Gider gir', [fieldGrid(
      field('description', 'Ne için', { required: true, maxlength: 300, placeholder: 'Örneğin kira' }),
      field('amount', 'Tutar (TL)', { type: 'number', min: '.01', step: '.01', required: true }),
    )], '/api/finance/entries', refresh, {
      transform: (values) => ({ ...values, type: 'expense', mode: 'now', channel: 'cash', is_operating: true }),
    }), true)),
    warnings.length && panel('Stok uyarıları', pad(stack(...warnings.map((item) => h('p', {},
      `${item.name} azalıyor. Toplam ${number(item.sellable_quantity)} kaldı, vitrinde ${number(item.display_quantity)}, depoda ${number(item.warehouse_quantity)}.`))))),
    result.summary && panel('Bugünkü Ödeme Kanalları', channelTable(result.channels)),
    split(panel('Kritik Stok', table([['Ürün', (item) => link(item.name, `/urunler-ve-stok?product=${item.product_id}`)],
      numberCol('Satılabilir', 'sellable_quantity'), numberCol('Eşik', 'critical_stock'),
      ['', (item) => allowed('purchase.write') && link('Sipariş Taslağı', `/urunler-ve-stok?product=${item.product_id}&order=1`)]], rows(result.critical_stock))),
    panel('Vitrini Tamamla', table([['Ürün', (item) => link(item.name, allowed('inventory.read') ? '/vitrin' : `/urunler-ve-stok?product=${item.product_id}`)],
      numberCol('Eksik', 'missing_quantity'), numberCol('Aktarılabilir', 'available_quantity')], rows(result.display_alerts)),
    allowed('inventory.read') && link('Vitrini Aç', '/vitrin'))),
    allowed('calendar.read') && split(panel('Gelecek Yedi Gün', eventTable(result.upcoming, refresh), link('Takvimi Aç', '/takvim')),
      panel('Gecikenler', eventTable(result.overdue, refresh))));
  return view;
}
