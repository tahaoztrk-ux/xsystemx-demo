"""Shared finance reminders and operational calendar events."""

from calendar import monthrange
from datetime import date, timedelta

from .common import DomainError, today
from .finance_reports import date_bounds, local_day, obligations


TASK_LABELS = {
    "check": "Çek / senet",
    "purchase_order": "Sipariş / mal kabul",
    "shipment": "Sevkiyat",
    "document": "Evrak teslimi",
    "stock_count": "Sayım",
    "display": "Vitrin",
    "inspection": "Kusur incelemesi",
    "other": "Diğer görev",
}


def month_start(value):
    try:
        if not isinstance(value, str) or len(value) != 7:
            raise ValueError()
        parsed = date.fromisoformat(value + "-01")
        if not 1901 <= parsed.year <= 9998:
            raise ValueError()
        return parsed
    except ValueError as exc:
        raise DomainError("Ay YYYY-AA biçiminde olmalıdır.") from exc


def next_month(month):
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1)


def month_due(month, due_day):
    return month.replace(day=min(due_day, monthrange(month.year, month.month)[1]))


def materialize(db, start, end, *, rule_id=None):
    if start > end:
        return 0
    # Updating a rule and generating its occurrences take the same row lock.
    rules = db.all(
        """SELECT * FROM dbo.recurrence_rules WITH (UPDLOCK, HOLDLOCK)
           WHERE start_date <= ? AND (end_date IS NULL OR end_date >= ?)
             AND (? IS NULL OR recurrence_rule_id = ?)
           ORDER BY recurrence_rule_id""",
        end, start, rule_id, rule_id,
    )
    created = 0
    for rule in rules:
        effective_start = max(start, rule["start_date"])
        effective_end = min(end, rule["end_date"] or end)
        month = effective_start.replace(day=1)
        while month <= effective_end:
            due_date = month_due(month, rule["due_day"])
            if effective_start <= due_date <= effective_end:
                recurrence_key = f"monthly-{rule['recurrence_rule_id']}-{month:%Y-%m}"
                if not db.scalar(
                    """SELECT 1 FROM dbo.planned_cashflows WITH (UPDLOCK, HOLDLOCK)
                       WHERE recurrence_key = ?""",
                    recurrence_key,
                ):
                    db.execute(
                        """INSERT dbo.planned_cashflows (
                               flow_type, description, amount, due_date, customer_id, supplier_id,
                               recurrence_key, assigned_to, created_by
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        rule["flow_type"], rule["description"], rule["amount"], due_date,
                        rule["customer_id"], rule["supplier_id"], recurrence_key,
                        rule["assigned_to"], rule["created_by"],
                    )
                    created += 1
            month = next_month(month)
    return created


def plan_rows(db, start, end, *, include_finance=True, open_before=None):
    rows = db.all(
        """SELECT p.planned_cashflow_id, p.flow_type, p.task_type, p.description, p.amount,
                  p.due_date, p.customer_id, p.supplier_id, p.source_type, p.source_id,
                  p.financial_obligation_id, p.assigned_to, u.display_name AS assignee,
                  p.recurrence_key, p.status, p.completed_at, p.completed_by,
                  COALESCE(c.name, s.name) AS counterparty_name
           FROM dbo.planned_cashflows AS p
           LEFT JOIN dbo.users AS u ON u.user_id = p.assigned_to
           LEFT JOIN dbo.customers AS c ON c.customer_id = p.customer_id
           LEFT JOIN dbo.suppliers AS s ON s.supplier_id = p.supplier_id
           WHERE (p.due_date BETWEEN ? AND ?
                  OR (p.due_date < ? AND p.status IN ('waiting', 'partial')))
             AND (p.flow_type = 'task' OR ? = 1)
           ORDER BY p.due_date, p.planned_cashflow_id""",
        start, end, open_before, int(bool(include_finance)),
    )
    by_plan = {}
    if include_finance:
        by_plan = {
            row["planned_cashflow_id"]: row
            for row in obligations(db)
            if row["planned_cashflow_id"] is not None
        }
    current_day = today()
    for row in rows:
        row["event_type"] = "plan"
        row["event_id"] = row["planned_cashflow_id"]
        row["title"] = row["description"]
        obligation = by_plan.get(row["planned_cashflow_id"])
        if obligation:
            row["financial_obligation_id"] = obligation["financial_obligation_id"]
            row["status"] = obligation["plan_status"]
            row["open_amount"] = obligation["open_amount"]
            row["settled_amount"] = obligation["settled_amount"]
            row["overdue"] = obligation["overdue"]
        else:
            row["open_amount"] = None
            row["overdue"] = bool(
                row["due_date"] < current_day and row["status"] in ("waiting", "partial")
                and (row["flow_type"] == "task" or row["amount"] is None or row["amount"] > 0)
            )
    return rows


def operational_events(db, start, end, *, include_stock=True, include_sales=True, include_documents=True):
    first, last = date_bounds(start, end)
    current = today()
    rows = []
    if include_stock:
        rows.extend(db.all(
            """SELECT o.purchase_order_id AS event_id, 'purchase_order' AS event_type,
                      o.order_number AS title, o.expected_at AS when_utc, s.name AS counterparty_name,
                      u.display_name AS assignee,
                      CASE WHEN o.status = 'received' THEN 'completed'
                           WHEN o.status = 'cancelled' THEN 'cancelled' ELSE 'waiting' END AS status
               FROM dbo.purchase_orders AS o
               JOIN dbo.suppliers AS s ON s.supplier_id = o.supplier_id
               JOIN dbo.users AS u ON u.user_id = o.created_by
               WHERE o.expected_at IS NOT NULL AND o.status <> 'draft'
                 AND (o.expected_at >= ? OR o.status IN ('open', 'partial'))
                 AND o.expected_at < ?
               UNION ALL
               SELECT h.shipment_id, 'shipment',
                      COALESCE(h.tracking_number, h.carrier, N'Sevkiyat'), h.expected_at,
                      NULL, u.display_name,
                      CASE WHEN h.status = 'delivered' THEN 'completed'
                           WHEN h.status = 'cancelled' THEN 'cancelled' ELSE 'waiting' END
               FROM dbo.shipments AS h
               LEFT JOIN dbo.users AS u ON u.user_id = h.responsible_user_id
               WHERE h.expected_at IS NOT NULL
                 AND (h.expected_at >= ? OR h.status IN ('planned', 'in_transit'))
                 AND h.expected_at < ?""",
            first, last, first, last,
        ))
    if include_documents:
        rows.extend(db.all(
            """SELECT d.document_id AS event_id, 'document' AS event_type,
                      COALESCE(d.document_number, N'Evrak teslimi') AS title,
                      d.delivery_due_date AS due_date, u.display_name AS assignee,
                      COALESCE(c.name, s.name) AS counterparty_name,
                      CASE WHEN d.delivery_status = 'delivered'
                           THEN 'completed' ELSE 'waiting' END AS status
               FROM dbo.documents AS d
               JOIN dbo.users AS u ON u.user_id = d.created_by
               LEFT JOIN dbo.customers AS c
                 ON d.counterparty_type = 'customer' AND c.customer_id = d.counterparty_id
               LEFT JOIN dbo.suppliers AS s
                 ON d.counterparty_type = 'supplier' AND s.supplier_id = d.counterparty_id
               WHERE d.delivery_due_date IS NOT NULL
                 AND (d.delivery_due_date >= ? OR d.delivery_status <> 'delivered')
                 AND d.delivery_due_date <= ?""",
            start, end,
        ))
    if include_sales:
        rows.extend(db.all(
            """SELECT i.inspection_id AS event_id, 'inspection' AS event_type,
                      p.name AS title, i.due_date, u.display_name AS assignee, NULL AS counterparty_name,
                      CASE WHEN i.status = 'pending' THEN 'waiting' ELSE 'completed' END AS status
               FROM dbo.sale_inspections AS i
               JOIN dbo.sale_lines AS l ON l.sale_line_id = i.sale_line_id
               JOIN dbo.products AS p ON p.product_id = l.product_id
               JOIN dbo.users AS u ON u.user_id = i.responsible_user_id
               WHERE (i.due_date >= ? OR i.status = 'pending') AND i.due_date <= ?""",
            start, end,
        ))
    for row in rows:
        if row.get("when_utc") is not None:
            row["due_date"] = local_day(row.pop("when_utc"))
        row.update(
            flow_type="task",
            description=row["title"],
            task_type=row["event_type"],
            source_type=row["event_type"],
            source_id=row["event_id"],
            overdue=row["due_date"] < current and row["status"] == "waiting",
        )
    return rows


def calendar_events(db, start, end, *, include_finance, include_stock, include_sales, include_documents):
    result = plan_rows(db, start, end, include_finance=include_finance, open_before=today())
    result.extend(operational_events(
        db, start, end, include_stock=include_stock, include_sales=include_sales,
        include_documents=include_documents,
    ))
    return sorted(result, key=lambda row: (row["due_date"], row["event_type"], row["event_id"]))
