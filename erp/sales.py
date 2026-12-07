from collections import defaultdict
from uuid import uuid4

from flask import Blueprint, request

from .auth import can, require
from .common import DomainError, day, money, now_utc, payload_json, refuse_demo
from .db import transaction
from .ledger import adjust_obligation, create_obligation, lock_obligation, record_cash, settlement_payments
from .stock import (
    ZERO, SELLABLE, Stock, audit, enum, field, get_record, identifier, local_day, local_timestamp,
    mutate, number, rows, units,
)


bp = Blueprint('sales', __name__, url_prefix='/api')
CHANNELS = ('cash', 'credit_card', 'debit_card', 'bank_transfer')
PAID_SOURCE_COLUMNS = ('original_sale_payment_id', 'original_financial_settlement_id', 'original_exchange_payment_id')


def summation(lines, field_name):
    return sum((line[field_name] for line in lines), ZERO)


def get_sale(db, sale_id, lock=False):
    hint = ' WITH (UPDLOCK,HOLDLOCK)' if lock else ''
    return get_record(db.one(f'SELECT * FROM dbo.sales{hint} WHERE sale_id=?', sale_id), 'Satış')


def read_sale_lines(db, sale_id, costs=False):
    cost = ', l.unit_cost_at_sale' if costs else ''
    return db.all(f'''
        SELECT l.sale_line_id, l.product_id, p.name, p.stock_code, s.location_code AS source_location,
               l.quantity, l.unit_sale_price, l.discount_amount, l.tax_rate, l.taxable_amount, l.tax_amount,
               l.line_total, v.returned_quantity, v.refunded_amount, pending.inspection_quantity,
               l.quantity - v.returned_quantity - pending.inspection_quantity AS returnable_quantity {cost}
        FROM dbo.sale_lines l JOIN dbo.products p ON p.product_id=l.product_id
        JOIN dbo.stock_locations s ON s.location_id=l.source_location_id
        CROSS APPLY (SELECT COALESCE(SUM(r.quantity),0) AS returned_quantity,
                            COALESCE(SUM(r.refund_amount),0) AS refunded_amount
                     FROM dbo.sale_return_lines r WHERE r.sale_line_id=l.sale_line_id) v
        CROSS APPLY (SELECT COALESCE(SUM(i.quantity),0) AS inspection_quantity FROM dbo.sale_inspections i
                     WHERE i.sale_line_id=l.sale_line_id AND i.status='pending') pending
        WHERE l.sale_id=? ORDER BY l.sale_line_id
    ''', sale_id)


@bp.get('/sales')
@require('sales.read')
def sales_history():
    receipt = field(request.args.get('receipt'), 'Fiş numarası', 60, optional=True)
    with transaction() as db:
        return db.all('''
            SELECT TOP (200) s.sale_id, s.receipt_number, s.sold_at, s.total_amount, s.status,
                   s.customer_id, c.name AS customer_name, u.display_name AS seller_name, s.exchange_id
            FROM dbo.sales s LEFT JOIN dbo.customers c ON c.customer_id=s.customer_id
            JOIN dbo.users u ON u.user_id=s.created_by
            WHERE (? IS NULL OR s.receipt_number=?) ORDER BY s.sold_at DESC, s.sale_id DESC
        ''', receipt, receipt)


@bp.get('/sales/<int:sale_id>')
@require('sales.read')
def sale_detail(sale_id):
    with transaction() as db:
        sale = get_sale(db, sale_id)
        sale.pop('idempotency_key', None)
        sale['lines'] = read_sale_lines(db, sale_id, costs=can('costs.read'))
        sale['payments'] = db.all('''
            SELECT p.payment_type, p.payment_channel, p.amount, p.due_date, m.external_reference
            FROM dbo.sale_payments p LEFT JOIN dbo.cash_movements m ON m.cash_movement_id=p.cash_movement_id
            WHERE p.sale_id=? ORDER BY p.sale_payment_id
        ''', sale_id)
        sale['returns'] = db.all('''
            SELECT r.sale_return_id, r.return_number, r.returned_at, r.reason, r.description,
                   r.is_cancellation, r.exchange_id, l.sale_line_id, l.quantity, l.refund_amount, l.condition
            FROM dbo.sale_returns r JOIN dbo.sale_return_lines l ON l.sale_return_id=r.sale_return_id
            WHERE r.sale_id=? ORDER BY r.sale_return_id, l.sale_return_line_id
        ''', sale_id)
        sale['refunds'] = db.all('''
            SELECT p.sale_return_payment_id, p.sale_return_id, p.amount, p.payment_channel, p.status, p.external_reference
            FROM dbo.sale_return_payments p JOIN dbo.sale_returns r ON r.sale_return_id=p.sale_return_id
            WHERE r.sale_id=? ORDER BY p.sale_return_payment_id
        ''', sale_id)
        return sale


def sale_line_items(raw):
    return [(identifier(item.get('product_id'), 'Ürün'), item) for item in rows(raw, 'Satış satırı')]


def price_lines(stock, items):
    result = []
    reserved = defaultdict(lambda: ZERO)
    for product_id, line in items:
        product = stock.products[product_id]
        if not product['is_active']:
            raise DomainError(f'{product["name"]} arşivlenmiş.', 409)
        amount = units(line.get('quantity'))
        source = enum(line.get('source_location', 'DISPLAY'), SELLABLE, 'Satış konumu')
        reserved[product_id, source] += amount
        if stock.balance(product_id, source)[0] < reserved[product_id, source]:
            raise DomainError(f'{product["name"]} için seçilen konumda yeterli stok yok.', 409)
        price = product['sale_price']
        subtotal = money(amount * price)
        discount = money(line.get('discount_amount', 0))
        if not ZERO <= discount <= subtotal:
            raise DomainError('Satır indirimi, satırın brüt tutarını aşamaz.')
        taxable = subtotal - discount
        tax = money(taxable * product['tax_rate'] / 100)
        result.append(dict(product_id=product_id, quantity=amount, source=source, unit_price=price,
                           unit_cost=product['purchase_cost'], subtotal=subtotal, discount_amount=discount,
                           taxable_amount=taxable, tax_rate=product['tax_rate'], tax_amount=tax,
                           line_total=money(taxable + tax)))
    return result


def parse_payments(raw):
    if not isinstance(raw, list) or len(raw) > 20 or any(not isinstance(item, dict) for item in raw):
        raise DomainError('Ödeme satırlarını kontrol edin.')
    payments = []
    for entry in raw:
        channel = enum(entry.get('channel'), CHANNELS, 'Ödeme kanalı')
        amount = money(entry.get('amount'))
        if amount <= ZERO:
            raise DomainError('Ödeme tutarı sıfırdan büyük olmalıdır.')
        external_ref = field(entry.get('external_reference'), 'Ödeme referansı', 120, optional=True)
        payments.append({'channel': channel, 'amount': amount, 'external_reference': external_ref})
    return payments


def insert_sale(db, stock, lines, actor, customer_id, location, timestamp, exchange_id=None):
    receipt_number = number('FIS')
    total = money(summation(lines, 'line_total'))
    sale_id = db.scalar('''
        INSERT dbo.sales (receipt_number, customer_id, sold_at, sale_location, subtotal, discount_total,
                          tax_total, total_amount, created_by, idempotency_key, exchange_id)
        OUTPUT INSERTED.sale_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', receipt_number, customer_id, timestamp, location, money(summation(lines, 'subtotal')),
        money(summation(lines, 'discount_amount')), money(summation(lines, 'tax_amount')), total,
        actor, str(uuid4()), exchange_id)
    for line in lines:
        sale_line_id = db.scalar('''
            INSERT dbo.sale_lines (sale_id, product_id, source_location_id, quantity, unit_cost_at_sale,
                                   unit_sale_price, discount_amount, tax_rate, taxable_amount, tax_amount, line_total)
            OUTPUT INSERTED.sale_line_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', sale_id, line['product_id'], stock.locations[line['source']], line['quantity'], line['unit_cost'],
            line['unit_price'], line['discount_amount'], line['tax_rate'], line['taxable_amount'], line['tax_amount'],
            line['line_total'])
        stock.move(line['product_id'], line['quantity'], source=line['source'], kind='sale', reference_type='sale_line',
                   reference_id=sale_line_id, actor=actor, cost=line['unit_cost'], occurred_at=timestamp)
    return {'sale_id': sale_id, 'receipt_number': receipt_number, 'total_amount': total}


def collect_sale_payments(db, sale_id, timestamp, actor, payments):
    for payment in payments:
        movement = record_cash(db, channel=payment['channel'], direction='I', amount=payment['amount'],
                               occurred_at=timestamp, source_type='sale', source_id=sale_id, user_id=actor,
                               external_reference=payment['external_reference'])
        db.execute('''
            INSERT dbo.sale_payments (sale_id, cash_account_id, amount, payment_type, payment_channel, cash_movement_id)
            VALUES (?, ?, ?, 'payment', ?, ?)
        ''', sale_id, movement['cash_account_id'], payment['amount'], payment['channel'], movement['cash_movement_id'])


def open_customer_balance(db, sale, timestamp, customer_id, due_date, amount, actor, *, preserve_due_date=False):
    if not amount:
        return
    if customer_id is None or due_date is None:
        raise DomainError('Vadeli satış için müşteri ve vade tarihi zorunludur.')
    doc_date = local_day(timestamp)
    if due_date < doc_date and not preserve_due_date:
        raise DomainError('Vade tarihi, satış tarihinden önce olamaz.')
    db.execute('''
        INSERT dbo.sale_payments (sale_id, amount, due_date, payment_type) VALUES (?, ?, ?, 'receivable')
    ''', sale['sale_id'], amount, due_date)
    create_obligation(db, balance_type='receivable', counterparty_type='customer', counterparty_id=customer_id,
                      source_type='sale', source_id=sale['sale_id'], document_date=doc_date, period_date=doc_date.replace(day=1),
                      due_date=due_date, amount=amount, description=f'Vadeli satış {sale["receipt_number"]}', user_id=actor)


@bp.post('/sales/quote')
@require('sales.write')
def quote_sale():
    items = sale_line_items(payload_json().get('lines'))
    with transaction() as db:
        lines = price_lines(Stock(db, [product_id for product_id, _ in items]), items)
        return {'total_amount': money(summation(lines, 'line_total'))}


@bp.post('/sales')
@require('sales.write')
def post_sale():
    def sell(db, data, actor):
        items = sale_line_items(data.get('lines'))
        stock = Stock(db, [product_id for product_id, _ in items])
        lines = price_lines(stock, items)
        expected_total = data.get('expected_total')
        if expected_total is not None and money(expected_total) != money(summation(lines, 'line_total')):
            raise DomainError('Satış tutarı değişti. Ödeme panelini yeniden açın.', 409)
        payments = parse_payments(data.get('payments', []))
        outstanding = money(summation(lines, 'line_total') - summation(payments, 'amount'))
        if outstanding < ZERO:
            raise DomainError('Ödeme toplamı satış tutarını aşamaz.')
        customer_id = identifier(data.get('customer_id'), 'Müşteri', optional=True)
        if customer_id is not None:
            get_record(db.one('SELECT customer_id FROM dbo.customers WHERE customer_id=? AND is_active=1', customer_id), 'Müşteri')
        due_date = day(data['due_date']) if data.get('due_date') else None
        timestamp = local_timestamp(data.get('sale_date'))
        location = enum(data.get('sale_location', 'store'), ('store', 'other'), 'Satış yeri')
        result = insert_sale(db, stock, lines, actor, customer_id, location, timestamp)
        collect_sale_payments(db, result['sale_id'], timestamp, actor, payments)
        open_customer_balance(db, result, timestamp, customer_id, due_date, outstanding, actor)
        result['open_amount'] = outstanding
        result['warnings'] = stock_warnings(stock)
        return result

    return mutate('sale.create', sell)


def stock_level(stock, product_id):
    sellable = stock.sellable_quantity(product_id)
    critical = stock.products[product_id]['critical_stock']
    threshold = critical if critical > ZERO else 3
    return {
        'product_id': product_id,
        'name': stock.products[product_id]['name'],
        'sellable_quantity': sellable,
        'display_quantity': stock.balance(product_id, 'DISPLAY')[0],
        'warehouse_quantity': stock.balance(product_id, 'WAREHOUSE')[0],
        'low_stock': sellable <= threshold,
    }


def stock_warnings(stock):
    return [level for product_id in stock.products if (level := stock_level(stock, product_id))['low_stock']]


@bp.post('/sales/display')
@require('sales.write')
def sell_from_display():
    refuse_demo()

    def sell(db, data, actor):
        product_id = identifier(data.get('product_id'), 'Ürün')
        line = {
            'quantity': data.get('quantity', 1),
            'source_location': 'DISPLAY',
            'discount_amount': data.get('discount_amount', 0),
        }
        stock = Stock(db, [product_id])
        lines = price_lines(stock, [(product_id, line)])
        timestamp = now_utc()
        result = insert_sale(db, stock, lines, actor, None, 'store', timestamp)
        total = result['total_amount']
        if total > ZERO:
            collect_sale_payments(db, result['sale_id'], timestamp, actor, [{
                'channel': 'cash', 'amount': total, 'external_reference': None,
            }])
        level = stock_level(stock, product_id)
        result.update(level)
        return result

    return mutate('sale.display', sell)


@bp.post('/sales/display-batch')
@require('sales.write')
def sell_display_batch():
    refuse_demo()

    def sell(db, data, actor):
        items = []
        for product_id, line in sale_line_items(data.get('lines')):
            if units(line.get('quantity'), allow_zero=True) == ZERO:
                continue
            items.append((product_id, {**line, 'source_location': 'DISPLAY', 'discount_amount': 0}))
        if not items:
            raise DomainError('Satılan adet girin.')
        stock = Stock(db, [product_id for product_id, _ in items])
        lines = price_lines(stock, items)
        timestamp = now_utc()
        result = insert_sale(db, stock, lines, actor, None, 'store', timestamp)
        total = result['total_amount']
        if total > ZERO:
            collect_sale_payments(db, result['sale_id'], timestamp, actor, [{
                'channel': 'cash', 'amount': total, 'external_reference': None,
            }])
        result['line_count'] = len(lines)
        result['warnings'] = stock_warnings(stock)
        return result

    return mutate('sale.display_batch', sell)


@bp.post('/sales/display-return')
@require('returns.write')
def return_displayed_sale():
    refuse_demo()

    def give_back(db, data, actor):
        product_id = identifier(data.get('product_id'), 'Ürün')
        remaining = units(data.get('quantity'))
        reason = field(data.get('reason'), 'İade gerekçesi', 300, optional=True) or 'Müşteri geri getirdi'
        candidates = db.all('''
            SELECT l.sale_line_id, l.sale_id,
                   l.quantity - v.returned_quantity - pending.inspection_quantity AS returnable_quantity
            FROM dbo.sale_lines l
            JOIN dbo.sales s ON s.sale_id = l.sale_id
            CROSS APPLY (SELECT COALESCE(SUM(r.quantity), 0) AS returned_quantity
                         FROM dbo.sale_return_lines r WHERE r.sale_line_id = l.sale_line_id) v
            CROSS APPLY (SELECT COALESCE(SUM(i.quantity), 0) AS inspection_quantity FROM dbo.sale_inspections i
                         WHERE i.sale_line_id = l.sale_line_id AND i.status = 'pending') pending
            WHERE l.product_id = ? AND s.status = 'posted'
              AND l.quantity - v.returned_quantity - pending.inspection_quantity > 0
            ORDER BY s.sold_at DESC, l.sale_line_id DESC
        ''', product_id)
        available = sum((row['returnable_quantity'] for row in candidates), ZERO)
        if remaining > available:
            raise DomainError('İade adedi, bu üründen satılmış ve geri alınabilir adedi aşıyor.', 409)
        grouped = defaultdict(list)
        for row in candidates:
            if remaining <= ZERO:
                break
            take = min(remaining, row['returnable_quantity'])
            grouped[row['sale_id']].append({
                'sale_line_id': row['sale_line_id'], 'quantity': take,
                'condition': 'good', 'destination_location': 'DISPLAY',
            })
            remaining -= take
        refunds = [post_return(db, {'reason': reason, 'lines': lines, 'channel': 'cash'}, actor, sale_id)
                   for sale_id, lines in grouped.items()]
        stock = Stock(db, [product_id])
        level = stock_level(stock, product_id)
        level['refund_amount'] = money(sum((item['refund_amount'] for item in refunds), ZERO))
        level['return_count'] = len(refunds)
        return level

    return mutate('sale.display_return', give_back)


def return_options(data, source_location):
    condition = enum(data.get('condition', 'good'), ('good', 'damaged'), 'Ürün durumu')
    destination = 'DEFECTIVE' if condition == 'damaged' else (data.get('destination_location') or source_location)
    enum(destination, ('DEFECTIVE',) if condition == 'damaged' else SELLABLE, 'İade konumu')
    return condition, destination


def price_return(db, sale_id, entries, excluding_inspection=None):
    index = {line['sale_line_id']: line for line in read_sale_lines(db, sale_id, costs=True)}
    result = []
    used = set()
    for item in entries:
        line_id = identifier(item.get('sale_line_id'), 'Satış satırı')
        original = get_record(index.get(line_id), 'Özgün fiş satırı')
        if line_id in used:
            raise DomainError('Bir fiş satırını aynı iadede yalnızca bir kez kullanabilirsiniz.')
        used.add(line_id)
        amount = units(item.get('quantity'))
        available = original['returnable_quantity'] + (excluding_inspection or ZERO)
        if amount > available:
            raise DomainError('İade adedi, fiş satırının kalan uygun adedini aşıyor.', 409)
        returned = original['returned_quantity'] + amount
        full_quantity = original['quantity']
        target_refund = money(original['taxable_amount'] * returned / full_quantity) + money(original['tax_amount'] * returned / full_quantity)
        refund = target_refund - original['refunded_amount']
        refunded_tax = db.scalar('''
            SELECT COALESCE(SUM(COALESCE(refund_tax_amount, ROUND(? * quantity / ?, 2))),0)
            FROM dbo.sale_return_lines WHERE sale_line_id=?
        ''', original['tax_amount'], full_quantity, line_id)
        refund_tax = money(original['tax_amount'] * returned / full_quantity) - refunded_tax
        if not ZERO <= refund_tax <= refund:
            refund_tax = max(ZERO, min(refund, refund_tax))
        if refund < ZERO:
            raise DomainError('Özgün fişin iade tutarları birbiriyle uyuşmuyor.', 409)
        condition, destination = return_options(item, original['source_location'])
        result.append({**original, 'quantity': amount, 'refund_amount': refund, 'refund_tax_amount': refund_tax,
                       'condition': condition, 'destination': destination})
    return result


def insert_return(db, stock, sale_id, lines, timestamp, actor, reason, description, *,
                  exchange_id=None, cancellation=False, inspected=False):
    return_number = number('IAD')
    return_id = db.scalar('''
        INSERT dbo.sale_returns (return_number, sale_id, returned_at, reason, created_by, idempotency_key,
                                 exchange_id, description, is_cancellation)
        OUTPUT INSERTED.sale_return_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', return_number, sale_id, timestamp, reason, actor, str(uuid4()), exchange_id, description, int(cancellation))
    for line in lines:
        reversal_of = None
        if cancellation:
            reversal_of = db.scalar('''
                SELECT TOP (1) stock_movement_id FROM dbo.stock_movements
                WHERE reference_type='sale_line' AND reference_id=? AND movement_type='sale'
            ''', line['sale_line_id'])
        db.execute('''
            INSERT dbo.sale_return_lines (sale_return_id, sale_line_id, quantity, refund_amount, condition,
                                          destination_location_id, refund_tax_amount)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', return_id, line['sale_line_id'], line['quantity'], line['refund_amount'], line['condition'],
            stock.locations[line['destination']], line['refund_tax_amount'])
        stock.move(line['product_id'], line['quantity'], source='INSPECTION' if inspected else None,
                   target=line['destination'], kind='sale_reversal' if cancellation else 'sale_return',
                   reference_type='sale_return', reference_id=return_id, actor=actor, cost=line['unit_cost_at_sale'],
                   description=reason, occurred_at=timestamp, reversal_of=reversal_of)
    return {'sale_return_id': return_id, 'return_number': return_number, 'refund_amount': summation(lines, 'refund_amount')}


def payment_sources(db, sale, obligation):
    carried = db.all('''
        SELECT p.sale_return_payment_id AS source_id, p.payment_channel, p.amount, p.cash_account_id,
               p.cash_movement_id, 'original_exchange_payment_id' AS source_column
        FROM dbo.sale_return_payments p JOIN dbo.sale_returns r ON r.sale_return_id=p.sale_return_id
        WHERE r.exchange_id=? AND p.status='exchanged' ORDER BY p.sale_return_payment_id
    ''', sale['exchange_id']) if sale['exchange_id'] else []
    direct = db.all('''
        SELECT p.sale_payment_id AS source_id, p.payment_channel, p.amount, p.cash_account_id,
               p.cash_movement_id, 'original_sale_payment_id' AS source_column
        FROM dbo.sale_payments p WHERE p.sale_id=? AND p.payment_type='payment' AND p.cash_movement_id IS NOT NULL
        ORDER BY p.sale_payment_id
    ''', sale['sale_id'])
    settlements = []
    if obligation:
        for payment in settlement_payments(db, obligation['financial_obligation_id']):
            settlements.append({**payment, 'source_id': payment['financial_settlement_id'],
                                'source_column': 'original_financial_settlement_id'})
    return carried + direct + settlements


def available_payments(db, sale, obligation):
    sources = payment_sources(db, sale, obligation)
    reserved = db.all('''
        SELECT p.amount, p.original_sale_payment_id, p.original_financial_settlement_id, p.original_exchange_payment_id
        FROM dbo.sale_return_payments p JOIN dbo.sale_returns r ON r.sale_return_id=p.sale_return_id
        WHERE r.sale_id=? AND p.status <> 'reversed'
    ''', sale['sale_id'])
    spent = defaultdict(lambda: ZERO)
    for payment in reserved:
        for ref in PAID_SOURCE_COLUMNS:
            if payment[ref] is not None:
                spent[ref, payment[ref]] += payment['amount']
                break
        else:
            # Older refunds may have a channel but no individual payment reference.
            remaining = payment['amount']
            for source in sources:
                key = (source['source_column'], source['source_id'])
                use = min(remaining, max(ZERO, source['amount'] - spent[key]))
                spent[key] += use
                remaining -= use
                if not remaining:
                    break
    return [{**source, 'available': max(ZERO, source['amount'] - spent[source['source_column'], source['source_id']])}
            for source in sources]


def add_return_payment(db, source, return_id, amount, channel, status, actor, timestamp,
                       external_reference, justification, cancellation=False):
    account_id = db.scalar('''
        SELECT cash_account_id FROM dbo.cash_accounts WHERE payment_channel=? AND is_active=1
        ORDER BY CASE WHEN account_code=UPPER(?) THEN 0 ELSE 1 END, cash_account_id OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY
    ''', channel, channel)
    if account_id is None:
        raise DomainError('İade kanalına ait etkin hesap bulunamadı.', 409)
    movement_id = None
    if status == 'completed':
        movement = record_cash(db, channel=channel, direction='O', amount=amount, occurred_at=timestamp,
                               source_type='sale_return', source_id=return_id, user_id=actor,
                               external_reference=external_reference,
                               reversal_of=source['cash_movement_id'] if cancellation else None,
                               description=justification)
        movement_id = movement['cash_movement_id']
        account_id = movement['cash_account_id']
    refs = [source['source_id'] if source['source_column'] == col else None for col in PAID_SOURCE_COLUMNS]
    payment_id = db.scalar('''
        INSERT dbo.sale_return_payments (sale_return_id, original_sale_payment_id, original_financial_settlement_id,
                                         original_exchange_payment_id, cash_account_id, amount, payment_channel,
                                         status, cash_movement_id, external_reference, channel_override_reason,
                                         idempotency_key, created_by, created_at)
        OUTPUT INSERTED.sale_return_payment_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', return_id, *refs, account_id, amount, channel, status, movement_id,
        external_reference, justification, str(uuid4()), actor, timestamp)
    return {'sale_return_payment_id': payment_id, 'amount': amount, 'payment_channel': channel, 'status': status}


def allocate_return(db, sources, return_id, carry, payout, data, actor, timestamp, cancellation=False):
    requested_channel = data.get('channel')
    if requested_channel:
        enum(requested_channel, CHANNELS, 'İade kanalı')
    external_ref = field(data.get('external_reference'), 'Ödeme referansı', 120, optional=True)
    justification = field(data.get('channel_reason'), 'Kanal değiştirme gerekçesi', 500, optional=True)
    payment_records = []
    for source in sources:
        usable = source['available']
        moved = min(carry, usable)
        if moved:
            payment_records.append(add_return_payment(db, source, return_id, moved, source['payment_channel'],
                                                      'exchanged', actor, timestamp, None, None))
            usable -= moved
            carry -= moved
        refund = min(usable, payout)
        if refund:
            channel = requested_channel or source['payment_channel']
            override = channel != source['payment_channel']
            if override and not can('refunds.override'):
                raise DomainError('İade ödeme kanalını değiştirme yetkiniz yok.', 403)
            if override and not justification:
                raise DomainError('Ödeme kanalı değiştirilirken gerekçe zorunludur.')
            completed = data.get('payment_completed', channel == 'cash') is True
            payment_records.append(add_return_payment(db, source, return_id, refund, channel,
                'completed' if completed else 'pending', actor, timestamp, external_ref,
                justification if override else None, cancellation))
            payout -= refund
        if not carry and not payout:
            break
    if carry > ZERO or payout > ZERO:
        raise DomainError('İade tutarı, özgün satışta tahsil edilmiş kullanılabilir tutarı aşıyor.', 409)
    return payment_records


def apply_customer_offset(db, obligation, amount, return_id, actor, reason, timestamp):
    if not obligation:
        return ZERO
    offset = min(amount, obligation['open_amount'])
    if offset > ZERO:
        adjust_obligation(db, obligation['financial_obligation_id'], amount=offset, source_type='sale_return',
                          source_id=return_id, user_id=actor, reason=reason, occurred_at=timestamp)
    return offset


def post_return(db, data, actor, sale_id, *, cancellation=False, inspection=None):
    sale = get_sale(db, sale_id, lock=True)
    if sale['status'] != 'posted':
        raise DomainError('Ters kayıtla kapatılmış satışa iade yapılamaz.', 409)
    reason = field(data.get('reason'), 'İade gerekçesi', 300)
    description = field(data.get('description'), 'Açıklama', 500, optional=True)
    obligation = lock_obligation(db, 'sale', sale_id)
    if cancellation:
        originals = read_sale_lines(db, sale_id)
        if any(line['returned_quantity'] or line['inspection_quantity'] for line in originals):
            raise DomainError('Önce mevcut iadeleri veya kusur incelemelerini sonuçlandırın. Kalan adetler normal iade ile işlenebilir.', 409)
        if obligation and settlement_payments(db, obligation['financial_obligation_id']):
            raise DomainError('Tahsilatlı vadeli satışı normal iade ile kapatın.', 409)
        entries = [{'sale_line_id': line['sale_line_id'], 'quantity': line['quantity']} for line in originals]
    else:
        entries = rows(data.get('lines'), 'İade satırı')
    lines = price_return(db, sale_id, entries, inspection['quantity'] if inspection else None)
    stock = Stock(db, [line['product_id'] for line in lines], active=False)
    timestamp = now_utc()
    result = insert_return(db, stock, sale_id, lines, timestamp, actor, reason, description,
                           cancellation=cancellation, inspected=inspection is not None)
    amount = result['refund_amount']
    offset = apply_customer_offset(db, obligation, amount, result['sale_return_id'], actor, reason, timestamp)
    result['offset_amount'] = offset
    result['payments'] = allocate_return(db, available_payments(db, sale, obligation), result['sale_return_id'],
                                        ZERO, amount - offset, data, actor, timestamp, cancellation)
    if cancellation:
        db.execute("UPDATE dbo.sales SET status='reversed' WHERE sale_id=?", sale_id)
        audit(db, actor, 'reverse', 'sale', sale_id, reason)
    return result


@bp.post('/sales/<int:sale_id>/returns')
@require('returns.write')
def return_sale(sale_id):
    return mutate('sale.return', lambda db, data, actor: post_return(db, data, actor, sale_id))


@bp.post('/sales/<int:sale_id>/cancel')
@require('returns.write', 'cancel')
def cancel_sale(sale_id):
    return mutate('sale.cancel', lambda db, data, actor: post_return(db, data, actor, sale_id, cancellation=True))


@bp.post('/sales/<int:sale_id>/exchange')
@require('returns.write', 'sales.write')
def exchange_sale(sale_id):
    def exchange(db, data, actor):
        sale = get_sale(db, sale_id, lock=True)
        if sale['status'] != 'posted':
            raise DomainError('Ters kayıtla kapatılmış satıştan değişim yapılamaz.', 409)
        reason = field(data.get('reason'), 'Değişim gerekçesi', 300)
        description = field(data.get('description'), 'Açıklama', 500, optional=True)
        returns = price_return(db, sale_id, rows(data.get('lines'), 'İade satırı'))
        items = sale_line_items(data.get('new_lines'))
        stock = Stock(db, [line['product_id'] for line in returns] + [product_id for product_id, _ in items], active=False)
        lines = price_lines(stock, items)
        exchange_id = str(uuid4())
        timestamp = now_utc()
        obligation = lock_obligation(db, 'sale', sale_id)
        replacement = insert_sale(db, stock, lines, actor, sale['customer_id'], sale['sale_location'], timestamp, exchange_id)
        returned = insert_return(db, stock, sale_id, returns, timestamp, actor, reason, description, exchange_id=exchange_id)
        old = returned['refund_amount']
        new = replacement['total_amount']
        offset = apply_customer_offset(db, obligation, old, returned['sale_return_id'], actor, reason, timestamp)
        receivable_carried = min(new, offset)
        if receivable_carried:
            open_customer_balance(db, replacement, timestamp, sale['customer_id'], obligation['due_date'],
                                  receivable_carried, actor, preserve_due_date=True)
        carry = min(old - offset, new - receivable_carried)
        payout = old - offset - carry
        extra = new - receivable_carried - carry
        refunds = allocate_return(db, available_payments(db, sale, obligation), returned['sale_return_id'],
                                  carry, payout, data, actor, timestamp)
        if extra:
            collection = {'channel': data.get('channel'), 'amount': extra, 'external_reference': data.get('external_reference')}
            collect_sale_payments(db, replacement['sale_id'], timestamp, actor, parse_payments([collection]))
        return {**replacement, **returned, 'exchange_id': exchange_id,
                'paid_difference': extra, 'refunded_difference': payout, 'payments': refunds}

    return mutate('sale.exchange', exchange)


@bp.post('/sales/refunds/<int:payment_id>/complete')
@require('returns.write')
def complete_refund(payment_id):
    def complete(db, data, actor):
        payment = get_record(db.one('''
            SELECT p.*, r.is_cancellation, original.cash_movement_id AS reversed_payment_movement_id,
                   settlement.cash_movement_id AS reversed_settlement_movement_id
            FROM dbo.sale_return_payments p WITH (UPDLOCK,HOLDLOCK)
            JOIN dbo.sale_returns r ON r.sale_return_id=p.sale_return_id
            LEFT JOIN dbo.sale_payments original ON original.sale_payment_id=p.original_sale_payment_id
            LEFT JOIN dbo.financial_settlements settlement ON settlement.financial_settlement_id=p.original_financial_settlement_id
            WHERE p.sale_return_payment_id=?
        ''', payment_id), 'İade ödemesi')
        if payment['status'] == 'completed':
            return {'sale_return_payment_id': payment_id, 'status': 'completed'}
        if payment['status'] != 'pending':
            raise DomainError('Yalnızca bekleyen iade ödemesi tamamlanabilir.', 409)
        external_ref = field(data.get('external_reference'), 'Ödeme referansı', 120, optional=True) or payment['external_reference']
        reversal = None
        if payment['is_cancellation']:
            reversal = payment['reversed_payment_movement_id'] or payment['reversed_settlement_movement_id']
        timestamp = local_timestamp(data.get('payment_date'))
        movement = record_cash(db, channel=payment['payment_channel'], direction='O', amount=payment['amount'],
                               occurred_at=timestamp, source_type='sale_return', source_id=payment['sale_return_id'],
                               user_id=actor, external_reference=external_ref, reversal_of=reversal,
                               description=payment['channel_override_reason'])
        db.execute('''
            UPDATE dbo.sale_return_payments SET status='completed', cash_movement_id=?, external_reference=?
            WHERE sale_return_payment_id=?
        ''', movement['cash_movement_id'], external_ref, payment_id)
        return {'sale_return_payment_id': payment_id, 'status': 'completed'}

    return mutate('sale.refund.complete', complete)


@bp.get('/inspections')
@require('sales.read')
def inspections():
    with transaction() as db:
        return db.all('''
            SELECT TOP (200) i.inspection_id, i.sale_line_id, i.quantity, i.reason, i.description,
                   i.responsible_user_id, i.due_date, i.created_at, i.status, i.resolved_at, i.sale_return_id,
                   l.sale_id, s.receipt_number, p.name AS product_name, u.display_name AS responsible_name
            FROM dbo.sale_inspections i
            JOIN dbo.sale_lines l ON l.sale_line_id=i.sale_line_id JOIN dbo.sales s ON s.sale_id=l.sale_id
            JOIN dbo.products p ON p.product_id=l.product_id JOIN dbo.users u ON u.user_id=i.responsible_user_id
            ORDER BY CASE WHEN i.status='pending' THEN 0 ELSE 1 END, i.due_date, i.inspection_id
        ''')


def inspection_sale_line(db, line_id):
    return get_record(db.one('''
        SELECT l.sale_id, l.product_id, l.unit_cost_at_sale FROM dbo.sale_lines l WHERE l.sale_line_id=?
    ''', line_id), 'Satış satırı')


@bp.post('/inspections')
@require('returns.write')
def open_inspection():
    def inspect(db, data, actor):
        line_id = identifier(data.get('sale_line_id'), 'Satış satırı')
        row = inspection_sale_line(db, line_id)
        sale = get_sale(db, row['sale_id'], lock=True)
        if sale['status'] != 'posted':
            raise DomainError('Ters kayıtla kapatılmış satış için inceleme açılamaz.', 409)
        amount = units(data.get('quantity'))
        # Use the same remaining-quantity calculation as a return before taking custody.
        price_return(db, sale['sale_id'], [{'sale_line_id': line_id, 'quantity': amount}])
        responsible = identifier(data.get('responsible_user_id'), 'Sorumlu')
        get_record(db.one('SELECT user_id FROM dbo.users WHERE user_id=? AND is_active=1', responsible), 'Sorumlu')
        due = day(data.get('due_date'))
        reason = field(data.get('reason'), 'İnceleme gerekçesi', 300)
        description = field(data.get('description'), 'Açıklama', 500, optional=True)
        timestamp = now_utc()
        inspection_id = db.scalar('''
            INSERT dbo.sale_inspections (sale_line_id, quantity, reason, description, responsible_user_id,
                                         due_date, created_at, created_by)
            OUTPUT INSERTED.inspection_id VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', line_id, amount, reason, description, responsible, due, timestamp, actor)
        stock = Stock(db, [row['product_id']], active=False)
        stock.move(row['product_id'], amount, target='INSPECTION', kind='inspection_received',
                   reference_type='sale_inspection', reference_id=inspection_id, actor=actor,
                   cost=row['unit_cost_at_sale'], description=reason, occurred_at=timestamp)
        return {'inspection_id': inspection_id, 'status': 'pending'}

    return mutate('sale.inspection.create', inspect)


@bp.post('/inspections/<int:inspection_id>/resolve')
@require('returns.write')
def resolve_inspection(inspection_id):
    def resolve(db, data, actor):
        if type(data.get('accepted')) is not bool:
            raise DomainError('İnceleme sonucunu seçin.')
        base = get_record(db.one('SELECT sale_line_id FROM dbo.sale_inspections WHERE inspection_id=?',
                                 inspection_id), 'Kusur incelemesi')
        line = inspection_sale_line(db, base['sale_line_id'])
        get_sale(db, line['sale_id'], lock=True)
        case = get_record(db.one('SELECT * FROM dbo.sale_inspections WITH (UPDLOCK,HOLDLOCK) WHERE inspection_id=?',
                                 inspection_id), 'Kusur incelemesi')
        if case['status'] != 'pending':
            raise DomainError('İnceleme daha önce sonuçlandırılmış.', 409)
        reason = field(data.get('reason'), 'İnceleme sonucu gerekçesi', 300)
        timestamp = now_utc()
        if data['accepted']:
            result = post_return(db, {**data, 'lines': [{**data, 'sale_line_id': case['sale_line_id'],
                                                        'quantity': case['quantity']}]},
                                 actor, line['sale_id'], inspection=case)
            status = 'accepted'
        else:
            stock = Stock(db, [line['product_id']], active=False)
            stock.move(line['product_id'], case['quantity'], source='INSPECTION', kind='inspection_rejected',
                       reference_type='sale_inspection', reference_id=inspection_id, actor=actor,
                       cost=line['unit_cost_at_sale'], description=reason, occurred_at=timestamp)
            status = 'rejected'
            result = {}
        db.execute('''
            UPDATE dbo.sale_inspections SET status=?, resolved_at=?, resolved_by=?, sale_return_id=? WHERE inspection_id=?
        ''', status, timestamp, actor, result.get('sale_return_id'), inspection_id)
        audit(db, actor, status, 'sale_inspection', inspection_id, reason)
        return {**result, 'inspection_id': inspection_id, 'status': status}

    return mutate('sale.inspection.resolve', resolve)
