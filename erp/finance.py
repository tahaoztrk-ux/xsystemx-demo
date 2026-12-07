"""Finance, reports and calendar HTTP routes."""

from datetime import timedelta

from flask import Blueprint, abort, request

from .auth import can, require
from .common import DomainError, day, now_utc, payload_json, run_operation, today
from .db import transaction
from .finance_entries import (
    close_register, contact, money_field, occurred_at, open_register, optional_day, post_entry,
    post_transfer, record_id, register_state, reverse_entry, reverse_settlement, settle_obligation,
    text_field,
)
from .finance_reports import channel_totals, date_bounds, obligations, report, report_range
from .planning import TASK_LABELS, calendar_events, materialize, month_due, month_start, next_month, plan_rows


bp = Blueprint("finance_api", __name__, url_prefix="/api")

REFERENCE_LOOKUP = {
    "sale": "SELECT 1 FROM dbo.sales WHERE sale_id = ?",
    "supplier_invoice": "SELECT 1 FROM dbo.supplier_invoices WHERE supplier_invoice_id = ?",
    "supplier_return": "SELECT 1 FROM dbo.supplier_returns WHERE supplier_return_id = ?",
    "purchase_order": "SELECT 1 FROM dbo.purchase_orders WHERE purchase_order_id = ?",
    "goods_receipt": "SELECT 1 FROM dbo.goods_receipts WHERE goods_receipt_id = ?",
    "shipment": "SELECT 1 FROM dbo.shipments WHERE shipment_id = ?",
    "expense": "SELECT 1 FROM dbo.expenses WHERE expense_id = ?",
    "income": "SELECT 1 FROM dbo.incomes WHERE income_id = ?",
    "document": "SELECT 1 FROM dbo.documents WHERE document_id = ?",
    "stock_count": "SELECT 1 FROM dbo.stock_counts WHERE stock_count_id = ?",
    "product": "SELECT 1 FROM dbo.products WHERE product_id = ?",
    "inspection": "SELECT 1 FROM dbo.sale_inspections WHERE inspection_id = ?",
    "cash_movement": "SELECT 1 FROM dbo.cash_movements WHERE cash_movement_id = ?",
}

DOCUMENT_TYPES = ("invoice", "delivery_note", "receipt", "payment_proof", "other")
DOCUMENT_STATES = ("missing", "ready", "delivered")


def reference(db, source_type, source_id):
    source_id = record_id(source_id, "Bağlı işlem")
    if not source_type and source_id is None:
        return None, None
    sql = REFERENCE_LOOKUP.get(source_type) if isinstance(source_type, str) else None
    if not sql or source_id is None or not db.scalar(sql, source_id):
        raise DomainError("Bağlı işlem bulunamadı.", 404)
    return source_type, source_id


def party_rows(db, kind):
    if kind == "customer":
        return db.all(
            """SELECT customer_id AS id, customer_id, name, phone, email, is_active
               FROM dbo.customers ORDER BY name, customer_id"""
        )
    return db.all(
        """SELECT supplier_id AS id, supplier_id, name, phone, email, tax_number, is_active
           FROM dbo.suppliers ORDER BY name, supplier_id"""
    )


def document_rows(db, start, end):
    return db.all(
        """SELECT d.document_id, d.document_type, d.document_number, d.document_date, d.period_date,
                  d.counterparty_type, d.counterparty_id, d.reference_type, d.reference_id,
                  d.delivery_status, d.delivery_due_date, d.delivered_at, d.received_by,
                  COALESCE(c.name, s.name) AS counterparty_name
           FROM dbo.documents AS d
           LEFT JOIN dbo.customers AS c ON d.counterparty_type = 'customer' AND c.customer_id = d.counterparty_id
           LEFT JOIN dbo.suppliers AS s ON d.counterparty_type = 'supplier' AND s.supplier_id = d.counterparty_id
           WHERE COALESCE(d.period_date, d.document_date, d.delivery_due_date, ?) BETWEEN ? AND ?
           ORDER BY d.delivery_due_date, d.document_id DESC""",
        today(), start, end,
    )


@bp.get("/finance")
@require("finance.read")
def finance_view():
    start, end = report_range(request.args)
    first, last = date_bounds(start, end)
    with transaction() as db:
        accounts = db.all(
            """SELECT a.cash_account_id, a.account_code, a.name, a.payment_channel,
                      COALESCE(SUM(CASE WHEN m.direction = 'I' THEN m.amount ELSE -m.amount END), 0) AS balance
               FROM dbo.cash_accounts AS a
               LEFT JOIN dbo.cash_movements AS m ON m.cash_account_id = a.cash_account_id
               WHERE a.is_active = 1
               GROUP BY a.cash_account_id, a.account_code, a.name, a.payment_channel
               ORDER BY a.cash_account_id"""
        )
        return {
            "start": start, "end": end,
            "accounts": accounts, "channels": channel_totals(db, start, end),
            "movements": db.all(
                """SELECT m.cash_movement_id, m.movement_at, m.payment_channel, m.direction, m.amount,
                          m.reference_type, m.reference_id, m.description, m.external_reference,
                          m.reversal_of_movement_id, u.display_name
                   FROM dbo.cash_movements AS m JOIN dbo.users AS u ON u.user_id = m.user_id
                   WHERE m.movement_at >= ? AND m.movement_at < ?
                   ORDER BY m.movement_at DESC, m.cash_movement_id DESC""",
                first, last,
            ),
            "obligations": obligations(db),
            "settlements": db.all(
                """SELECT s.financial_settlement_id, s.settlement_date, m.payment_channel,
                          m.amount, m.direction, m.external_reference,
                          a.financial_obligation_id, a.amount AS allocated_amount,
                          CAST(CASE WHEN r.cash_movement_id IS NULL THEN 0 ELSE 1 END AS bit) AS reversed
                   FROM dbo.financial_settlements AS s
                   JOIN dbo.cash_movements AS m ON m.cash_movement_id = s.cash_movement_id
                   JOIN dbo.financial_settlement_allocations AS a
                     ON a.financial_settlement_id = s.financial_settlement_id
                   LEFT JOIN dbo.cash_movements AS r ON r.reversal_of_movement_id = m.cash_movement_id
                   WHERE s.settlement_date >= ? AND s.settlement_date < ?
                   ORDER BY s.settlement_date DESC, s.financial_settlement_id DESC""",
                first, last,
            ),
            "plans": [p for p in plan_rows(db, start, end, open_before=today()) if p["flow_type"] != "task"],
            "expense_categories": db.all(
                """SELECT expense_category_id, expense_category_id AS id, name
                   FROM dbo.expense_categories WHERE is_active = 1 ORDER BY name"""
            ),
            "income_categories": db.all(
                """SELECT income_category_id, income_category_id AS id, name
                   FROM dbo.income_categories WHERE is_active = 1 ORDER BY name"""
            ),
            "documents": document_rows(db, start, end) if can("documents.read") else [],
            "customers": party_rows(db, "customer"),
            "suppliers": party_rows(db, "supplier"),
            "register": register_state(db),
            "expenses": db.all(
                """SELECT e.expense_id, e.description, e.document_date, e.document_number,
                          e.expense_period AS period_date, e.amount, e.status, e.due_date, e.is_operating,
                          c.name AS category_name, s.name AS counterparty_name
                   FROM dbo.expenses AS e JOIN dbo.expense_categories AS c
                     ON c.expense_category_id = e.expense_category_id
                   LEFT JOIN dbo.suppliers AS s ON s.supplier_id = e.supplier_id
                   WHERE e.expense_period BETWEEN ? AND ?
                   ORDER BY e.expense_period DESC, e.expense_id DESC""",
                start, end,
            ),
            "incomes": db.all(
                """SELECT i.income_id, i.description, i.document_date, i.document_number,
                          i.income_period AS period_date, i.amount, i.status, i.due_date, i.income_type,
                          g.name AS category_name, c.name AS counterparty_name
                   FROM dbo.incomes AS i LEFT JOIN dbo.customers AS c ON i.customer_id = c.customer_id
                   LEFT JOIN dbo.income_categories AS g ON i.income_category_id = g.income_category_id
                   WHERE i.income_period BETWEEN ? AND ?
                   ORDER BY i.income_period DESC, i.income_id DESC""",
                start, end,
            ),
        }


@bp.get("/reports")
@require("finance.report")
def reports_view():
    start, end = report_range(request.args)
    with transaction() as db:
        result = report(db, start, end)
        if not can("documents.read"):
            result.pop("missing_documents", None)
        return result


def allowed_events(db, start, end):
    return calendar_events(
        db, start, end, include_finance=can("finance.read"),
        include_stock=can("inventory.read") or can("purchase.read"),
        include_sales=can("sales.read"), include_documents=can("documents.read"),
    )


@bp.get("/dashboard")
@require("dashboard.read")
def dashboard_view():
    current = today()
    end = current + timedelta(days=7)
    with transaction() as db:
        result = report(db, current, current, details=False) if can("finance.report") else {}
        if can("products.read"):
            result["critical_stock"] = db.all(
                """SELECT product_id, stock_code, name, sellable_quantity, critical_stock
                   FROM dbo.v_product_stock WHERE is_active = 1 AND sellable_quantity <= critical_stock
                   ORDER BY sellable_quantity, name, product_id"""
            )
            result["low_stock"] = db.all(
                """SELECT product_id, name, sellable_quantity, display_quantity, warehouse_quantity, critical_stock
                   FROM dbo.v_product_stock
                   WHERE is_active = 1
                     AND sellable_quantity <= CASE WHEN critical_stock > 0 THEN critical_stock ELSE 3 END
                   ORDER BY sellable_quantity, name, product_id"""
            )
            result["display_alerts"] = db.all(
                """SELECT product_id, stock_code, name, warehouse_quantity, display_quantity, display_target,
                          display_target - display_quantity AS missing_quantity,
                          CASE WHEN warehouse_quantity < display_target - display_quantity
                               THEN warehouse_quantity ELSE display_target - display_quantity END AS available_quantity
                   FROM dbo.v_product_stock
                   WHERE is_active = 1 AND display_quantity < display_target AND warehouse_quantity > 0
                   ORDER BY missing_quantity DESC, name, product_id"""
            )
        else:
            result.update(critical_stock=[], low_stock=[], display_alerts=[])
        if can("calendar.read"):
            events = allowed_events(db, current, end)
            result["overdue"] = [row for row in events if row["overdue"]]
            result["upcoming"] = [
                row for row in events
                if current <= row["due_date"] <= end and row["status"] in ("waiting", "partial")
            ]
        else:
            result.update(overdue=[], upcoming=[])
        return result


@bp.get("/calendar")
@require("calendar.read")
def calendar_view():
    current = today()
    month = month_start(request.args.get("month") or current.strftime("%Y-%m"))
    last = next_month(month) - timedelta(days=1)
    selected = day(request.args["selected"]) if request.args.get("selected") else (
        current if current.replace(day=1) == month else month
    )
    if selected.year < 1901 or selected.year > 9998:
        raise DomainError("Seçilen gün geçersiz.")
    upcoming_end = current + timedelta(days=7)
    with transaction() as db:
        events = allowed_events(db, min(month, selected, current), max(last, upcoming_end, selected))
        return {
            "month": month.strftime("%Y-%m"), "selected": selected,
            "events": [e for e in events if month <= e["due_date"] <= last],
            "day": [e for e in events if e["due_date"] == selected],
            "upcoming": [
                e for e in events
                if current <= e["due_date"] <= upcoming_end and e["status"] in ("waiting", "partial")
            ],
            "overdue": [e for e in events if e["overdue"]],
            "recurrences": db.all(
                "SELECT * FROM dbo.recurrence_rules ORDER BY start_date DESC, recurrence_rule_id DESC"
            ) if can("finance.read") else [],
            "assignees": db.all(
                "SELECT user_id, display_name FROM dbo.users WHERE is_active = 1 ORDER BY display_name"
            ) if can("calendar.write") else [],
        }


@bp.get("/customers/lookup")
@require()
def customer_lookup():
    if not any(can(permission) for permission in ("customer.write", "sales.write", "finance.read")):
        abort(403)
    query = text_field(request.args.get("q"), "Cari araması", 200)
    with transaction() as db:
        rows = db.all(
            """SELECT TOP (50) customer_id, customer_id AS id, name
               FROM dbo.customers WHERE is_active = 1 AND (? IS NULL OR CHARINDEX(?, name) > 0)
               ORDER BY name, customer_id""",
            query, query,
        )
        return {"items": rows, "customers": rows}


@bp.get("/finance/counterparties/<kind>/<int:party_id>/statement")
@require("finance.read")
def counterparty_statement(kind, party_id):
    if kind not in ("customer", "supplier"):
        raise DomainError("Cari türü geçersiz.")
    with transaction() as db:
        party = next((row for row in party_rows(db, kind) if row["id"] == party_id), None)
        if not party:
            raise DomainError("Cari bulunamadı.", 404)
        ledger = [
            item for item in obligations(db)
            if (item["counterparty_type"], item["counterparty_id"]) == (kind, party_id)
        ]
        documents = db.all(
            """SELECT document_id, document_type, document_number, document_date, period_date,
                      reference_type, reference_id, delivery_status
               FROM dbo.documents WHERE counterparty_type = ? AND counterparty_id = ?
               ORDER BY document_date DESC, document_id DESC""",
            kind, party_id,
        ) if can("documents.read") else []
        return {"counterparty": party, "obligations": ledger, "documents": documents}


@bp.post("/finance/counterparties")
@require()
def create_counterparty():
    data = payload_json()
    kind = data.get("type")
    if kind not in ("customer", "supplier"):
        raise DomainError("Cari türü geçersiz.")
    permission = "customer.write" if kind == "customer" else "purchase.write"
    if not (can(permission) or can("finance.write")):
        abort(403)

    def create(db, _actor):
        name = text_field(data.get("name"), "Cari adı", 200, required=True)
        phone = text_field(data.get("phone"), "Telefon", 40)
        email = text_field(data.get("email"), "E-posta", 254)
        if kind == "customer":
            return db.one(
                """INSERT dbo.customers (name, phone, email)
                   OUTPUT INSERTED.customer_id, INSERTED.customer_id AS id, INSERTED.name VALUES (?, ?, ?)""",
                name, phone, email,
            )
        tax_number = text_field(data.get("tax_number"), "Vergi numarası", 40)
        return db.one(
            """INSERT dbo.suppliers (name, phone, email, tax_number)
               OUTPUT INSERTED.supplier_id, INSERTED.supplier_id AS id, INSERTED.name VALUES (?, ?, ?, ?)""",
            name, phone, email, tax_number,
        )

    return run_operation("counterparty_create", data, create)


@bp.post("/finance/entries")
@require("finance.write")
def create_entry():
    data = payload_json()
    return run_operation("finance_entry", data, lambda db, actor: post_entry(db, actor, data))


@bp.post("/finance/entries/<kind>/<int:entry_id>/reverse")
@require("finance.write", "cancel")
def cancel_entry(kind, entry_id):
    data = payload_json()
    return run_operation("finance_entry_reverse", data, lambda db, actor: reverse_entry(db, actor, data, kind, entry_id))


@bp.post("/finance/obligations/<int:obligation_id>/settle")
@require("finance.write")
def settle_finance(obligation_id):
    data = payload_json()
    return run_operation(
        "finance_settle", data, lambda db, actor: settle_obligation(db, actor, data, obligation_id=obligation_id)
    )


@bp.post("/finance/plans/<int:plan_id>/settle")
@require("finance.write")
def settle_plan(plan_id):
    data = payload_json()
    return run_operation(
        "plan_settle", data, lambda db, actor: settle_obligation(db, actor, data, plan_id=plan_id)
    )


@bp.post("/finance/settlements/<int:settlement_id>/reverse")
@require("finance.write", "cancel")
def cancel_settlement(settlement_id):
    data = payload_json()
    return run_operation(
        "finance_settlement_reverse", data, lambda db, actor: reverse_settlement(db, actor, data, settlement_id)
    )


@bp.get("/finance/register")
@require("register.write")
def get_register():
    with transaction() as db:
        return {"register": register_state(db)}


@bp.post("/finance/register/open")
@require("register.write")
def start_register():
    data = payload_json()
    return run_operation("register_open", data, lambda db, actor: open_register(db, actor, data))


@bp.post("/finance/register/close")
@require("register.write")
def end_register():
    data = payload_json()
    return run_operation("register_close", data, lambda db, actor: close_register(db, actor, data))


@bp.post("/finance/transfers")
@require("finance.write")
def create_account_transfer():
    data = payload_json()
    return run_operation("account_transfer", data, lambda db, actor: post_transfer(db, actor, data))


def _document_values(db, data, current=None):
    def value(key):
        return data[key] if key in data else (current or {}).get(key)

    document_type = value("document_type")
    state = value("delivery_status") or "missing"
    if document_type not in DOCUMENT_TYPES or state not in DOCUMENT_STATES:
        raise DomainError("Evrak türü veya durumu geçersiz.")
    number = text_field(value("document_number"), "Evrak numarası", 100)
    document_date = optional_day(value("document_date"))
    period = optional_day(value("period_date"))
    due_date = optional_day(value("delivery_due_date"))
    kind = value("counterparty_type")
    party_id = contact(db, kind, value("counterparty_id"), required=bool(kind))
    if state == "delivered":
        receiver = text_field(value("received_by"), "Teslim alan", 160, required=True)
        delivered = occurred_at(data["delivered_at"]) if "delivered_at" in data else value("delivered_at") or now_utc()
    else:
        receiver, delivered = None, None
    source_type, source_id = reference(db, value("reference_type"), value("reference_id"))
    return (
        document_type, number, document_date, period, kind or None, party_id,
        source_type, source_id, state, due_date, delivered, receiver,
    )


@bp.get("/finance/documents")
@require("documents.read")
def get_documents():
    start, end = report_range(request.args)
    with transaction() as db:
        return {"documents": document_rows(db, start, end)}


@bp.get("/finance/documents/<int:document_id>")
@require("documents.read")
def get_document(document_id):
    with transaction() as db:
        document = db.one("""SELECT document_id, document_type, document_number, document_date,
            period_date, counterparty_type, counterparty_id, reference_type, reference_id,
            delivery_status, delivery_due_date, delivered_at, received_by
            FROM dbo.documents WHERE document_id = ?""", document_id)
    if not document:
        raise DomainError("Evrak bulunamadı.", 404)
    return document


@bp.post("/finance/documents")
@require("documents.write")
def create_document():
    data = payload_json()

    def create(db, actor):
        values = _document_values(db, data)
        return db.one(
            """INSERT dbo.documents (
                   document_type, document_number, document_date, period_date, counterparty_type,
                   counterparty_id, reference_type, reference_id, delivery_status, delivery_due_date,
                   delivered_at, received_by, created_by
               ) OUTPUT INSERTED.document_id, INSERTED.delivery_status
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            *values, actor,
        )

    return run_operation("document_create", data, create)


@bp.patch("/finance/documents/<int:document_id>")
@require("documents.write")
def change_document(document_id):
    data = payload_json()

    def change(db, actor):
        current = db.one(
            "SELECT * FROM dbo.documents WITH (UPDLOCK, HOLDLOCK) WHERE document_id = ?",
            document_id,
        )
        if not current:
            raise DomainError("Evrak bulunamadı.", 404)
        values = _document_values(db, data, current)
        updated = db.one(
            """UPDATE dbo.documents
               SET document_type = ?, document_number = ?, document_date = ?, period_date = ?,
                   counterparty_type = ?, counterparty_id = ?, reference_type = ?, reference_id = ?,
                   delivery_status = ?, delivery_due_date = ?, delivered_at = ?, received_by = ?
               OUTPUT INSERTED.document_id, INSERTED.delivery_status WHERE document_id = ?""",
            *values, document_id,
        )
        if updated["delivery_status"] != current["delivery_status"]:
            db.execute(
                """INSERT dbo.audit_log (user_id, action, entity_type, entity_id, reason)
                   VALUES (?, 'change_delivery_status', 'document', ?, ?)""",
                actor, document_id, f"{current['delivery_status']} → {updated['delivery_status']}",
            )
        return updated

    return run_operation("document_update", data, change)


def _plan_values(db, data):
    kind = data.get("type") or data.get("flow_type")
    if kind not in ("payment", "collection", "task"):
        raise DomainError("Plan türü geçersiz.")
    if kind != "task" and not can("finance.write"):
        abort(403)
    description = text_field(data.get("description"), "Plan açıklaması", 300, required=True)
    raw_amount = data.get("amount")
    amount = None if raw_amount in (None, "") else money_field(raw_amount, "Plan tutarı", zero_allowed=True)
    customer_id = contact(db, "customer", data.get("customer_id"))
    supplier_id = contact(db, "supplier", data.get("supplier_id"))
    if (customer_id and supplier_id) or (kind == "payment" and customer_id) or (kind == "collection" and supplier_id):
        raise DomainError("Plan türüne uygun bir cari seçin.")
    assigned = record_id(data.get("assigned_to"), "Sorumlu")
    if assigned and not db.scalar("SELECT 1 FROM dbo.users WHERE user_id = ? AND is_active = 1", assigned):
        raise DomainError("Etkin sorumlu kullanıcı bulunamadı.", 404)
    return kind, description, amount, customer_id, supplier_id, assigned


@bp.post("/calendar/plans")
@require("calendar.write")
def create_plan():
    data = payload_json()

    def create(db, actor):
        kind, description, amount, customer_id, supplier_id, assigned = _plan_values(db, data)
        due = day(data.get("due_date"))
        task_type = data.get("task_type") or ("other" if kind == "task" else None)
        if task_type is not None and (task_type not in TASK_LABELS or kind != "task"):
            raise DomainError("Görev türü geçersiz.")
        source_type, source_id = reference(db, data.get("source_type"), data.get("source_id"))
        if kind != "task" and source_id:
            raise DomainError("Finans hatırlatmasını belge girişinden kesinleştirin.")
        return db.one(
            """INSERT dbo.planned_cashflows (
                   flow_type, task_type, description, amount, due_date, customer_id, supplier_id,
                   source_type, source_id, assigned_to, created_by
               ) OUTPUT INSERTED.planned_cashflow_id, INSERTED.status
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            kind, task_type, description, amount, due, customer_id, supplier_id,
            source_type, source_id, assigned, actor,
        )

    return run_operation("plan_create", data, create)


@bp.post("/calendar/plans/<int:plan_id>/complete")
@require("calendar.write")
def complete_plan(plan_id):
    data = payload_json()

    def complete(db, actor):
        updated = db.one(
            """UPDATE dbo.planned_cashflows
               SET status = 'completed', completed_at = ?, completed_by = ?
               OUTPUT INSERTED.planned_cashflow_id, INSERTED.status
               WHERE planned_cashflow_id = ? AND flow_type = 'task' AND status = 'waiting'""",
            now_utc(), actor, plan_id,
        )
        if not updated:
            raise DomainError("Tamamlanabilir bir operasyon görevi bulunamadı.", 409)
        return updated

    return run_operation("plan_complete", data, complete)


def _recurrence_dates(data):
    start = day(data["start_date"]) if data.get("start_date") else today()
    end = optional_day(data.get("end_date"))
    due_day = record_id(data.get("due_day"), "Ay günü", required=True)
    if due_day > 31 or not 1901 <= start.year <= 9996 or (end and (end < start or end.year > 9998)):
        raise DomainError("Tekrar gününü ve tarih aralığını kontrol edin.")
    return start, end, due_day


def _recurrence_horizon(start, end):
    horizon = max(start, today()).replace(month=12, day=31)
    horizon = horizon.replace(year=horizon.year + 1)
    return min(horizon, end) if end else horizon


@bp.post("/calendar/recurrences")
@require("calendar.write", "finance.write")
def create_recurrence():
    data = payload_json()

    def create(db, actor):
        kind, description, amount, customer_id, supplier_id, assigned = _plan_values(db, data)
        if kind == "task":
            raise DomainError("Aylık tekrar ödeme veya tahsilat planına uygulanabilir.")
        start, end, due_day = _recurrence_dates(data)
        rule_id = db.scalar(
            """INSERT dbo.recurrence_rules (
                   flow_type, description, amount, due_day, start_date, end_date,
                   customer_id, supplier_id, assigned_to, created_by
               ) OUTPUT INSERTED.recurrence_rule_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            kind, description, amount, due_day, start, end, customer_id, supplier_id, assigned, actor,
        )
        created = materialize(db, start, _recurrence_horizon(start, end), rule_id=rule_id)
        return {"recurrence_rule_id": rule_id, "created": created}

    return run_operation("recurrence_create", data, create)


@bp.patch("/calendar/recurrences/<int:rule_id>")
@require("calendar.write", "finance.write")
def edit_recurrence(rule_id):
    data = payload_json()

    def change(db, _actor):
        rule = db.one(
            "SELECT * FROM dbo.recurrence_rules WITH (UPDLOCK, HOLDLOCK) WHERE recurrence_rule_id = ?",
            rule_id,
        )
        if not rule:
            raise DomainError("Aylık plan bulunamadı.", 404)
        revised = rule | data
        kind, description, amount, customer_id, supplier_id, assigned = _plan_values(db, revised)
        if kind == "task" or kind != rule["flow_type"]:
            raise DomainError("Aylık planın ödeme/tahsilat türü değiştirilemez.")
        start, end, due_day = _recurrence_dates(revised)
        db.execute(
            """UPDATE dbo.recurrence_rules
               SET description = ?, amount = ?, due_day = ?, start_date = ?, end_date = ?,
                   customer_id = ?, supplier_id = ?, assigned_to = ?
               WHERE recurrence_rule_id = ?""",
            description, amount, due_day, start, end, customer_id, supplier_id, assigned, rule_id,
        )
        current_day = today()
        earliest = max(start, current_day)
        future = db.all(
            """SELECT planned_cashflow_id, recurrence_key
               FROM dbo.planned_cashflows WITH (UPDLOCK, HOLDLOCK)
               WHERE recurrence_key LIKE ? AND financial_obligation_id IS NULL AND source_id IS NULL
                 AND due_date >= ? AND status IN ('waiting', 'cancelled')
               ORDER BY planned_cashflow_id""",
            f"monthly-{rule_id}-%", current_day,
        )
        for row in future:
            due = month_due(month_start(row["recurrence_key"][-7:]), due_day)
            if due < earliest or (end and due > end):
                db.execute(
                    "UPDATE dbo.planned_cashflows SET status = 'cancelled' WHERE planned_cashflow_id = ?",
                    row["planned_cashflow_id"],
                )
            else:
                db.execute(
                    """UPDATE dbo.planned_cashflows
                       SET description = ?, amount = ?, due_date = ?, customer_id = ?, supplier_id = ?,
                           assigned_to = ?, status = 'waiting' WHERE planned_cashflow_id = ?""",
                    description, amount, due, customer_id, supplier_id, assigned, row["planned_cashflow_id"],
                )
        created = materialize(db, earliest, _recurrence_horizon(start, end), rule_id=rule_id)
        return {"recurrence_rule_id": rule_id, "created": created}

    return run_operation("recurrence_update", data, change)


@bp.post("/calendar/recurrences/generate")
@require("calendar.write", "finance.write")
def generate_recurrences():
    data = payload_json()
    start = month_start(data.get("month"))
    end = next_month(start) - timedelta(days=1)
    return run_operation(
        "recurrence_generate", data,
        lambda db, _actor: {"created": materialize(db, start, end)},
    )
