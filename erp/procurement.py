from flask import Blueprint

from .auth import can, require
from .common import DomainError, day, money, now_utc, today
from .db import transaction
from .ledger import adjust_obligation, create_obligation, lock_obligation
from .stock import (
    ZERO, SELLABLE, Stock, audit, book_operating_expense, enum, field, get_record,
    identifier, local_day, local_timestamp, mutate, nonnegative, number, rows, units,
)


bp = Blueprint('procurement', __name__)


def lookup_supplier(db, supplier_id):
    return get_record(db.one('SELECT supplier_id, name FROM dbo.suppliers WHERE supplier_id = ? AND is_active = 1',
                             supplier_id), 'Tedarikçi')


@bp.get('/suppliers')
@require('purchase.read')
def suppliers():
    with transaction() as db:
        return db.all('''
            SELECT supplier_id, name, phone, email, tax_number, is_active FROM dbo.suppliers
            WHERE is_active = 1 ORDER BY name, supplier_id
        ''')


@bp.post('/suppliers')
@require('purchase.write')
def create_supplier():
    def create(db, data, actor):
        name = field(data.get('name'), 'Tedarikçi adı', 200)
        phone = field(data.get('phone'), 'Telefon', 40, optional=True)
        email = field(data.get('email'), 'E-posta', 254, optional=True)
        tax_number = field(data.get('tax_number'), 'Vergi numarası', 40, optional=True)
        supplier_id = db.scalar('''
            INSERT dbo.suppliers (name, phone, email, tax_number) OUTPUT INSERTED.supplier_id VALUES (?, ?, ?, ?)
        ''', name, phone, email, tax_number)
        return {'supplier_id': supplier_id}

    return mutate('supplier.create', create)


def order_lines(db, order_id, include_cost):
    cost = ', pol.unit_cost' if include_cost else ''
    return db.all(f'''
        SELECT pol.purchase_order_line_id, pol.product_id, p.name, pol.ordered_quantity,
               delivered.received_quantity, pol.ordered_quantity - delivered.received_quantity AS open_quantity {cost}
        FROM dbo.purchase_order_lines pol JOIN dbo.products p ON p.product_id = pol.product_id
        CROSS APPLY (SELECT COALESCE(SUM(l.received_quantity), 0) AS received_quantity
                     FROM dbo.goods_receipt_lines l JOIN dbo.goods_receipts r ON r.goods_receipt_id=l.goods_receipt_id
                     WHERE l.purchase_order_line_id=pol.purchase_order_line_id AND r.status='posted') delivered
        WHERE pol.purchase_order_id = ? ORDER BY pol.purchase_order_line_id
    ''', order_id)


@bp.get('/purchase-orders')
@require('purchase.read')
def purchase_orders():
    with transaction() as db:
        return db.all('''
            SELECT TOP (200) po.*, s.name AS supplier_name,
                   COALESCE((SELECT SUM(ordered_quantity) FROM dbo.purchase_order_lines l
                             WHERE l.purchase_order_id=po.purchase_order_id), 0) AS ordered_quantity,
                   COALESCE((SELECT SUM(l.received_quantity) FROM dbo.goods_receipt_lines l
                             JOIN dbo.goods_receipts r ON r.goods_receipt_id=l.goods_receipt_id
                             WHERE r.purchase_order_id=po.purchase_order_id AND r.status='posted'), 0) AS received_quantity
            FROM dbo.purchase_orders po JOIN dbo.suppliers s ON s.supplier_id=po.supplier_id
            ORDER BY po.purchase_order_id DESC
        ''')


@bp.get('/purchase-orders/<int:order_id>')
@require('purchase.read')
def purchase_order_detail(order_id):
    with transaction() as db:
        order = get_record(db.one('SELECT * FROM dbo.purchase_orders WHERE purchase_order_id = ?', order_id), 'Sipariş')
        order['lines'] = order_lines(db, order_id, can('costs.read'))
        return order


@bp.post('/purchase-orders')
@require('purchase.write')
def create_order():
    def create(db, data, actor):
        supplier_id = identifier(data.get('supplier_id'), 'Tedarikçi')
        lookup_supplier(db, supplier_id)
        lines = rows(data.get('lines'), 'Sipariş satırı')
        product_ids = [identifier(line.get('product_id'), 'Ürün') for line in lines]
        if len(set(product_ids)) != len(product_ids):
            raise DomainError('Bir ürünü siparişe yalnızca bir satırda ekleyin.')
        Stock(db, product_ids)
        ordered = local_timestamp(data.get('order_date'))
        expected = local_timestamp(data['expected_date']) if data.get('expected_date') else None
        if expected and local_day(expected) < local_day(ordered):
            raise DomainError('Beklenen teslim tarihi sipariş tarihinden önce olamaz.')
        status = 'draft' if data.get('draft') is True else 'open'
        order_id = db.scalar('''
            INSERT dbo.purchase_orders (order_number, supplier_id, ordered_at, expected_at, status, created_by)
            OUTPUT INSERTED.purchase_order_id VALUES (?, ?, ?, ?, ?, ?)
        ''', number('SIP', data.get('order_number')), supplier_id, ordered, expected, status, actor)
        for product_id, line in zip(product_ids, lines):
            db.execute('''
                INSERT dbo.purchase_order_lines (purchase_order_id, product_id, ordered_quantity, unit_cost)
                VALUES (?, ?, ?, ?)
            ''', order_id, product_id, units(line.get('quantity')), nonnegative(line.get('unit_cost'), 'Alış fiyatı'))
        return {'purchase_order_id': order_id, 'status': status}

    return mutate('purchase_order.create', create)


def lock_order(db, order_id):
    return get_record(db.one('SELECT * FROM dbo.purchase_orders WITH (UPDLOCK,HOLDLOCK) WHERE purchase_order_id=?',
                             order_id), 'Sipariş')


@bp.post('/purchase-orders/<int:order_id>/open')
@require('purchase.write')
def open_order(order_id):
    def confirm(db, data, actor):
        order = lock_order(db, order_id)
        if order['status'] != 'draft':
            raise DomainError('Yalnızca taslak siparişi açabilirsiniz.', 409)
        db.execute("UPDATE dbo.purchase_orders SET status='open' WHERE purchase_order_id=?", order_id)
        return {'purchase_order_id': order_id, 'status': 'open'}

    return mutate('purchase_order.open', confirm)


@bp.post('/purchase-orders/<int:order_id>/cancel')
@require('purchase.write', 'cancel')
def cancel_order(order_id):
    def cancel(db, data, actor):
        reason = field(data.get('reason'), 'İptal gerekçesi', 500)
        order = lock_order(db, order_id)
        if order['status'] not in ('draft', 'open'):
            raise DomainError('Teslim alınmış siparişi iptal etmek için önce mal kabullerini çözün.', 409)
        db.execute("UPDATE dbo.purchase_orders SET status='cancelled' WHERE purchase_order_id=?", order_id)
        audit(db, actor, 'cancel', 'purchase_order', order_id, reason)
        return {'purchase_order_id': order_id, 'status': 'cancelled'}

    return mutate('purchase_order.cancel', cancel)


def refresh_order_status(db, order_id):
    if order_id is None:
        return
    lines = order_lines(db, order_id, include_cost=False)
    status = 'open'
    if all(line['open_quantity'] == ZERO for line in lines):
        status = 'received'
    elif any(line['received_quantity'] > ZERO for line in lines):
        status = 'partial'
    db.execute('UPDATE dbo.purchase_orders SET status=? WHERE purchase_order_id=?', status, order_id)


@bp.get('/goods-receipts')
@require('inventory.read')
def goods_receipts():
    with transaction() as db:
        return db.all('''
            SELECT TOP (200) r.goods_receipt_id, r.receipt_number, r.purchase_order_id, r.supplier_id,
                   r.received_at, r.delivery_note_number, r.status, s.name AS supplier_name,
                   u.display_name AS received_by_name
            FROM dbo.goods_receipts r JOIN dbo.suppliers s ON s.supplier_id=r.supplier_id
            JOIN dbo.users u ON u.user_id=r.received_by ORDER BY r.goods_receipt_id DESC
        ''')


@bp.get('/goods-receipts/<int:receipt_id>')
@require('inventory.read')
def goods_receipt_detail(receipt_id):
    unit_cost = ', l.unit_cost' if can('costs.read') else ''
    with transaction() as db:
        receipt = get_record(db.one('SELECT * FROM dbo.goods_receipts WHERE goods_receipt_id=?', receipt_id), 'Mal kabul')
        receipt['lines'] = db.all(f'''
            SELECT l.goods_receipt_line_id, l.product_id, p.name, l.received_quantity, l.damaged_quantity,
                   l.purchase_order_line_id {unit_cost}
            FROM dbo.goods_receipt_lines l JOIN dbo.products p ON p.product_id=l.product_id
            WHERE l.goods_receipt_id=? ORDER BY l.goods_receipt_line_id
        ''', receipt_id)
        return receipt


@bp.post('/goods-receipts')
@require('inventory.write')
def receive_goods():
    def receive(db, data, actor):
        supplier_id = identifier(data.get('supplier_id'), 'Tedarikçi', optional=True)
        order_id = identifier(data.get('purchase_order_id'), 'Sipariş', optional=True)
        ordered = {}
        if order_id is not None:
            order = lock_order(db, order_id)
            if order['status'] not in ('open', 'partial'):
                raise DomainError('Sipariş mal kabule açık değil.', 409)
            if supplier_id is not None and supplier_id != order['supplier_id']:
                raise DomainError('Sipariş ve mal kabul aynı tedarikçiye ait olmalıdır.')
            supplier_id = order['supplier_id']
            ordered = {line['product_id']: line for line in order_lines(db, order_id, include_cost=True)}
        if supplier_id is None:
            raise DomainError('Tedarikçi seçin.')
        lookup_supplier(db, supplier_id)
        lines = rows(data.get('lines'), 'Mal kabul satırı')
        product_ids = [identifier(line.get('product_id'), 'Ürün') for line in lines]
        if len(set(product_ids)) != len(product_ids):
            raise DomainError('Mal kabulde her ürün bir satırda yer almalıdır.')
        stock = Stock(db, product_ids)
        timestamp = local_timestamp(data.get('receipt_date'))
        delivery_note = field(data.get('delivery_note_number'), 'İrsaliye numarası', 80, optional=True)
        receipt_id = db.scalar('''
            INSERT dbo.goods_receipts (receipt_number, purchase_order_id, supplier_id, received_at,
                                       delivery_note_number, received_by)
            OUTPUT INSERTED.goods_receipt_id VALUES (?, ?, ?, ?, ?, ?)
        ''', number('MAL', data.get('receipt_number')), order_id, supplier_id, timestamp, delivery_note, actor)
        for product_id, line in zip(product_ids, lines):
            amount = units(line.get('quantity'))
            damaged = units(line.get('damaged_quantity', 0), allow_zero=True)
            if damaged > amount:
                raise DomainError('Hasarlı adet, gelen adedi aşamaz.')
            order_line = ordered.get(product_id)
            if order_id is not None and (order_line is None or amount > order_line['open_quantity']):
                raise DomainError('Gelen miktar, siparişin kalan ürün adedini aşıyor.', 409)
            if order_line:
                unit_cost = order_line['unit_cost']
                order_line_id = order_line['purchase_order_line_id']
            else:
                unit_cost = nonnegative(line.get('unit_cost'), 'Alış fiyatı')
                order_line_id = None
            db.execute('''
                INSERT dbo.goods_receipt_lines (goods_receipt_id, purchase_order_line_id, product_id,
                                                received_quantity, damaged_quantity, unit_cost)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', receipt_id, order_line_id, product_id, amount, damaged, unit_cost)
            for location, received in (('WAREHOUSE', amount - damaged), ('DEFECTIVE', damaged)):
                if received:
                    stock.move(product_id, received, target=location, kind='goods_receipt',
                               reference_type='goods_receipt', reference_id=receipt_id, actor=actor,
                               cost=unit_cost, occurred_at=timestamp)
            db.execute('''
                UPDATE p SET last_purchase_cost = ? FROM dbo.products p WHERE p.product_id=?
                AND NOT EXISTS (SELECT 1 FROM dbo.goods_receipt_lines l JOIN dbo.goods_receipts r
                    ON r.goods_receipt_id=l.goods_receipt_id WHERE l.product_id=p.product_id
                    AND r.status='posted' AND r.received_at > ?)
            ''', unit_cost, product_id, timestamp)
        refresh_order_status(db, order_id)
        db.execute('''
            INSERT dbo.documents(document_type, document_number, document_date, period_date, counterparty_type,
                                 counterparty_id, reference_type, reference_id, delivery_status, created_by)
            VALUES ('delivery_note', ?, ?, ?, 'supplier', ?, 'goods_receipt', ?, ?, ?)
        ''', delivery_note, local_day(timestamp), local_day(timestamp).replace(day=1), supplier_id, receipt_id,
            'ready' if delivery_note else 'missing', actor)
        return {'goods_receipt_id': receipt_id, 'status': 'posted'}

    return mutate('goods_receipt.create', receive)


def receipt_rows(db, pairs):
    receipt_line_ids = sorted({line_id for _, line_id in pairs})
    marks = ','.join('?' for _ in receipt_line_ids)
    entries = db.all(f'''
        SELECT l.*, r.supplier_id, r.status, r.received_at FROM dbo.goods_receipt_lines l
        JOIN dbo.goods_receipts r WITH (UPDLOCK,HOLDLOCK) ON r.goods_receipt_id=l.goods_receipt_id
        WHERE l.goods_receipt_line_id IN ({marks}) ORDER BY l.goods_receipt_id, l.goods_receipt_line_id
    ''', *receipt_line_ids)
    result = {line['goods_receipt_line_id']: line for line in entries}
    for _, line_id in pairs:
        source = get_record(result.get(line_id), 'Mal kabul satırı')
        if source['status'] != 'posted':
            raise DomainError('Ters kayıtla kapatılmış mal kabule işlem yapılamaz.', 409)
    return result


@bp.get('/supplier-invoices')
@require('purchase.read', 'costs.read')
def supplier_invoices():
    with transaction() as db:
        return db.all('''
            SELECT TOP (200) i.*, s.name AS supplier_name FROM dbo.supplier_invoices i
            JOIN dbo.suppliers s ON s.supplier_id=i.supplier_id ORDER BY i.supplier_invoice_id DESC
        ''')


@bp.get('/supplier-invoices/<int:invoice_id>')
@require('purchase.read', 'costs.read')
def invoice_detail(invoice_id):
    with transaction() as db:
        invoice = get_record(db.one('SELECT * FROM dbo.supplier_invoices WHERE supplier_invoice_id=?', invoice_id), 'Fatura')
        invoice['lines'] = db.all('''
            SELECT l.*, p.name, r.receipt_number FROM dbo.supplier_invoice_lines l
            JOIN dbo.products p ON p.product_id = l.product_id
            LEFT JOIN dbo.goods_receipt_lines gl ON gl.goods_receipt_line_id = l.goods_receipt_line_id
            LEFT JOIN dbo.goods_receipts r ON r.goods_receipt_id = gl.goods_receipt_id
            WHERE l.supplier_invoice_id=? ORDER BY l.supplier_invoice_line_id
        ''', invoice_id)
        return invoice


@bp.post('/supplier-invoices')
@require('purchase.write', 'costs.read')
def create_invoice():
    def post(db, data, actor):
        supplier_id = identifier(data.get('supplier_id'), 'Tedarikçi')
        lookup_supplier(db, supplier_id)
        invoice_number = field(data.get('invoice_number'), 'Fatura numarası', 80)
        existing = db.scalar('''SELECT supplier_invoice_id FROM dbo.supplier_invoices WITH (UPDLOCK,HOLDLOCK)
                                WHERE supplier_id=? AND invoice_number=?''', supplier_id, invoice_number)
        if existing is not None:
            raise DomainError('Bu tedarikçide aynı fatura numarası zaten kayıtlı.', 409)
        document_date = day(data['invoice_date']) if data.get('invoice_date') else today()
        period = day(data['period_date']).replace(day=1) if data.get('period_date') else document_date.replace(day=1)
        due_date = day(data['due_date']) if data.get('due_date') else document_date
        pairs = [(line, identifier(line.get('goods_receipt_line_id'), 'Mal kabul satırı'))
                 for line in rows(data.get('lines'), 'Fatura satırı')]
        if len(set(line_id for _, line_id in pairs)) != len(pairs):
            raise DomainError('Bir mal kabul satırını aynı faturaya bir kez ekleyin.')
        receipts = receipt_rows(db, pairs)
        calculated = []
        for line, line_id in pairs:
            source = receipts[line_id]
            if source['supplier_id'] != supplier_id:
                raise DomainError('Fatura ve mal kabul aynı tedarikçiye ait olmalıdır.')
            already_invoiced = db.scalar('''
                SELECT COALESCE(SUM(l.quantity),0) FROM dbo.supplier_invoice_lines l
                JOIN dbo.supplier_invoices i ON i.supplier_invoice_id=l.supplier_invoice_id
                WHERE l.goods_receipt_line_id=? AND i.status='posted'
            ''', line_id)
            unbilled_returns = db.scalar('''
                SELECT COALESCE(SUM(l.quantity),0) FROM dbo.supplier_return_lines l
                JOIN dbo.supplier_returns r ON r.supplier_return_id=l.supplier_return_id
                WHERE l.goods_receipt_line_id=? AND r.supplier_invoice_id IS NULL AND r.status='posted'
            ''', line_id)
            available = source['received_quantity'] - already_invoiced - unbilled_returns
            amount = units(line.get('quantity', available))
            if amount > available:
                raise DomainError('Fatura adedi, henüz faturalanmamış mal kabul adedini aşıyor.', 409)
            cost = nonnegative(line.get('unit_cost', source['unit_cost']), 'Fatura birim fiyatı')
            calculated.append((line_id, source, amount, cost, money(amount * cost)))
        total = money(sum(line[4] for line in calculated))
        invoice_id = db.scalar('''
            INSERT dbo.supplier_invoices (supplier_id, invoice_number, invoice_date, expense_period,
                                          due_date, total_amount, created_by)
            OUTPUT INSERTED.supplier_invoice_id VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', supplier_id, invoice_number, document_date, period, due_date, total, actor)
        for receipt_id in sorted({line[1]['goods_receipt_id'] for line in calculated}):
            db.execute('INSERT dbo.supplier_invoice_receipts VALUES (?, ?)', invoice_id, receipt_id)
        for line_id, source, amount, cost, line_total in calculated:
            db.execute('''
                INSERT dbo.supplier_invoice_lines (supplier_invoice_id, goods_receipt_line_id, product_id,
                                                   description, quantity, unit_cost, line_total)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', invoice_id, line_id, source['product_id'], f'Mal kabul satırı {line_id}', amount, cost, line_total)
        if total:
            create_obligation(db, balance_type='payable', counterparty_type='supplier', counterparty_id=supplier_id,
                              source_type='supplier_invoice', source_id=invoice_id, document_date=document_date,
                              period_date=period, due_date=due_date, amount=total,
                              description=f'Alış faturası {invoice_number}', user_id=actor)
        db.execute('''
            INSERT dbo.documents(document_type, document_number, document_date, period_date, counterparty_type,
                                 counterparty_id, reference_type, reference_id, delivery_status, created_by)
            VALUES ('invoice', ?, ?, ?, 'supplier', ?, 'supplier_invoice', ?, 'ready', ?)
        ''', invoice_number, document_date, period, supplier_id, invoice_id, actor)
        return {'supplier_invoice_id': invoice_id, 'total_amount': total}

    return mutate('supplier_invoice.create', post)


@bp.get('/supplier-returns')
@require('purchase.read', 'costs.read')
def supplier_returns():
    with transaction() as db:
        return db.all('''
            SELECT TOP (200) r.*, s.name AS supplier_name FROM dbo.supplier_returns r
            JOIN dbo.suppliers s ON s.supplier_id=r.supplier_id ORDER BY r.supplier_return_id DESC
        ''')


@bp.post('/supplier-returns')
@require('purchase.write', 'costs.read')
def return_to_supplier():
    def post(db, data, actor):
        invoice_id = identifier(data.get('supplier_invoice_id'), 'Alış faturası', optional=True)
        receipt_id = identifier(data.get('goods_receipt_id'), 'Mal kabul', optional=True)
        if invoice_id is None and receipt_id is None:
            raise DomainError('Asıl alış faturası veya mal kabulü seçin.')
        reason = field(data.get('reason'), 'İade gerekçesi', 500)
        pairs = [(line, identifier(line.get('goods_receipt_line_id'), 'Mal kabul satırı'))
                 for line in rows(data.get('lines'), 'Tedarikçi iade satırı')]
        if len(set(line_id for _, line_id in pairs)) != len(pairs):
            raise DomainError('Bir mal kabul satırını aynı iadeye bir kez ekleyin.')
        receipts = receipt_rows(db, pairs)
        invoice = None
        if invoice_id is not None:
            invoice = get_record(db.one('SELECT * FROM dbo.supplier_invoices WITH (UPDLOCK,HOLDLOCK) WHERE supplier_invoice_id=?',
                                        invoice_id), 'Alış faturası')
            if invoice['status'] != 'posted':
                raise DomainError('Ters kayıtla kapatılmış faturaya iade yapılamaz.', 409)
        supplier_id = invoice['supplier_id'] if invoice else receipts[pairs[0][1]]['supplier_id']
        timestamp = now_utc()
        return_id = db.scalar('''
            INSERT dbo.supplier_returns (return_number, supplier_id, supplier_invoice_id, source_goods_receipt_id,
                                         returned_at, reason, created_by)
            OUTPUT INSERTED.supplier_return_id VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', number('TIA'), supplier_id, invoice_id, receipt_id, timestamp, reason, actor)
        stock = Stock(db, [source['product_id'] for source in receipts.values()], active=False)
        total = ZERO
        for line, line_id in pairs:
            source = receipts[line_id]
            if source['supplier_id'] != supplier_id or (receipt_id and source['goods_receipt_id'] != receipt_id):
                raise DomainError('İade satırı asıl alış belgesine ait olmalıdır.')
            amount = units(line.get('quantity'))
            location = enum(line.get('from_location', 'WAREHOUSE'), (*SELLABLE, 'DEFECTIVE'), 'İade konumu')
            previous = db.all('''
                SELECT l.quantity, r.supplier_invoice_id, s.location_code FROM dbo.supplier_return_lines l
                JOIN dbo.supplier_returns r ON r.supplier_return_id=l.supplier_return_id
                LEFT JOIN dbo.stock_locations s ON s.location_id=l.source_location_id
                WHERE l.goods_receipt_line_id=? AND r.status='posted'
            ''', line_id)
            # At most the originally accepted sellable/defective quantity may leave under either document.
            damaged = location == 'DEFECTIVE'
            available = source['damaged_quantity'] if damaged else source['received_quantity'] - source['damaged_quantity']
            already = sum(v['quantity'] for v in previous if (v['location_code'] == 'DEFECTIVE') == damaged)
            if amount > available - already:
                raise DomainError('İade adedi, asıl mal kabulün kalan uygun adedini aşıyor.', 409)
            if invoice_id:
                original = get_record(db.one('''
                    SELECT SUM(quantity) AS quantity, SUM(line_total) AS total_amount
                    FROM dbo.supplier_invoice_lines WHERE supplier_invoice_id=? AND goods_receipt_line_id=?
                    HAVING COUNT(*) > 0
                ''', invoice_id, line_id), 'Alış faturası satırı')
                prior_invoiced_returns = sum(v['quantity'] for v in previous if v['supplier_invoice_id'] == invoice_id)
                if amount > original['quantity'] - prior_invoiced_returns:
                    raise DomainError('İade adedi, faturanın kalan uygun adedini aşıyor.', 409)
                cost = nonnegative(original['total_amount'] / original['quantity'])
                total += money(original['total_amount'] * (prior_invoiced_returns + amount) / original['quantity'])
                total -= money(original['total_amount'] * prior_invoiced_returns / original['quantity'])
            else:
                invoiced = db.scalar('''
                    SELECT COALESCE(SUM(l.quantity),0) FROM dbo.supplier_invoice_lines l
                    JOIN dbo.supplier_invoices i ON i.supplier_invoice_id=l.supplier_invoice_id
                    WHERE l.goods_receipt_line_id=? AND i.status='posted'
                ''', line_id)
                unbilled_returned = sum(v['quantity'] for v in previous if v['supplier_invoice_id'] is None)
                if amount > source['received_quantity'] - invoiced - unbilled_returned:
                    raise DomainError('Faturalanmış adedi iade etmek için asıl alış faturasını seçin.', 409)
                cost = source['unit_cost']
            ref_product = source['product_id']
            db.execute('''
                INSERT dbo.supplier_return_lines (supplier_return_id, product_id, quantity, unit_cost,
                                                  goods_receipt_line_id, source_location_id)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', return_id, ref_product, amount, cost, line_id, stock.locations[location])
            stock.move(ref_product, amount, source=location, kind='supplier_return', reference_type='supplier_return',
                       reference_id=return_id, actor=actor, description=reason, occurred_at=timestamp)
        outstanding_credit = total
        if total > ZERO:
            obligation = lock_obligation(db, 'supplier_invoice', invoice_id)
            applied = min(total, obligation['open_amount']) if obligation else ZERO
            if applied > ZERO:
                adjust_obligation(db, obligation['financial_obligation_id'], amount=applied,
                                  source_type='supplier_return', source_id=return_id, user_id=actor,
                                  reason=reason, occurred_at=timestamp)
            outstanding_credit -= applied
        if outstanding_credit > ZERO:
            date = local_day(timestamp)
            create_obligation(db, balance_type='receivable', counterparty_type='supplier', counterparty_id=supplier_id,
                              source_type='supplier_return', source_id=return_id, document_date=date,
                              period_date=date.replace(day=1), due_date=date, amount=outstanding_credit,
                              description='Tedarikçi iade alacağı', user_id=actor)
        return {'supplier_return_id': return_id, 'credit_amount': total}

    return mutate('supplier_return.create', post)


@bp.post('/goods-receipts/<int:receipt_id>/cancel')
@require('inventory.write', 'cancel')
def reverse_receipt(receipt_id):
    def reverse(db, data, actor):
        reason = field(data.get('reason'), 'İptal gerekçesi', 500)
        base = get_record(db.one('SELECT purchase_order_id FROM dbo.goods_receipts WHERE goods_receipt_id=?',
                                  receipt_id), 'Mal kabul')
        if base['purchase_order_id'] is not None:
            lock_order(db, base['purchase_order_id'])
        receipt = get_record(db.one('SELECT status FROM dbo.goods_receipts WITH (UPDLOCK,HOLDLOCK) WHERE goods_receipt_id=?',
                                     receipt_id), 'Mal kabul')
        if receipt['status'] != 'posted':
            raise DomainError('Mal kabul daha önce ters kayıtla kapatıldı.', 409)
        dependencies = db.scalar('''
            SELECT CASE WHEN EXISTS (SELECT 1 FROM dbo.supplier_invoice_receipts l
                JOIN dbo.supplier_invoices i ON i.supplier_invoice_id=l.supplier_invoice_id
                WHERE l.goods_receipt_id=? AND i.status='posted') OR EXISTS (
                SELECT 1 FROM dbo.supplier_return_lines l JOIN dbo.goods_receipt_lines g
                    ON g.goods_receipt_line_id=l.goods_receipt_line_id
                JOIN dbo.supplier_returns r ON r.supplier_return_id=l.supplier_return_id
                WHERE g.goods_receipt_id=? AND r.status='posted') THEN 1 ELSE 0 END
        ''', receipt_id, receipt_id)
        if dependencies:
            raise DomainError('Bağlı faturaları ve tedarikçi iadelerini önce çözün.', 409)
        movements = db.all('''
            SELECT m.*, l.location_code FROM dbo.stock_movements m
            JOIN dbo.stock_locations l ON l.location_id=m.to_location_id
            WHERE m.reference_type='goods_receipt' AND m.reference_id=? AND m.movement_type='goods_receipt'
            ORDER BY m.stock_movement_id
        ''', receipt_id)
        if not movements:
            raise DomainError('Tersine çevrilecek özgün stok hareketi bulunamadı.', 409)
        stock = Stock(db, [item['product_id'] for item in movements], active=False)
        for item in movements:
            stock.move(item['product_id'], item['quantity'], source=item['location_code'], kind='receipt_reversal',
                       reference_type='goods_receipt', reference_id=receipt_id, actor=actor, cost=item['unit_cost'],
                       description=reason, reversal_of=item['stock_movement_id'], revalue_outbound=True)
        db.execute("UPDATE dbo.goods_receipts SET status='reversed' WHERE goods_receipt_id=?", receipt_id)
        for product_id in stock.products:
            db.execute('''
                UPDATE dbo.products SET last_purchase_cost=(SELECT TOP (1) l.unit_cost FROM dbo.goods_receipt_lines l
                    JOIN dbo.goods_receipts r ON r.goods_receipt_id=l.goods_receipt_id
                    WHERE l.product_id=? AND r.status='posted' ORDER BY r.received_at DESC, l.goods_receipt_line_id DESC)
                WHERE product_id=?
            ''', product_id, product_id)
        refresh_order_status(db, base['purchase_order_id'])
        audit(db, actor, 'reverse', 'goods_receipt', receipt_id, reason)
        return {'goods_receipt_id': receipt_id, 'status': 'reversed'}

    return mutate('goods_receipt.cancel', reverse)


@bp.post('/supplier-invoices/<int:invoice_id>/cancel')
@require('purchase.write', 'cancel')
def reverse_invoice(invoice_id):
    def reverse(db, data, actor):
        reason = field(data.get('reason'), 'İptal gerekçesi', 500)
        invoice = get_record(db.one('SELECT status FROM dbo.supplier_invoices WITH (UPDLOCK,HOLDLOCK) WHERE supplier_invoice_id=?',
                                     invoice_id), 'Alış faturası')
        if invoice['status'] != 'posted':
            raise DomainError('Alış faturası zaten ters kayıtla kapatılmış.', 409)
        obligation = lock_obligation(db, 'supplier_invoice', invoice_id)
        if obligation:
            if obligation['open_amount'] != obligation['original_amount']:
                raise DomainError('Ödeme veya iade kaydı bulunan faturayı önce cari hareketleriyle çözün.', 409)
            adjust_obligation(db, obligation['financial_obligation_id'], amount=obligation['open_amount'],
                              source_type='invoice_reversal', source_id=invoice_id, user_id=actor, reason=reason)
        db.execute("UPDATE dbo.supplier_invoices SET status='reversed' WHERE supplier_invoice_id=?", invoice_id)
        audit(db, actor, 'reverse', 'supplier_invoice', invoice_id, reason)
        return {'supplier_invoice_id': invoice_id, 'status': 'reversed'}

    return mutate('supplier_invoice.cancel', reverse)


SHIPMENT_SOURCES = {
    'incoming': {'purchase_order': ('purchase_orders', 'purchase_order_id'), 'goods_receipt': ('goods_receipts', 'goods_receipt_id')},
    'outgoing': {'sale': ('sales', 'sale_id'), 'supplier_return': ('supplier_returns', 'supplier_return_id')},
}


@bp.get('/shipments')
@require('inventory.read')
def shipments():
    freight = ', h.freight_cost' if can('costs.read') else ''
    with transaction() as db:
        return db.all(f'''
            SELECT TOP (200) h.shipment_id, h.direction, h.carrier, h.tracking_number, h.expected_at,
                   h.delivered_at, h.responsible_user_id, h.source_type, h.source_id, h.status,
                   u.display_name AS responsible_name {freight}
            FROM dbo.shipments h LEFT JOIN dbo.users u ON u.user_id=h.responsible_user_id
            ORDER BY h.shipment_id DESC
        ''')


@bp.get('/shipments/sources')
@require('inventory.write')
def shipment_sources():
    with transaction() as db:
        sources = []
        for kind, table, key, caption in (
            ('purchase_order', 'purchase_orders', 'purchase_order_id', 'order_number'),
            ('goods_receipt', 'goods_receipts', 'goods_receipt_id', 'receipt_number'),
            ('sale', 'sales', 'sale_id', 'receipt_number'),
            ('supplier_return', 'supplier_returns', 'supplier_return_id', 'return_number'),
        ):
            sources.extend(db.all(f'''SELECT TOP (200) '{kind}' AS source_type, {key} AS source_id,
                {caption} AS reference_number FROM dbo.{table}
                WHERE status NOT IN ('draft', 'reversed', 'cancelled') ORDER BY {key} DESC'''))
        return sources


@bp.post('/shipments')
@require('inventory.write')
def create_shipment():
    def create(db, data, actor):
        direction = enum(data.get('direction'), SHIPMENT_SOURCES, 'Sevkiyat yönü')
        source_type = enum(data.get('source_type'), SHIPMENT_SOURCES[direction], 'Bağlı işlem türü')
        table, column = SHIPMENT_SOURCES[direction][source_type]
        source_id = identifier(data.get('source_id'), 'Bağlı işlem')
        get_record(db.one(f'SELECT {column} FROM dbo.{table} WHERE {column}=?', source_id), 'Bağlı işlem')
        user_id = identifier(data.get('responsible_user_id'), 'Sorumlu', optional=True) or actor
        get_record(db.one('SELECT user_id FROM dbo.users WHERE user_id=? AND is_active=1', user_id), 'Sorumlu')
        expected = local_timestamp(data['expected_date']) if data.get('expected_date') else None
        carrier = field(data.get('carrier'), 'Taşıyıcı', 120)
        tracking = field(data.get('tracking_number'), 'Takip / irsaliye numarası', 100)
        freight = nonnegative(data['freight_cost']) if data.get('freight_cost') not in (None, '') else None
        status = enum(data.get('status', 'planned'), ('planned', 'in_transit'), 'Sevkiyat durumu')
        shipment_id = db.scalar('''
            INSERT dbo.shipments (direction, carrier, tracking_number, expected_at, responsible_user_id,
                                  source_type, source_id, freight_cost, status, created_by)
            OUTPUT INSERTED.shipment_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', direction, carrier, tracking, expected, user_id, source_type, source_id, freight, status, actor)
        return {'shipment_id': shipment_id, 'status': status}

    return mutate('shipment.create', create)


def deliver_shipment(db, data, actor, shipment_id):
    shipment = get_record(db.one('SELECT * FROM dbo.shipments WITH (UPDLOCK,HOLDLOCK) WHERE shipment_id=?',
                                 shipment_id), 'Sevkiyat')
    if shipment['status'] == 'delivered':
        return {'shipment_id': shipment_id, 'status': 'delivered'}
    if shipment['status'] == 'cancelled':
        raise DomainError('İptal edilmiş sevkiyat tamamlanamaz.', 409)
    timestamp = local_timestamp(data.get('delivered_date'))
    expense_id = shipment['freight_expense_id']
    if shipment['freight_cost'] and not expense_id:
        expense_id = book_operating_expense(db, 'Lojistik / Kargo / Nakliye', f'Sevkiyat {shipment_id} nakliye ücreti',
                                            f'SEVK-{shipment_id}', shipment['freight_cost'], local_day(timestamp), actor)
    db.execute("UPDATE dbo.shipments SET status='delivered', delivered_at=?, freight_expense_id=? WHERE shipment_id=?",
               timestamp, expense_id, shipment_id)
    return {'shipment_id': shipment_id, 'status': 'delivered'}


@bp.post('/shipments/<int:shipment_id>/complete')
@require('inventory.write')
def complete_shipment(shipment_id):
    return mutate('shipment.complete', lambda db, data, actor: deliver_shipment(db, data, actor, shipment_id))
