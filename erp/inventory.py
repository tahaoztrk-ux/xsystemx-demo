from pathlib import Path

from flask import Blueprint, request

from .auth import can, require
from .common import DomainError, refuse_demo, now_utc, today
from .db import transaction
from .procurement import bp as procurement_bp
from .stock import (
    ZERO, SELLABLE, Stock, audit, book_operating_expense, enum, field, get_record, identifier,
    local_timestamp, mutate, nonnegative, number, rows, units,
)


bp = Blueprint('inventory', __name__, url_prefix='/api')
bp.register_blueprint(procurement_bp)
IMAGE_DIR = Path(__file__).resolve().parents[1] / 'static' / 'product-images'
IMAGE_TYPES = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp', '.gif': 'image/gif'}


@bp.get('/products')
@require('products.read')
def products():
    term = field(request.args.get('q'), 'Arama', 200, optional=True)
    include_archived = request.args.get('archived') == '1' and can('products.write')
    escaped = (term or '').replace('[', '[[]').replace('%', '[%]').replace('_', '[_]')
    cost_fields = ', p.purchase_cost, p.last_purchase_cost' if can('costs.read') else ''
    with transaction() as db:
        return db.all(f'''
            SELECT TOP (500) v.product_id, v.name, v.stock_code, v.barcode, v.category_id,
                   c.name AS category_name, v.sale_price, p.tax_rate, p.notes, p.image_name, v.display_target,
                   v.critical_stock, v.warehouse_quantity, v.display_quantity, v.defective_quantity,
                   v.sellable_quantity, v.is_active,
                   COALESCE((SELECT SUM(pol.ordered_quantity - received.quantity)
                       FROM dbo.purchase_order_lines pol
                       JOIN dbo.purchase_orders po ON po.purchase_order_id = pol.purchase_order_id
                       CROSS APPLY (SELECT COALESCE(SUM(grl.received_quantity), 0) AS quantity
                           FROM dbo.goods_receipt_lines grl JOIN dbo.goods_receipts gr
                               ON gr.goods_receipt_id = grl.goods_receipt_id
                           WHERE grl.purchase_order_line_id = pol.purchase_order_line_id
                             AND gr.status = 'posted') received
                       WHERE po.status IN ('open','partial') AND pol.product_id = v.product_id), 0) AS incoming_quantity
                   {cost_fields}
            FROM dbo.v_product_stock v JOIN dbo.products p ON p.product_id = v.product_id
            LEFT JOIN dbo.categories c ON c.category_id = v.category_id
            WHERE (v.is_active = 1 OR ? = 1)
                AND (? = N'' OR v.barcode = ? OR v.stock_code = ? OR v.name LIKE ?)
            ORDER BY CASE WHEN v.barcode = ? THEN 0 WHEN v.stock_code = ? THEN 1 ELSE 2 END, v.name, v.product_id
        ''', int(include_archived), term or '', term, term, f'%{escaped}%', term, term)


def save_product(db, payload, actor, product_id=None):
    creating = product_id is None
    name = field(payload.get('name'), 'Ürün adı', 200)
    code = field(payload.get('stock_code'), 'Stok kodu', 60)
    barcode = field(payload.get('barcode'), 'Barkod', 80, optional=True)
    category = identifier(payload.get('category_id'), 'Kategori', optional=True)
    price = nonnegative(payload.get('sale_price'), 'Satış fiyatı')
    tax = nonnegative(payload.get('tax_rate', 0), 'KDV oranı')
    if tax > 100:
        raise DomainError('KDV oranı 0 ile 100 arasında olmalıdır.')
    target = units(payload.get('display_target', 0), allow_zero=True)
    critical = units(payload.get('critical_stock', 0), allow_zero=True)
    notes = field(payload.get('notes'), 'Ürün notu', 1000, optional=True)
    if category is not None:
        get_record(db.one('SELECT category_id FROM dbo.categories WHERE category_id = ? AND is_active = 1', category), 'Kategori')
    if product_id is None:
        product_id = db.scalar('''
            INSERT dbo.products (name, stock_code, barcode, category_id, sale_price, tax_rate, display_target, critical_stock, notes)
            OUTPUT INSERTED.product_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', name, code, barcode, category, price, tax, target, critical, notes)
    else:
        changed = db.execute('''
            UPDATE dbo.products SET name=?, stock_code=?, barcode=?, category_id=?, sale_price=?, tax_rate=?,
                    display_target=?, critical_stock=?, notes=? WHERE product_id=?
        ''', name, code, barcode, category, price, tax, target, critical, notes, product_id)
        if changed.rowcount == 0:
            raise DomainError('Ürün bulunamadı.', 404)
    audit(db, actor, 'save', 'product', product_id, None)
    if payload.get('purchase_cost') not in (None, ''):
        cost = nonnegative(payload.get('purchase_cost'), 'Alış maliyeti')
        db.execute('UPDATE dbo.products SET purchase_cost = ?, last_purchase_cost = ? WHERE product_id = ?', cost, cost, product_id)
    if creating:
        place_arrival(db, product_id, payload, actor)
    return {'product_id': product_id}


def place_arrival(db, product_id, payload, actor, required=False):
    warehouse = units(payload.get('warehouse_quantity', payload.get('warehouse', 0)) or 0, allow_zero=True)
    display = units(payload.get('display_quantity', payload.get('display', 0)) or 0, allow_zero=True)
    if warehouse == ZERO and display == ZERO:
        if required:
            raise DomainError('Depo veya vitrin adedi girin.')
        return {'product_id': product_id}
    stock = Stock(db, [product_id])
    if warehouse > ZERO:
        stock.move(product_id, warehouse, target='WAREHOUSE', kind='goods_receipt',
                   reference_type='product', reference_id=product_id, actor=actor, description='Depoya giriş')
    if display > ZERO:
        stock.move(product_id, display, target='DISPLAY', kind='goods_receipt',
                   reference_type='product', reference_id=product_id, actor=actor, description='Vitrine giriş')
    return {
        'product_id': product_id,
        'warehouse_quantity': stock.balance(product_id, 'WAREHOUSE')[0],
        'display_quantity': stock.balance(product_id, 'DISPLAY')[0],
    }


@bp.post('/products')
@require('products.write')
def create_product():
    return mutate('product.create', save_product)


@bp.post('/products/<int:product_id>')
@require('products.write')
def update_product(product_id):
    return mutate('product.update', lambda db, data, actor: save_product(db, data, actor, product_id))


@bp.post('/products/<int:product_id>/image')
@require('products.write')
def upload_product_image(product_id):
    upload = request.files.get('image')
    if upload is None or not upload.filename:
        raise DomainError('Görsel seçin.')
    extension = Path(upload.filename).suffix.lower()
    if extension not in IMAGE_TYPES:
        raise DomainError('Görsel jpg, png, webp veya gif olmalı.')
    content = upload.read()
    if not content or len(content) > 2 * 1024 * 1024:
        raise DomainError('Görsel 2 MB sınırını aşıyor.')
    with transaction() as db:
        if not db.scalar('SELECT 1 FROM dbo.products WHERE product_id = ?', product_id):
            raise DomainError('Ürün bulunamadı.', 404)
        db.execute('UPDATE dbo.products SET image_name = ? WHERE product_id = ?', f'{product_id}{extension}', product_id)
    IMAGE_DIR.mkdir(exist_ok=True)
    for old in IMAGE_DIR.glob(f'{product_id}.*'):
        old.unlink()
    name = f'{product_id}{extension}'
    (IMAGE_DIR / name).write_bytes(content)
    return {'product_id': product_id, 'image_name': name}


@bp.post('/products/<int:product_id>/archive')
@require('products.write')
def archive_product(product_id):
    def archive(db, data, actor):
        reason = field(data.get('reason'), 'Bu yüzden arşivliyorum', 500)
        stock = Stock(db, [product_id], active=False)
        if stock.products[product_id]['is_active']:
            db.execute('UPDATE dbo.products SET is_active = 0 WHERE product_id = ?', product_id)
            audit(db, actor, 'archive', 'product', product_id, reason)
        return {'product_id': product_id, 'is_active': False}

    return mutate('product.archive', archive)


@bp.post('/products/<int:product_id>/delete')
@require('products.write')
def delete_product(product_id):
    def remove(db, data, actor):
        reason = field(data.get('reason'), 'Bu yüzden siliyorum', 500)
        Stock(db, [product_id], active=False)
        blocked = (
            ('dbo.sale_lines', 'satış'),
            ('dbo.purchase_order_lines', 'satın alma'),
            ('dbo.goods_receipt_lines', 'mal kabul'),
            ('dbo.supplier_invoice_lines', 'alış faturası'),
            ('dbo.supplier_return_lines', 'tedarikçi iadesi'),
            ('dbo.stock_count_lines', 'sayım'),
        )
        for table, label in blocked:
            if db.scalar(f'SELECT 1 FROM {table} WHERE product_id = ?', product_id):
                raise DomainError(f'Bu ürün {label} kaydında kullanıldı. Silemezsiniz; arşivleyin.', 409)
        audit(db, actor, 'delete', 'product', product_id, reason)
        db.execute('UPDATE dbo.stock_movements SET reversal_of_movement_id = NULL WHERE product_id = ?', product_id)
        db.execute('DELETE dbo.stock_movements WHERE product_id = ?', product_id)
        db.execute('DELETE dbo.inventory_balances WHERE product_id = ?', product_id)
        deleted = db.execute('DELETE dbo.products WHERE product_id = ?', product_id)
        if deleted.rowcount == 0:
            raise DomainError('Ürün bulunamadı.', 404)
        return {'product_id': product_id, 'deleted': True}

    return mutate('product.delete', remove)


@bp.post('/products/<int:product_id>/receive')
@require('inventory.write')
def receive_product(product_id):
    def receive(db, data, actor):
        return place_arrival(db, product_id, data, actor, required=True)

    return mutate('product.receive', receive)


@bp.get('/products/<int:product_id>/movements')
@require('inventory.read')
def product_movements(product_id):
    cost_field = ', m.unit_cost' if can('costs.read') else ''
    with transaction() as db:
        return db.all(f'''
            SELECT TOP (200) m.stock_movement_id, m.quantity, m.movement_type, m.reference_type,
                   m.reference_id, m.moved_at, m.description, f.name AS from_location,
                   t.name AS to_location, u.display_name AS user_name {cost_field}
            FROM dbo.stock_movements m
            LEFT JOIN dbo.stock_locations f ON f.location_id = m.from_location_id
            LEFT JOIN dbo.stock_locations t ON t.location_id = m.to_location_id
            JOIN dbo.users u ON u.user_id = m.user_id
            WHERE m.product_id = ? ORDER BY m.moved_at DESC, m.stock_movement_id DESC
        ''', product_id)


@bp.get('/categories')
@require('products.read')
def categories():
    with transaction() as db:
        return db.all('SELECT category_id, name FROM dbo.categories WHERE is_active = 1 ORDER BY name')


@bp.post('/categories')
@require('products.write')
def create_category():
    def create(db, data, actor):
        name = field(data.get('name'), 'Kategori adı', 100)
        category_id = db.scalar('INSERT dbo.categories (name) OUTPUT INSERTED.category_id VALUES (?)', name)
        return {'category_id': category_id}

    return mutate('category.create', create)


@bp.get('/display')
@require('inventory.read')
def display():
    with transaction() as db:
        return db.all('''
            SELECT product_id, name, stock_code, sale_price, display_quantity, display_target, warehouse_quantity,
                   CASE WHEN display_target > display_quantity THEN display_target - display_quantity ELSE 0 END AS missing_quantity,
                   CASE WHEN display_target <= display_quantity THEN 0
                        WHEN display_target - display_quantity < warehouse_quantity THEN display_target - display_quantity
                        ELSE warehouse_quantity END AS available_to_transfer
            FROM dbo.v_product_stock
            WHERE is_active = 1 AND (display_quantity > 0 OR display_target > 0)
            ORDER BY name, product_id
        ''')


@bp.post('/display/complete')
@require('inventory.write')
def complete_display():
    refuse_demo()

    def complete(db, data, actor):
        selected = data.get('product_ids')
        if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
            raise DomainError('1 ile 100 arasında ürün seçin.')
        products = sorted({identifier(value, 'Ürün') for value in selected})
        stock = Stock(db, products)
        result = []
        for product_id in products:
            target = stock.products[product_id]['display_target']
            display_quantity = stock.balance(product_id, 'DISPLAY')[0]
            amount = min(stock.balance(product_id, 'WAREHOUSE')[0], max(ZERO, target - display_quantity))
            if amount > ZERO:
                stock.move(product_id, amount, source='WAREHOUSE', target='DISPLAY', kind='display_fill',
                           reference_type='product', reference_id=product_id, actor=actor)
            result.append({'product_id': product_id, 'quantity': amount,
                           'missing_quantity': max(ZERO, target - display_quantity - amount)})
        return {'transfers': result, 'quantity': sum(item['quantity'] for item in result)}

    return mutate('display.complete', complete)


@bp.post('/stock/transfer')
@require('inventory.write')
def transfer_stock():
    def transfer(db, data, actor):
        product_id = identifier(data.get('product_id'), 'Ürün')
        amount = units(data.get('quantity'))
        source = enum(data.get('from_location'), SELLABLE, 'Kaynak konumu')
        target = enum(data.get('to_location'), SELLABLE, 'Hedef konumu')
        stock = Stock(db, [product_id])
        move_id = stock.move(product_id, amount, source=source, target=target, kind='transfer',
                             reference_type='product', reference_id=product_id, actor=actor)
        return {'stock_movement_id': move_id, 'quantity': amount}

    return mutate('stock.transfer', transfer)


@bp.post('/stock/defective')
@require('inventory.write')
def mark_defective():
    def mark(db, data, actor):
        product_id = identifier(data.get('product_id'), 'Ürün')
        amount = units(data.get('quantity'))
        source = enum(data.get('from_location', 'WAREHOUSE'), SELLABLE, 'Kaynak konumu')
        reason = field(data.get('reason'), 'Gerekçe', 500)
        stock = Stock(db, [product_id], active=False)
        movement_id = stock.move(product_id, amount, source=source, target='DEFECTIVE', kind='mark_defective',
                                 reference_type='product', reference_id=product_id, actor=actor, description=reason)
        return {'stock_movement_id': movement_id, 'quantity': amount}

    return mutate('stock.defective', mark)


@bp.post('/stock/write-offs')
@require('inventory.write', 'counts.approve')
def write_off():
    def post(db, data, actor):
        product_id = identifier(data.get('product_id'), 'Ürün')
        amount = units(data.get('quantity'))
        reason = field(data.get('reason'), 'Fire gerekçesi', 300)
        stock = Stock(db, [product_id], active=False)
        cost = stock.unit_cost(product_id, 'DEFECTIVE')
        movement_id = stock.move(product_id, amount, source='DEFECTIVE', kind='write_off',
                                 reference_type='product', reference_id=product_id, actor=actor,
                                 description=reason)
        value = nonnegative(amount * cost)
        if value:
            book_operating_expense(db, 'Fire', reason, f'FIRE-{movement_id}', value, today(), actor)
        return {'stock_movement_id': movement_id, 'quantity': amount}

    return mutate('stock.write_off', post)


@bp.get('/stock-counts')
@require('inventory.read')
def stock_counts():
    with transaction() as db:
        return db.all('''
            SELECT TOP (200) s.stock_count_id, s.count_number, s.counted_at, s.status, s.approved_at,
                   u.display_name AS approved_by_name, l.name AS location_name,
                   (SELECT COUNT(*) FROM dbo.stock_count_lines v WHERE v.stock_count_id = s.stock_count_id) AS line_count
            FROM dbo.stock_counts s JOIN dbo.stock_locations l ON l.location_id = s.location_id
            LEFT JOIN dbo.users u ON u.user_id = s.approved_by ORDER BY s.stock_count_id DESC
        ''')


@bp.get('/stock-counts/<int:count_id>')
@require('inventory.read')
def stock_count_detail(count_id):
    with transaction() as db:
        count = get_record(db.one('SELECT * FROM dbo.stock_counts WHERE stock_count_id = ?', count_id), 'Sayım')
        count['lines'] = db.all('''
            SELECT s.product_id, p.name, s.system_quantity, s.counted_quantity,
                   s.counted_quantity - s.system_quantity AS difference, s.reason
            FROM dbo.stock_count_lines s JOIN dbo.products p ON p.product_id = s.product_id
            WHERE s.stock_count_id = ? ORDER BY s.stock_count_line_id
        ''', count_id)
        return count


@bp.post('/stock-counts')
@require('inventory.write')
def draft_stock_count():
    def draft(db, data, actor):
        location = enum(data.get('location'), (*SELLABLE, 'DEFECTIVE'), 'Sayım konumu')
        lines = rows(data.get('lines'), 'Sayım satırı')
        ids = [identifier(line.get('product_id'), 'Ürün') for line in lines]
        if len(set(ids)) != len(ids):
            raise DomainError('Her ürün sayımda bir satırda yer almalıdır.')
        stock = Stock(db, ids, active=False)
        count_id = db.scalar('''
            INSERT dbo.stock_counts(count_number, location_id, counted_at, created_by)
            OUTPUT INSERTED.stock_count_id VALUES (?, ?, ?, ?)
        ''', number('SYM'), stock.locations[location], local_timestamp(data.get('count_date')), actor)
        for product_id, line in zip(ids, lines):
            observed = units(line.get('counted_quantity'), allow_zero=True)
            system = stock.balance(product_id, location)[0]
            reason = field(line.get('reason'), 'Sayım farkı gerekçesi', 300, optional=observed == system)
            db.execute('''
                INSERT dbo.stock_count_lines (stock_count_id, product_id, system_quantity, counted_quantity, reason)
                VALUES (?, ?, ?, ?, ?)
            ''', count_id, product_id, system, observed, reason)
        return {'stock_count_id': count_id, 'status': 'draft'}

    return mutate('stock_count.create', draft)


@bp.post('/stock-counts/<int:count_id>/approve')
@require('counts.approve')
def approve_stock_count(count_id):
    def approve(db, data, actor):
        count = get_record(db.one('''
            SELECT s.status, l.location_code FROM dbo.stock_counts s WITH (UPDLOCK,HOLDLOCK)
            JOIN dbo.stock_locations l ON l.location_id = s.location_id WHERE s.stock_count_id = ?
        ''', count_id), 'Sayım')
        if count['status'] != 'draft':
            raise DomainError('Yalnızca taslak sayım onaylanabilir.', 409)
        lines = db.all('SELECT * FROM dbo.stock_count_lines WHERE stock_count_id = ?', count_id)
        stock = Stock(db, [line['product_id'] for line in lines], active=False)
        location = count['location_code']
        timestamp = now_utc()
        for line in lines:
            product_id = line['product_id']
            if stock.balance(product_id, location)[0] != line['system_quantity']:
                raise DomainError('Sayım sırasında stok değişmiş. Güncel adetlerle yeni sayım oluşturun.', 409)
            difference = line['counted_quantity'] - line['system_quantity']
            if difference:
                stock.move(product_id, abs(difference), source=location if difference < 0 else None,
                           target=location if difference > 0 else None, kind='stock_count',
                           reference_type='stock_count', reference_id=count_id, actor=actor,
                           description=line['reason'], occurred_at=timestamp)
        db.execute('''
            UPDATE dbo.stock_counts SET status='approved', approved_by=?, approved_at=? WHERE stock_count_id=?
        ''', actor, timestamp, count_id)
        return {'stock_count_id': count_id, 'status': 'approved'}

    return mutate('stock_count.approve', approve)


@bp.post('/stock-counts/<int:count_id>/cancel')
@require('counts.approve', 'cancel')
def cancel_stock_count(count_id):
    def reverse(db, data, actor):
        reason = field(data.get('reason'), 'İptal gerekçesi', 300)
        status = db.scalar('SELECT status FROM dbo.stock_counts WITH (UPDLOCK,HOLDLOCK) WHERE stock_count_id=?', count_id)
        if status is None:
            raise DomainError('Sayım bulunamadı.', 404)
        if status != 'approved':
            raise DomainError('Yalnızca onaylanmış sayım ters kayıtla iptal edilebilir.', 409)
        movements = db.all('''
            SELECT m.stock_movement_id, m.product_id, m.quantity, m.unit_cost,
                   f.location_code AS source_code, t.location_code AS target_code
            FROM dbo.stock_movements m
            LEFT JOIN dbo.stock_locations f ON f.location_id = m.from_location_id
            LEFT JOIN dbo.stock_locations t ON t.location_id = m.to_location_id
            WHERE m.reference_type='stock_count' AND m.reference_id=? AND m.movement_type='stock_count'
            ORDER BY m.stock_movement_id
        ''', count_id)
        stock = Stock(db, [movement['product_id'] for movement in movements], active=False)
        for movement in movements:
            stock.move(movement['product_id'], movement['quantity'], source=movement['target_code'],
                       target=movement['source_code'], cost=movement['unit_cost'], kind='stock_count_reversal',
                       reference_type='stock_count', reference_id=count_id, actor=actor, description=reason,
                       reversal_of=movement['stock_movement_id'], revalue_outbound=True)
        db.execute("UPDATE dbo.stock_counts SET status='reversed' WHERE stock_count_id=?", count_id)
        audit(db, actor, 'reverse', 'stock_count', count_id, reason)
        return {'stock_count_id': count_id, 'status': 'reversed'}

    return mutate('stock_count.reverse', reverse)
