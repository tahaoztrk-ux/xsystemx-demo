from contextlib import closing
from decimal import Decimal
from uuid import uuid4

import pyodbc
import pytest

from erp.db import connect, transaction
from kurulum import ROOT, execute_script, install, seed


pytestmark = pytest.mark.integration


@pytest.fixture(scope='module')
def schema_db(test_database):
    seed(test_database)
    return test_database


def test_schema_and_seed_repeat_preserve_existing_records(schema_db):
    code = f'TEST-SCHEMA-{uuid4().hex}'
    view_role = f'test_view_{uuid4().hex}'
    with transaction(schema_db) as db:
        product_id = db.scalar(
            '''INSERT dbo.products (stock_code, name, sale_price, purchase_cost, display_target)
               OUTPUT INSERTED.product_id VALUES (?, N'Şema test kaydı', 23.45, 12.30, 4)''',
            code,
        )
        location_id = db.scalar("SELECT location_id FROM dbo.stock_locations WHERE location_code = 'WAREHOUSE'")
        db.execute(
            'INSERT dbo.inventory_balances (product_id, location_id, quantity, unit_cost) VALUES (?, ?, 7, 12.30)',
            product_id, location_id,
        )
        db.execute(f'CREATE ROLE [{view_role}]')
        db.execute(f'GRANT SELECT ON OBJECT::dbo.v_product_stock TO [{view_role}]')
        view_id = db.scalar("SELECT OBJECT_ID(N'dbo.v_product_stock')")

    def demo_stock(db):
        return db.all(
            '''SELECT stock_code, warehouse_quantity, display_quantity, defective_quantity
               FROM dbo.v_product_stock WHERE stock_code IN (N'DEMO-TS-BEYAZ-M', N'DEMO-SWEAT') ORDER BY stock_code''',
        )

    try:
        with transaction(schema_db) as db:
            before = demo_stock(db)
        assert len(before) == 2

        install(schema_db)
        seed(schema_db)
        seed(schema_db)

        with transaction(schema_db) as db:
            preserved = db.one(
                '''SELECT purchase_cost, sale_price, display_target, warehouse_quantity
                   FROM dbo.v_product_stock WHERE product_id = ? AND stock_code = ?''',
                product_id, code,
            )
            assert preserved == {
                'purchase_cost': Decimal('12.30'), 'sale_price': Decimal('23.45'),
                'display_target': Decimal('4'), 'warehouse_quantity': Decimal('7'),
            }
            assert demo_stock(db) == before
            assert db.scalar("SELECT COUNT(*) FROM dbo.demo_seed_runs WHERE seed_name = 'retail-v1'") == 1
            assert db.scalar("SELECT COUNT(*) FROM dbo.sales WHERE receipt_number = N'DEMO-FIS-001'") == 1
            assert db.scalar("SELECT COUNT(*) FROM dbo.users WHERE username = N'__demo_seed__' AND is_active = 0") == 1
            assert db.scalar("SELECT OBJECT_ID(N'dbo.v_product_stock')") == view_id
            assert db.scalar(
                '''SELECT COUNT(*) FROM sys.database_permissions
                   WHERE class = 1 AND major_id = ? AND permission_name = 'SELECT' AND state = 'G'
                     AND grantee_principal_id = DATABASE_PRINCIPAL_ID(?)''',
                view_id, view_role,
            ) == 1
    finally:
        with transaction(schema_db) as db:
            db.execute('DELETE FROM dbo.inventory_balances WHERE product_id = ?', product_id)
            db.execute('DELETE FROM dbo.products WHERE product_id = ? AND stock_code = ?', product_id, code)
            db.execute(f'DROP ROLE [{view_role}]')


def test_demo_seed_preserves_a_balance_changed_since_first_run(schema_db):
    script = (ROOT / 'seed_demo.sql').read_text(encoding='utf-8-sig')
    with closing(connect(schema_db)) as connection, closing(connection.cursor()) as cursor:
        try:
            cursor.execute(
                '''UPDATE b SET b.quantity = b.quantity + 1
                   OUTPUT INSERTED.product_id, INSERTED.location_id, INSERTED.quantity
                   FROM dbo.inventory_balances b JOIN dbo.products p ON p.product_id = b.product_id
                   JOIN dbo.stock_locations l ON l.location_id = b.location_id
                   WHERE p.stock_code = N'DEMO-TS-BEYAZ-M' AND l.location_code = 'WAREHOUSE' ''',
            )
            product_id, location_id, changed_quantity = cursor.fetchone()
            execute_script(connection, script)
            observed_quantity = cursor.execute(
                'SELECT quantity FROM dbo.inventory_balances WHERE product_id = ? AND location_id = ?',
                product_id, location_id,
            ).fetchone()[0]
            assert observed_quantity == changed_quantity
        finally:
            connection.rollback()


def test_database_rejects_negative_stock(schema_db):
    with pytest.raises(pyodbc.IntegrityError, match='CK_inventory_balances_quantity'):
        with transaction(schema_db) as db:
            db.execute(
                '''UPDATE b SET b.quantity = -1
                   FROM dbo.inventory_balances b JOIN dbo.products p ON p.product_id = b.product_id
                   JOIN dbo.stock_locations l ON l.location_id = b.location_id
                   WHERE p.stock_code = N'DEMO-TS-BEYAZ-M' AND l.location_code = 'WAREHOUSE' ''',
            )


def test_database_rejects_duplicate_recurrence_key(schema_db):
    key = f'test-monthly-{uuid4().hex}'
    with pytest.raises(pyodbc.IntegrityError, match='UX_planned_cashflows_recurrence'):
        with transaction(schema_db) as db:
            db.execute(
                '''INSERT dbo.planned_cashflows (flow_type, description, due_date, recurrence_key, created_by)
                   SELECT 'task', N'Şema testi', CONVERT(date, SYSUTCDATETIME()), ?, user_id
                   FROM dbo.users WHERE username = N'__demo_seed__' ''',
                key,
            )
            db.execute(
                '''INSERT dbo.planned_cashflows (flow_type, description, due_date, recurrence_key, created_by)
                   SELECT 'task', N'Şema testi', CONVERT(date, SYSUTCDATETIME()), ?, user_id
                   FROM dbo.users WHERE username = N'__demo_seed__' ''',
                key,
            )
    with transaction(schema_db) as db:
        assert db.scalar('SELECT COUNT(*) FROM dbo.planned_cashflows WHERE recurrence_key = ?', key) == 0


def test_database_rejects_cash_movement_with_wrong_channel(schema_db):
    with pytest.raises(pyodbc.IntegrityError, match='FK_cash_movements_account_channel'):
        with transaction(schema_db) as db:
            db.execute(
                '''INSERT dbo.cash_movements (cash_account_id, direction, amount, movement_at, reference_type,
                                              payment_channel, idempotency_key, user_id)
                   SELECT a.cash_account_id, 'I', 10, SYSUTCDATETIME(), 'test', 'credit_card', ?, u.user_id
                   FROM dbo.cash_accounts a CROSS JOIN dbo.users u
                   WHERE a.account_code = 'CASH' AND u.username = N'__demo_seed__' ''',
                str(uuid4()),
            )
