import hashlib
import json
import os
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import UUID
from zoneinfo import ZoneInfo

from flask import current_app, g, request

from .db import transaction


ISTANBUL = ZoneInfo('Europe/Istanbul')


def demo_mode():
    return os.getenv('ERP_DEMO') == '1'


def refuse_demo():
    if os.getenv('ERP_DEMO_LOCK') == '1':
        raise DomainError('Demo sürümünde vitrin işlemleri kapalı.', 403)


class DomainError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def today():
    return datetime.now(ISTANBUL).date()


def day(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise DomainError('Geçerli bir tarih girin (YYYY-AA-GG).') from None


def decimal_value(value, places='0.0001'):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or abs(number) >= Decimal('1000000000000000'):
            raise InvalidOperation
        quantum = Decimal(places)
        rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
        if abs(rounded) >= Decimal('1000000000000000'):
            raise InvalidOperation
        return rounded
    except (ValueError, InvalidOperation):
        raise DomainError('Geçerli bir sayı girin.') from None


def money(value):
    return decimal_value(value, '0.01')


def quantity(value, min_value=1):
    number = decimal_value(value)
    if number < min_value:
        raise DomainError(f'Adet en az {min_value} olmalıdır.')
    return number


def payload_json():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise DomainError('İşlem için bir JSON nesnesi gönderin.')
    return payload


def operation(db, operation_type, actor_id, key, payload, callback):
    try:
        key = str(UUID(str(key)))
    except (TypeError, ValueError, AttributeError):
        raise DomainError('Benzersiz işlem anahtarı (UUID) gerekli.') from None
    content = {name: value for name, value in payload.items() if name != 'operation_key'}
    signature = {
        'payload': content,
        'route': (request.method, request.path) if request else None,
    }
    request_hash = hashlib.sha256(json.dumps(signature, sort_keys=True, default=str).encode()).hexdigest()
    locked = db.scalar('''
        DECLARE @result int;
        EXEC @result = sys.sp_getapplock @Resource = ?, @LockMode = 'Exclusive',
            @LockOwner = 'Transaction', @LockTimeout = 10000;
        SELECT @result AS result;
    ''', f'erp.operation.{key}')
    if locked is None or locked < 0:
        raise DomainError('İşlem sürüyor. Aynı anahtarla yeniden deneyin.', 409)
    existing = db.one('''
        SELECT operation_type, user_id, request_hash, response_json
        FROM dbo.operation_requests WHERE operation_key = ?
    ''', key)
    if existing:
        if (existing['operation_type'], existing['user_id'], existing['request_hash']) != (
            operation_type, actor_id, request_hash
        ):
            raise DomainError('İşlem anahtarı farklı bir istek için kullanılmış.', 409)
        return json.loads(existing['response_json'])
    result = callback()
    encoded = current_app.json.dumps(result)
    db.execute('''
        INSERT dbo.operation_requests(operation_key, operation_type, user_id, request_hash, response_json)
        VALUES (?, ?, ?, ?, ?)
    ''', key, operation_type, actor_id, request_hash, encoded)
    return json.loads(encoded)


def run_operation(operation_type, payload, callback):
    key = request.headers.get('Idempotency-Key') or payload.get('operation_key')
    actor_id = g.user['user_id']
    with transaction() as db:
        return operation(db, operation_type, actor_id, key, payload, lambda: callback(db, actor_id))
