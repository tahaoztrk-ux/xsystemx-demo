from datetime import datetime, time, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from .common import DomainError, day, decimal_value, now_utc, payload_json, quantity, run_operation, today


SELLABLE = ('WAREHOUSE', 'DISPLAY')
ZERO = Decimal('0')
STEP = Decimal('0.0001')
ISTANBUL = ZoneInfo('Europe/Istanbul')


def identifier(value, label='Kayıt', optional=False):
    if optional and value in (None, ''):
        return None
    if isinstance(value, bool) or not str(value).isdigit():
        raise DomainError(f'{label} seçimi geçersiz.')
    result = int(value)
    if not 0 < result < 2**63:
        raise DomainError(f'{label} seçimi geçersiz.')
    return result


def field(value, label, length, optional=False):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise DomainError(f'{label} geçersiz.')
    value = value.strip()
    if len(value) > length or (not optional and not value):
        raise DomainError(f'{label} için geçerli bir değer girin. En fazla {length} karakter kullanılabilir.')
    return value or None


def rows(value, label='Satır'):
    if not isinstance(value, list) or not 1 <= len(value) <= 100 or any(not isinstance(item, dict) for item in value):
        raise DomainError(f'1 ile 100 arasında geçerli {label.lower()} girin.')
    return value


def enum(value, options, label):
    if value not in options:
        raise DomainError(f'{label} seçimi geçersiz.')
    return value


def units(value, allow_zero=False):
    return quantity(value, min_value=ZERO if allow_zero else STEP)


def nonnegative(value, label='Tutar'):
    parsed = decimal_value(value)
    if not ZERO <= parsed < Decimal('1000000000000000'):
        raise DomainError(f'{label} geçerli bir pozitif değer olmalıdır.')
    return parsed


def local_timestamp(value):
    if value in (None, ''):
        return now_utc()
    selected = day(value)
    if selected == today():
        return now_utc()
    return datetime.combine(selected, time(), ISTANBUL).astimezone(timezone.utc).replace(tzinfo=None)


def local_day(timestamp):
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(ISTANBUL).date()


def number(prefix, value=None):
    return field(value, 'Belge numarası', 60, optional=True) or f'{prefix}-{uuid4().hex.upper()}'


def get_record(record, label='Kayıt'):
    if record is None:
        raise DomainError(f'{label} bulunamadı.', 404)
    return record


class Stock:
    """All quantity writers take update locks on product rows in product order."""

    def __init__(self, db, product_ids, *, active=True):
        self.db = db
        self.products = {}
        self.balances = {}
        self.locations = {
            row['location_code']: row['location_id']
            for row in db.all('SELECT location_id, location_code FROM dbo.stock_locations')
        }
        for product_id in sorted(set(product_ids)):
            product = get_record(db.one('''
                SELECT p.product_id, p.name, p.purchase_cost, p.sale_price, p.tax_rate,
                       p.display_target, p.critical_stock, p.is_active
                FROM dbo.products AS p WITH (UPDLOCK, HOLDLOCK) WHERE p.product_id = ?
            ''', product_id), 'Ürün')
            if active and not product['is_active']:
                raise DomainError(f'{product["name"]} arşivlenmiş.', 409)
            self.products[product_id] = product
            self.balances[product_id] = {
                row['location_id']: (row['quantity'], row['unit_cost'])
                for row in db.all('''
                    SELECT location_id, quantity, unit_cost FROM dbo.inventory_balances
                    WHERE product_id = ?
                ''', product_id)
            }

    def balance(self, product_id, location):
        return self.balances[product_id].get(self.locations[location], (ZERO, ZERO))

    def set_balance(self, product_id, location, amount, unit_cost):
        location_id = self.locations[location]
        if location_id in self.balances[product_id]:
            self.db.execute('''
                UPDATE dbo.inventory_balances SET quantity = ?, unit_cost = ?, updated_at = SYSUTCDATETIME()
                WHERE product_id = ? AND location_id = ?
            ''', amount, unit_cost, product_id, location_id)
        else:
            self.db.execute('''
                INSERT dbo.inventory_balances (product_id, location_id, quantity, unit_cost)
                VALUES (?, ?, ?, ?)
            ''', product_id, location_id, amount, unit_cost)
        self.balances[product_id][location_id] = (amount, unit_cost)

    def sellable_quantity(self, product_id):
        return sum(self.balance(product_id, location)[0] for location in SELLABLE)

    def unit_cost(self, product_id, location):
        if location in SELLABLE:
            return self.products[product_id]['purchase_cost']
        return self.balance(product_id, location)[1]

    def set_sellable_cost(self, product_id, cost):
        self.products[product_id]['purchase_cost'] = cost
        self.db.execute('UPDATE dbo.products SET purchase_cost = ? WHERE product_id = ?', cost, product_id)
        for location in SELLABLE:
            if self.locations[location] in self.balances[product_id]:
                self.set_balance(product_id, location, self.balance(product_id, location)[0], cost)

    def move(self, product_id, amount, *, source=None, target=None, kind, reference_type,
             reference_id, actor, cost=None, description=None, occurred_at=None, reversal_of=None,
             revalue_outbound=False):
        if amount <= ZERO or source == target:
            raise DomainError('Stok hareketinin adet ve konumlarını kontrol edin.')
        timestamp = occurred_at or now_utc()
        cost = cost if cost is not None else self.unit_cost(product_id, source or target)
        old_sellable = self.sellable_quantity(product_id)
        old_cost = self.products[product_id]['purchase_cost']
        if source:
            available, old_source_cost = self.balance(product_id, source)
            if available < amount:
                name = self.products[product_id]['name']
                raise DomainError(f'{name} için seçilen konumda yeterli stok yok. Mevcut adet {available:g}.', 409)
            self.set_balance(product_id, source, available - amount, old_source_cost)
        if target:
            stored, stored_cost = self.balance(product_id, target)
            new_cost = old_cost if target in SELLABLE else decimal_value(
                (stored * stored_cost + amount * cost) / (stored + amount)
            )
            self.set_balance(product_id, target, stored + amount, new_cost)
        if target in SELLABLE and source not in SELLABLE:
            new_cost = decimal_value((old_sellable * old_cost + amount * cost) / (old_sellable + amount))
            self.set_sellable_cost(product_id, new_cost)
        if revalue_outbound and source in SELLABLE and target not in SELLABLE:
            remaining = old_sellable - amount
            remaining_cost = old_sellable * old_cost - amount * cost
            if remaining > ZERO and remaining_cost < ZERO:
                raise DomainError('İşlem kalan stokun kayıtlı maliyetini eksiye düşürüyor.', 409)
            if remaining > ZERO:
                self.set_sellable_cost(product_id, decimal_value(remaining_cost / remaining))
        if revalue_outbound and source and source not in SELLABLE:
            remaining = available - amount
            remaining_cost = available * old_source_cost - amount * cost
            if remaining > ZERO and remaining_cost < ZERO:
                raise DomainError('İşlem kalan defolu stokun maliyetini eksiye düşürüyor.', 409)
            if remaining > ZERO:
                self.set_balance(product_id, source, remaining, decimal_value(remaining_cost / remaining))
        return self.db.scalar('''
            INSERT dbo.stock_movements
                (product_id, quantity, from_location_id, to_location_id, movement_type, reference_type,
                 reference_id, unit_cost, moved_at, user_id, description, reversal_of_movement_id)
            OUTPUT INSERTED.stock_movement_id
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', product_id, amount, self.locations.get(source), self.locations.get(target), kind,
            reference_type, reference_id, cost, timestamp, actor, description, reversal_of)


def audit(db, actor, action, entity_type, entity_id, reason):
    return db.execute('''
        INSERT dbo.audit_log (user_id, action, entity_type, entity_id, reason) VALUES (?, ?, ?, ?, ?)
    ''', actor, action, entity_type, entity_id, reason)


def mutate(name, service):
    payload = payload_json()
    return run_operation(name, payload, lambda db, actor: service(db, payload, actor))


def book_operating_expense(db, category_name, description, reference, amount, date, actor):
    return db.scalar('''
        INSERT dbo.expenses (expense_category_id, description, document_number, document_date,
                             expense_period, amount, created_by)
        OUTPUT INSERTED.expense_id
        VALUES ((SELECT expense_category_id FROM dbo.expense_categories WHERE name = ?), ?, ?, ?, ?, ?, ?)
    ''', category_name, description, reference, date, date, amount, actor)
