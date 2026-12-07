"""Finance acceptance tests using the configured isolated SQL Server database."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from conftest import post, signed_client
from erp.common import today
from erp.db import transaction


def ok(response):
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def funds(report, channel):
    return next(row for row in report["channels"] if row["payment_channel"] == channel)


def as_money(value):
    return Decimal(value)


def lookup_category(name):
    with transaction() as db:
        return db.scalar("SELECT expense_category_id FROM dbo.expense_categories WHERE name = ?", name)


def supplier(api_post):
    return ok(api_post("/api/finance/counterparties", {
        "type": "supplier", "name": f"Test Tedarikçi {uuid4().hex[:10]}",
    }))["supplier_id"]


def stocked_product(price, cost=0, quantity=1):
    # Prepare inventory without coupling report tests to a purchasing form.
    with transaction() as db:
        code = f"FIN-TEST-{uuid4().hex}"
        product_id = db.scalar(
            """INSERT dbo.products (stock_code, name, purchase_cost, sale_price)
               OUTPUT INSERTED.product_id VALUES (?, ?, ?, ?)""",
            code, code, cost, price,
        )
        db.execute(
            """INSERT dbo.inventory_balances (product_id, location_id, quantity)
               SELECT ?, location_id, ? FROM dbo.stock_locations WHERE location_code = 'DISPLAY'""",
            product_id, quantity,
        )
        return product_id


def test_expense_period_and_partial_payment_share_one_plan(client, api_post):
    december = "/api/reports?start=2022-12-01&end=2022-12-31"
    january = "/api/reports?start=2023-01-01&end=2023-01-31"
    before_expense = as_money(ok(client.get(december))["summary"]["operating_expenses"])
    before_bank = as_money(funds(ok(client.get(january)), "bank_transfer")["outgoing"])
    party_id = supplier(api_post)
    entry = ok(api_post("/api/finance/entries", {
        "type": "expense", "category_id": lookup_category("Elektrik / Su / Doğalgaz"),
        "description": "Test Aralık elektrik faturası", "document_date": "2022-12-14",
        "period_date": "2022-12-01", "due_date": "2023-01-12", "amount": "1500",
        "mode": "deferred", "counterparty_id": party_id,
    }))
    oid = entry["financial_obligation_id"]
    obligations_url = f"/api/finance/obligations/{oid}/settle"
    payment = {"channel": "bank_transfer", "amount": "500", "paid_at": "2023-01-13"}
    key = str(uuid4())
    first = ok(api_post(obligations_url, payment, key))
    assert first == ok(api_post(obligations_url, payment, key))
    assert as_money(first["open_amount"]) == 1000
    assert first["status"] == "partial"
    plan_id = first["planned_cashflow_id"]
    calendar = ok(client.get("/api/calendar?month=2023-01"))
    event = next(row for row in calendar["overdue"] if row.get("planned_cashflow_id") == plan_id)
    assert event["status"] == "partial" and as_money(event["open_amount"]) == 1000

    settled = ok(api_post(f"/api/finance/plans/{plan_id}/settle", {
        **payment, "amount": "1000", "paid_at": "2023-01-19",
    }))
    assert as_money(settled["open_amount"]) == 0 and settled["status"] == "paid"
    assert as_money(ok(client.get(december))["summary"]["operating_expenses"]) - before_expense == 1500
    assert as_money(funds(ok(client.get(january)), "bank_transfer")["outgoing"]) - before_bank == 1500
    with transaction() as db:
        assert db.scalar(
            "SELECT COUNT(*) FROM dbo.cashflow_settlements WHERE planned_cashflow_id = ?", plan_id
        ) == 2


def test_deferred_sale_collection_is_not_revenue(client, api_post):
    sale_date = today() - timedelta(days=2)
    collection_date = sale_date + timedelta(days=1)
    sales_url = f"/api/reports?start={sale_date}&end={sale_date}"
    collections_url = f"/api/reports?start={collection_date}&end={collection_date}"
    before_first = ok(client.get(sales_url))
    before_next = ok(client.get(collections_url))
    product_id = stocked_product(2000, 600)
    buyer = ok(api_post("/api/finance/counterparties", {
        "type": "customer", "name": f"Test Müşteri {uuid4().hex[:10]}",
    }))["customer_id"]
    sale = ok(api_post("/api/sales", {
        "lines": [{"product_id": product_id, "quantity": 1}],
        "payments": [{"channel": "credit_card", "amount": "500"}],
        "customer_id": buyer, "sale_date": sale_date.isoformat(),
        "due_date": collection_date.isoformat(),
    }))
    assert as_money(sale["open_amount"]) == 1500
    with transaction() as db:
        oid = db.scalar(
            "SELECT financial_obligation_id FROM dbo.financial_obligations WHERE source_type = 'sale' AND source_id = ?",
            sale["sale_id"],
        )
    assert as_money(ok(api_post(f"/api/finance/obligations/{oid}/settle", {
        "channel": "bank_transfer", "amount": "1500", "paid_at": collection_date.isoformat(),
    }))["open_amount"]) == 0
    after_first = ok(client.get(sales_url))
    after_next = ok(client.get(collections_url))
    assert as_money(after_first["summary"]["sales_revenue"]) - as_money(before_first["summary"]["sales_revenue"]) == 2000
    assert as_money(after_next["summary"]["sales_revenue"]) == as_money(before_next["summary"]["sales_revenue"])
    assert as_money(funds(after_next, "bank_transfer")["incoming"]) - as_money(
        funds(before_next, "bank_transfer")["incoming"]
    ) == 1500


def test_drawer_balance_uses_cash_only(api_post):
    open_result = ok(api_post("/api/finance/register/open", {"opening_cash": "300"}))
    session = open_result["register_session_id"]
    try:
        cash_item = stocked_product(800)
        card_item = stocked_product(500)
        for product_id, channel, amount in [(cash_item, "cash", "800"), (card_item, "credit_card", "500")]:
            ok(api_post("/api/sales", {
                "lines": [{"product_id": product_id, "quantity": 1}],
                "payments": [{"channel": channel, "amount": amount}],
            }))
        ok(api_post("/api/finance/entries", {
            "type": "expense", "category_id": lookup_category("Diğer"), "description": "Test nakit gider",
            "amount": "100", "mode": "now", "channel": "cash",
        }))
        closed = ok(api_post("/api/finance/register/close", {"counted_cash": "980", "note": "Sayım farkı"}))
        assert closed["register_session_id"] == session
        assert as_money(closed["expected_cash"]) == 1000
        assert as_money(closed["difference"]) == -20
    finally:
        with transaction() as db:
            still_open = db.scalar(
                "SELECT 1 FROM dbo.register_sessions WHERE register_session_id = ? AND closed_at IS NULL", session
            )
        if still_open:
            api_post("/api/finance/register/close", {"counted_cash": "0", "note": "Test temizliği"})


def test_recurrences_and_operation_completion_do_not_move_cash(client, api_post):
    title = f"Test Kira {uuid4().hex}"
    rule = ok(api_post("/api/calendar/recurrences", {
        "type": "payment", "description": title, "amount": "5000",
        "due_day": 31, "start_date": "2024-01-01", "end_date": "2024-03-31",
    }))
    assert rule["created"] == 3
    for _ in range(2):
        assert ok(api_post("/api/calendar/recurrences/generate", {"month": "2024-02"}))["created"] == 0
    feb = ok(client.get("/api/calendar?month=2024-02"))
    occurrence = [item for item in feb["events"] if item["description"] == title]
    assert len(occurrence) == 1 and occurrence[0]["due_date"] == "2024-02-29"
    assert occurrence[0]["financial_obligation_id"] is None
    rejected = api_post(f"/api/finance/plans/{occurrence[0]['planned_cashflow_id']}/settle", {
        "amount": "5000", "channel": "bank_transfer",
    })
    assert rejected.status_code == 409
    task = ok(api_post("/api/calendar/plans", {
        "type": "task", "task_type": "display", "description": f"Vitrin {title}",
        "due_date": today().isoformat(),
    }))
    key = str(uuid4())
    url = f"/api/calendar/plans/{task['planned_cashflow_id']}/complete"
    completed = ok(api_post(url, {}, key))
    assert completed["status"] == "completed"
    assert completed == ok(api_post(url, {}, key))
    with transaction() as db:
        assert db.scalar(
            "SELECT COUNT(*) FROM dbo.cashflow_settlements WHERE planned_cashflow_id IN (?, ?)",
            occurrence[0]["planned_cashflow_id"], task["planned_cashflow_id"],
        ) == 0


def test_simultaneous_payments_cannot_exceed_open_balance(app, admin, api_post):
    entry = ok(api_post("/api/finance/entries", {
        "type": "expense", "category_id": lookup_category("Diğer"), "description": "Test eşzamanlı ödeme",
        "due_date": today().isoformat(), "amount": "1000", "mode": "deferred",
        "counterparty_id": supplier(api_post),
    }))
    oid = entry["financial_obligation_id"]
    url = f"/api/finance/obligations/{oid}/settle"

    def pay():
        return post(signed_client(app, admin), url, {"amount": "1000", "channel": "bank_transfer"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(pay) for _ in range(2)]
        assert sorted(future.result(timeout=20) for future in futures) == [200, 409]
    with transaction() as db:
        assert db.scalar(
            "SELECT SUM(amount) FROM dbo.financial_settlement_allocations WHERE financial_obligation_id = ?", oid
        ) == 1000


def test_pos_transfer_commission_and_reversal(client, api_post):
    report_url = "/api/reports?start=2021-11-19&end=2021-11-19"
    before = ok(client.get(report_url))
    transaction_data = {
        "from_channel": "credit_card", "to_channel": "bank_transfer", "amount": "1000",
        "commission": "20", "paid_at": "2021-11-19",
    }
    key = str(uuid4())
    transfer = ok(api_post("/api/finance/transfers", transaction_data, key))
    assert transfer == ok(api_post("/api/finance/transfers", transaction_data, key))
    after = ok(client.get(report_url))
    assert as_money(funds(after, "credit_card")["outgoing"]) - as_money(funds(before, "credit_card")["outgoing"]) == 1000
    assert as_money(funds(after, "bank_transfer")["net"]) - as_money(funds(before, "bank_transfer")["net"]) == 980
    assert as_money(after["summary"]["operating_expenses"]) - as_money(before["summary"]["operating_expenses"]) == 20
    assert after["summary"]["sales_revenue"] == before["summary"]["sales_revenue"]
    with transaction() as db:
        assert db.scalar(
            "SELECT COUNT(*) FROM dbo.cash_movements WHERE reference_type = 'account_transfer' AND reference_id = ?",
            transfer["account_transfer_id"],
        ) == 2

    entry = ok(api_post("/api/finance/entries", {
        "type": "expense", "category_id": lookup_category("Diğer"),
        "description": "Ters kayıt testi", "amount": "100", "mode": "deferred",
        "counterparty_id": supplier(api_post), "due_date": today().isoformat(),
    }))
    oid = entry["financial_obligation_id"]
    paid = ok(api_post(f"/api/finance/obligations/{oid}/settle", {"amount": "100", "channel": "debit_card"}))
    reversal = {"reason": "Tekrar edilen ödeme", "refunded": True}
    eurl = f"/api/finance/entries/expense/{entry['expense_id']}/reverse"
    assert api_post(eurl, reversal).status_code == 409
    ok(api_post(f"/api/finance/settlements/{paid['financial_settlement_id']}/reverse", reversal))
    assert ok(api_post(eurl, {"reason": "Belge iptali"}))["status"] == "reversed"
    finance = ok(client.get("/api/finance"))
    obligation = next(row for row in finance["obligations"] if row["financial_obligation_id"] == oid)
    assert obligation["plan_status"] == "cancelled" and as_money(obligation["open_amount"]) == 0


def test_reminder_confirm_document_and_protect_cashier_fields(app, client, api_post, make_user):
    tag = uuid4().hex
    reminder = ok(api_post("/api/calendar/plans", {
        "type": "payment", "description": f"Test plan {tag}", "due_date": today().isoformat(),
    }))
    plan_id = reminder["planned_cashflow_id"]
    entry = ok(api_post("/api/finance/entries", {
        "type": "expense", "category_id": lookup_category("Diğer"), "description": f"Test evrak {tag}",
        "amount": "50", "mode": "deferred", "plan_id": plan_id, "counterparty_id": supplier(api_post),
    }))
    linked = next(row for row in ok(client.get("/api/finance"))["plans"] if row["planned_cashflow_id"] == plan_id)
    assert linked["financial_obligation_id"] == entry["financial_obligation_id"]
    assert len([row for row in ok(client.get("/api/finance"))["plans"]
                if row["financial_obligation_id"] == entry["financial_obligation_id"]]) == 1
    document = next(
        row for row in ok(client.get("/api/finance/documents"))["documents"]
        if row["reference_type"] == "expense" and row["reference_id"] == entry["expense_id"]
    )
    assert document["delivery_status"] == "missing"
    url = f"/api/finance/documents/{document['document_id']}"
    assert ok(api_post(url, {"delivery_status": "ready", "document_number": tag}, method="PATCH"))[
        "delivery_status"
    ] == "ready"
    assert ok(api_post(url, {"delivery_status": "delivered", "received_by": "Muhasebe"}, method="PATCH"))[
        "delivery_status"
    ] == "delivered"
    cashier = signed_client(app, make_user("cashier"))
    assert cashier.get("/api/reports").status_code == 403
    assert cashier.get("/api/finance").status_code == 403
    assert "summary" not in ok(cashier.get("/api/dashboard"))
