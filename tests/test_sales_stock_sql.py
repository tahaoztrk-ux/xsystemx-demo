from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest

from conftest import post, signed_client
from erp.common import today
from erp.db import transaction


pytestmark = pytest.mark.integration


def data(response):
    assert response.status_code in (200, 201), response.get_json()
    return response.get_json()


def create_stock(api_post, *, price, cost=600, units=1):
    name = f'Satış testi {uuid4().hex}'
    product = {'name': name, 'stock_code': name, 'sale_price': price, 'display_target': units}
    product_id = data(api_post('/api/products', product))['product_id']
    supplier_id = data(api_post('/api/suppliers', {'name': name}))['supplier_id']
    data(api_post('/api/goods-receipts', {
        'supplier_id': supplier_id, 'lines': [{'product_id': product_id, 'quantity': units, 'unit_cost': cost}],
    }))
    data(api_post('/api/display/complete', {'product_ids': [product_id]}))
    return product_id, product


def sell(api_post, product_id, price, *, quantity=1, discount=0, second=None):
    payments = [{'channel': 'credit_card', 'amount': price}]
    if second:
        payments.append(second)
    return data(api_post('/api/sales', {
        'lines': [{'product_id': product_id, 'quantity': quantity, 'discount_amount': discount}], 'payments': payments,
    }))


def sql_product(product_id):
    with transaction() as db:
        return db.one('SELECT * FROM dbo.v_product_stock WHERE product_id=?', product_id)


def test_frozen_cost_price_and_cashier_acl(api_post, client, app, make_user):
    product_id, product = create_stock(api_post, price=1100)
    sale = sell(api_post, product_id, 1000, discount=100)
    data(api_post(f'/api/products/{product_id}', {**product, 'sale_price': 1600}))
    second_supplier = data(api_post('/api/suppliers', {'name': f'Yeni {uuid4().hex}'}))['supplier_id']
    data(api_post('/api/goods-receipts', {
        'supplier_id': second_supplier, 'lines': [{'product_id': product_id, 'quantity': 1, 'unit_cost': 950}],
    }))
    sale_path = f'/api/sales/{sale["sale_id"]}'
    line = data(client.get(sale_path))['lines'][0]
    assert Decimal(line['taxable_amount']) == 1000
    assert Decimal(line['unit_cost_at_sale']) == 600
    assert Decimal(line['taxable_amount']) - Decimal(line['unit_cost_at_sale']) == 400
    cashier = signed_client(app, make_user('cashier'))
    product_row = data(cashier.get('/api/products', query_string={'q': product['stock_code']}))[0]
    assert not {'purchase_cost', 'last_purchase_cost', 'profit'} & product_row.keys()
    assert 'unit_cost_at_sale' not in data(cashier.get(sale_path))['lines'][0]
    assert cashier.get(f'/api/products/{product_id}/movements').status_code == 403


def test_quote_rounds_each_line_and_price_changes_leave_stock_intact(api_post):
    first, first_product = create_stock(api_post, price='10.0050')
    second, _ = create_stock(api_post, price='10.0050')
    lines = [{'product_id': item, 'quantity': 1} for item in (first, second)]
    quoted = data(api_post('/api/sales/quote', {'lines': lines}))
    assert Decimal(quoted['total_amount']) == Decimal('20.02')
    assert sql_product(first)['display_quantity'] == 1
    data(api_post(f'/api/products/{first}', {**first_product, 'sale_price': 12}))
    response = api_post('/api/sales', {'lines': lines, 'expected_total': quoted['total_amount'],
                                      'payments': [{'channel': 'credit_card', 'amount': quoted['total_amount']}]})
    assert response.status_code == 409
    assert sql_product(first)['display_quantity'] == sql_product(second)['display_quantity'] == 1


def test_partial_refunds_totals_defective_and_card_channel(api_post, client):
    product_id, _ = create_stock(api_post, price=100, units=3)
    sale = sell(api_post, product_id, 290, quantity=3, discount=10)
    sale_path = f'/api/sales/{sale["sale_id"]}'
    line_id = data(client.get(sale_path))['lines'][0]['sale_line_id']
    key = str(uuid4())
    first = {'reason': 'Kısmi iade', 'lines': [{'sale_line_id': line_id, 'quantity': 2}], 'payment_completed': True}
    first_return = data(api_post(f'{sale_path}/returns', first, key))
    assert data(api_post(f'{sale_path}/returns', first, key)) == first_return
    second_return = data(api_post(f'{sale_path}/returns', {
        'reason': 'Hasarlı', 'lines': [{'sale_line_id': line_id, 'quantity': 1, 'condition': 'damaged'}],
    }))
    assert Decimal(first_return['refund_amount']) + Decimal(second_return['refund_amount']) == 290
    assert second_return['payments'][0]['status'] == 'pending'
    payment = second_return['payments'][0]
    data(api_post(f'/api/sales/refunds/{payment["sale_return_payment_id"]}/complete', {'external_reference': 'TEST-POS'}))
    assert api_post(f'{sale_path}/returns', first).status_code == 409
    balances = sql_product(product_id)
    assert balances['defective_quantity'] == 1
    assert balances['sellable_quantity'] == 2
    with transaction() as db:
        related = db.all('''
            SELECT direction,payment_channel,amount FROM dbo.cash_movements
            WHERE reference_type='sale_return' AND reference_id IN (?, ?)
        ''', first_return['sale_return_id'], second_return['sale_return_id'])
    assert len(related) == 2
    assert {receipt['payment_channel'] for receipt in related} == {'credit_card'}
    assert all(receipt['direction'] == 'O' for receipt in related)
    assert sum(receipt['amount'] for receipt in related) == 290


@pytest.mark.parametrize('new_price,expected_in,expected_out', [(1250, 250, 0), (800, 0, 200), (1000, 0, 0)])
def test_exchange_moves_only_price_difference(api_post, client, new_price, expected_in, expected_out):
    original_product, _ = create_stock(api_post, price=1000)
    replacement, _ = create_stock(api_post, price=new_price)
    sale = sell(api_post, original_product, 1000)
    sale_path = f'/api/sales/{sale["sale_id"]}'
    line_id = data(client.get(sale_path))['lines'][0]['sale_line_id']
    result = data(api_post(f'{sale_path}/exchange', {
        'reason': 'Beden değişimi', 'lines': [{'sale_line_id': line_id, 'quantity': 1}],
        'new_lines': [{'product_id': replacement, 'quantity': 1}], 'channel': 'credit_card', 'payment_completed': True,
    }))
    assert Decimal(result['paid_difference']) == expected_in
    assert Decimal(result['refunded_difference']) == expected_out
    with transaction() as db:
        movements = db.all('''
            SELECT direction, amount FROM dbo.cash_movements
            WHERE (reference_type='sale_return' AND reference_id=?) OR (reference_type='sale' AND reference_id=?)
        ''', result['sale_return_id'], result['sale_id'])
    assert sum(row['amount'] for row in movements if row['direction'] == 'I') == expected_in
    assert sum(row['amount'] for row in movements if row['direction'] == 'O') == expected_out
    assert data(client.get(f'/api/sales/{result["sale_id"]}'))['exchange_id'].lower() == result['exchange_id'].lower()
    assert sql_product(replacement)['sellable_quantity'] == 0
    assert sql_product(original_product)['sellable_quantity'] == 1


def test_exchange_without_replacement_rolls_back(api_post, client):
    original_product, _ = create_stock(api_post, price=1000)
    replacement, _ = create_stock(api_post, price=1250)
    sold = sell(api_post, original_product, 1000)
    sell(api_post, replacement, 1250)
    path = f'/api/sales/{sold["sale_id"]}'
    line_id = data(client.get(path))['lines'][0]['sale_line_id']
    refused = api_post(f'{path}/exchange', {
        'reason': 'Beden değişimi', 'lines': [{'sale_line_id': line_id, 'quantity': 1}],
        'new_lines': [{'product_id': replacement, 'quantity': 1}], 'channel': 'credit_card',
    })
    assert refused.status_code == 409
    assert data(client.get(path))['returns'] == []
    assert sql_product(original_product)['sellable_quantity'] == 0


def test_exchange_failure_after_inserts_rolls_back_all_records(api_post, client):
    original, _ = create_stock(api_post, price=1000)
    replacement, _ = create_stock(api_post, price=1250)
    sale = sell(api_post, original, 1000)
    path = f'/api/sales/{sale["sale_id"]}'
    line = data(client.get(path))['lines'][0]
    response = api_post(f'{path}/exchange', {
        'lines': [{'sale_line_id': line['sale_line_id'], 'quantity': 1}],
        'new_lines': [{'product_id': replacement, 'quantity': 1}],
        'reason': 'Tahsilat kanalı eksik',
    })
    assert response.status_code == 400
    assert data(client.get(path))['returns'] == []
    assert sql_product(original)['sellable_quantity'] == 0
    assert sql_product(replacement)['sellable_quantity'] == 1
    with transaction() as db:
        assert db.scalar('SELECT COUNT(*) FROM dbo.sale_lines WHERE product_id=?', replacement) == 0


def test_last_product_concurrent_sale(api_post, app, make_user):
    product_id, _ = create_stock(api_post, price=1000)
    users = [make_user('cashier'), make_user('cashier')]
    barrier = Barrier(2)

    def race(person):
        client = signed_client(app, person)
        barrier.wait(timeout=10)
        return post(client, '/api/sales', {
            'lines': [{'product_id': product_id, 'quantity': 1}],
            'payments': [{'channel': 'credit_card', 'amount': 1000}],
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(race, users))
    assert sorted(response.status_code for response in outcomes) == [200, 409]
    assert sql_product(product_id)['sellable_quantity'] == 0


def test_inspection_only_moves_stock_once_on_resolution(api_post, client, admin):
    product_id, _ = create_stock(api_post, price=1000)
    sale = sell(api_post, product_id, 1000)
    path = f'/api/sales/{sale["sale_id"]}'
    line_id = data(client.get(path))['lines'][0]['sale_line_id']
    inspection = data(api_post('/api/inspections', {
        'sale_line_id': line_id, 'quantity': 1, 'reason': 'Dikiş incelemesi',
        'responsible_user_id': admin['user_id'], 'due_date': (today() + timedelta(days=2)).isoformat(),
    }))
    assert sql_product(product_id)['sellable_quantity'] == 0
    assert Decimal(data(client.get(path))['lines'][0]['returnable_quantity']) == 0
    resolution = {'accepted': True, 'reason': 'Kusur doğrulandı', 'condition': 'damaged'}
    key = str(uuid4())
    outcome = f'/api/inspections/{inspection["inspection_id"]}/resolve'
    resolved = data(api_post(outcome, resolution, key))
    assert data(api_post(outcome, resolution, key)) == resolved
    assert api_post(outcome, resolution).status_code == 409
    assert sql_product(product_id)['defective_quantity'] == 1
    assert sql_product(product_id)['sellable_quantity'] == 0
