from decimal import Decimal
from uuid import uuid4

import pytest

from erp.common import today
from erp.db import transaction


pytestmark = pytest.mark.integration


def send(post, endpoint, data, key=None):
    result = post(f'/api/{endpoint}', data, key)
    assert result.status_code < 300, result.get_json()
    return result.get_json()


def product_and_supplier(post, target):
    token = uuid4().hex[:10]
    product = send(post, 'products', {'name': f'Stok test {token}', 'stock_code': f'ST-{token}',
                                      'sale_price': 1000, 'display_target': target})['product_id']
    supplier = send(post, 'suppliers', {'name': f'Tedarikçi test {token}'})['supplier_id']
    return product, supplier


def receive(post, product, supplier, quantity, order=None, cost=500):
    result = send(post, 'goods-receipts', {'supplier_id': supplier, 'purchase_order_id': order,
                                           'lines': [{'product_id': product, 'quantity': quantity, 'unit_cost': cost}]})
    return result['goods_receipt_id']


def balances(product):
    with transaction() as db:
        return db.one('''SELECT warehouse_quantity, display_quantity, sellable_quantity, defective_quantity
                         FROM dbo.v_product_stock WHERE product_id = ?''', product)


def test_display_transfer_sale_and_refill(api_post):
    product, supplier = product_and_supplier(api_post, 3)
    receive(api_post, product, supplier, 10)
    send(api_post, 'stock/transfer', {'product_id': product, 'quantity': 3, 'from_location': 'WAREHOUSE', 'to_location': 'DISPLAY'})
    send(api_post, 'sales', {'lines': [{'product_id': product, 'quantity': 1}], 'payments': [{'channel': 'credit_card', 'amount': 1000}]})
    assert tuple(balances(product).values()) == (7, 2, 9, 0)
    assert Decimal(send(api_post, 'display/complete', {'product_ids': [product]})['quantity']) == 1
    assert tuple(balances(product).values()) == (6, 3, 9, 0)


def test_display_refill_is_limited_by_warehouse(api_post, client):
    product, supplier = product_and_supplier(api_post, 5)
    receive(api_post, product, supplier, 3)
    send(api_post, 'stock/transfer', {'product_id': product, 'quantity': 2, 'from_location': 'WAREHOUSE', 'to_location': 'DISPLAY'})
    key = str(uuid4())
    first = send(api_post, 'display/complete', {'product_ids': [product]}, key)
    assert send(api_post, 'display/complete', {'product_ids': [product]}, key) == first
    row = next(item for item in client.get('/api/display').get_json() if item['product_id'] == product)
    assert (Decimal(row['missing_quantity']), Decimal(row['available_to_transfer'])) == (2, 0)
    assert tuple(balances(product).values()) == (0, 3, 3, 0)


def test_split_receipt_invoice_supplier_payment_and_shipment(api_post, client):
    product, supplier = product_and_supplier(api_post, 0)
    order = send(api_post, 'purchase-orders', {'supplier_id': supplier,
                 'lines': [{'product_id': product, 'quantity': 10, 'unit_cost': 500}]})['purchase_order_id']
    first = receive(api_post, product, supplier, 6, order)
    order_endpoint = f'/api/purchase-orders/{order}'
    assert client.get(order_endpoint).get_json()['status'] == 'partial'
    second = receive(api_post, product, supplier, 4, order)
    assert client.get(order_endpoint).get_json()['status'] == 'received'
    assert tuple(balances(product).values()) == (10, 0, 10, 0)
    receipt_lines = [client.get(f'/api/goods-receipts/{key}').get_json()['lines'][0]['goods_receipt_line_id'] for key in (first, second)]
    payload = {'supplier_id': supplier, 'invoice_number': f'TEST-{uuid4().hex}',
               'lines': [{'goods_receipt_line_id': line} for line in receipt_lines]}
    invoice = send(api_post, 'supplier-invoices', payload)
    assert Decimal(invoice['total_amount']) == 5000
    assert api_post('/api/supplier-invoices', payload).status_code == 409
    with transaction() as db:
        obligation = db.scalar("SELECT financial_obligation_id FROM dbo.financial_obligations WHERE source_type='supplier_invoice' AND source_id=?",
                               invoice['supplier_invoice_id'])
    send(api_post, f'finance/obligations/{obligation}/settle', {'amount': 2000, 'channel': 'bank_transfer'})
    data = client.get('/api/finance').get_json()
    balance = next(item for item in data['obligations'] if item['financial_obligation_id'] == obligation)
    assert (Decimal(balance['open_amount']), Decimal(balance['settled_amount'])) == (3000, 2000)
    assert all(item['counterparty_name'] != balance['counterparty_name'] for item in data['expenses'])

    shipment = send(api_post, 'shipments', {'direction': 'incoming', 'carrier': 'Test taşıyıcısı', 'tracking_number': uuid4().hex,
                                            'source_type': 'goods_receipt', 'source_id': second, 'freight_cost': 25})['shipment_id']
    path = f'shipments/{shipment}/complete'
    assert send(api_post, path, {})['status'] == 'delivered'
    assert send(api_post, path, {})['status'] == 'delivered'
    assert tuple(balances(product).values()) == (10, 0, 10, 0)
    with transaction() as db:
        assert db.scalar('SELECT COUNT(*) FROM dbo.expenses WHERE document_number=?', f'SEVK-{shipment}') == 1


def test_stock_count_and_defective_writeoff_are_auditable(api_post):
    product, supplier = product_and_supplier(api_post, 0)
    receive(api_post, product, supplier, 8)
    count = send(api_post, 'stock-counts', {'location': 'WAREHOUSE', 'lines': [
        {'product_id': product, 'counted_quantity': 7, 'reason': 'Fiziksel sayım farkı'},
    ]})['stock_count_id']
    send(api_post, f'stock-counts/{count}/approve', {})
    send(api_post, 'stock/defective', {'product_id': product, 'quantity': 2, 'from_location': 'WAREHOUSE', 'reason': 'Hasarlı'})
    before = balances(product)
    assert tuple(before.values()) == (5, 0, 5, 2)
    fire = {'product_id': product, 'quantity': 2, 'reason': 'Kullanılamaz'}
    key = str(uuid4())
    first = send(api_post, 'stock/write-offs', fire, key)
    assert send(api_post, 'stock/write-offs', fire, key) == first
    assert tuple(balances(product).values()) == (5, 0, 5, 0)
    with transaction() as db:
        line = db.one('''SELECT m.unit_cost, m.quantity FROM dbo.stock_movements m WHERE m.stock_movement_id=?''', first['stock_movement_id'])
        assert line['unit_cost'] * line['quantity'] == Decimal(1000)
        assert db.scalar('''SELECT COUNT(*) FROM dbo.expenses WHERE document_number=? AND expense_period=? AND amount=1000''',
                         f'FIRE-{first["stock_movement_id"]}', today()) == 1

    send(api_post, f'stock-counts/{count}/cancel', {'reason': 'Yeniden sayım'})
    assert tuple(balances(product).values()) == (6, 0, 6, 0)
    with transaction() as db:
        assert db.scalar('''SELECT COUNT(*) FROM dbo.stock_movements
                            WHERE reference_type='stock_count' AND reference_id=? AND reversal_of_movement_id IS NOT NULL''', count) == 1
