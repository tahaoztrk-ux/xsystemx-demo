"""Read financial facts by recognition period or cash-movement date."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .common import DomainError, day, money, today
from .ledger import CHANNELS, ZERO


ISTANBUL = ZoneInfo("Europe/Istanbul")


def local_day(utc):
    return utc.replace(tzinfo=timezone.utc).astimezone(ISTANBUL).date()


def local_to_utc(value):
    return value.replace(tzinfo=ISTANBUL).astimezone(timezone.utc).replace(tzinfo=None)


def date_bounds(start, end):
    if end < start or start.year < 1901 or end.year > 9998:
        raise DomainError("Rapor tarih aralığı geçersiz.")
    return local_to_utc(datetime.combine(start, time.min)), local_to_utc(
        datetime.combine(end + timedelta(days=1), time.min)
    )


def report_range(args):
    current_day = today()
    start = day(args["start"]) if args.get("start") else current_day.replace(day=1)
    end = day(args["end"]) if args.get("end") else current_day
    date_bounds(start, end)
    return start, end


def channel_totals(db, start, end):
    first, last = date_bounds(start, end)
    rows = db.all(
        """SELECT payment_channel,
                  SUM(CASE WHEN direction = 'I' THEN amount ELSE 0 END) AS incoming,
                  SUM(CASE WHEN direction = 'O' THEN amount ELSE 0 END) AS outgoing
           FROM dbo.cash_movements
           WHERE movement_at >= ? AND movement_at < ?
           GROUP BY payment_channel""",
        first, last,
    )
    by_channel = {row["payment_channel"]: row for row in rows}
    totals = []
    for channel, (_, label) in CHANNELS.items():
        row = by_channel.get(channel, {})
        incoming, outgoing = row.get("incoming", ZERO), row.get("outgoing", ZERO)
        totals.append({
            "payment_channel": channel, "name": label,
            "incoming": incoming, "outgoing": outgoing, "net": incoming - outgoing,
        })
    return totals


def obligations(db, *, outstanding_only=False):
    rows = db.all(
        """SELECT o.*, COALESCE(c.name, s.name) AS counterparty_name,
                  COALESCE(c.phone, s.phone) AS phone, COALESCE(c.email, s.email) AS email,
                  COALESCE(p.planned_cashflow_id, legacy.planned_cashflow_id) AS planned_cashflow_id,
                  COALESCE(payments.amount, 0) AS settled_amount,
                  COALESCE(credits.amount, 0) AS adjusted_amount
           FROM dbo.financial_obligations AS o
           LEFT JOIN dbo.customers AS c
             ON o.counterparty_type = 'customer' AND c.customer_id = o.counterparty_id
           LEFT JOIN dbo.suppliers AS s
             ON o.counterparty_type = 'supplier' AND s.supplier_id = o.counterparty_id
           LEFT JOIN dbo.planned_cashflows AS p ON p.financial_obligation_id = o.financial_obligation_id
           OUTER APPLY (
               SELECT TOP (1) x.planned_cashflow_id FROM dbo.planned_cashflows AS x
               WHERE x.financial_obligation_id IS NULL AND x.source_type = o.source_type
                 AND x.source_id = o.source_id
                 AND x.flow_type = CASE WHEN o.balance_type = 'payable' THEN 'payment' ELSE 'collection' END
               ORDER BY x.planned_cashflow_id
           ) AS legacy
           OUTER APPLY (
               SELECT SUM(a.amount) AS amount
               FROM dbo.financial_settlement_allocations AS a
               JOIN dbo.financial_settlements AS f ON f.financial_settlement_id = a.financial_settlement_id
               WHERE a.financial_obligation_id = o.financial_obligation_id
                 AND NOT EXISTS (SELECT 1 FROM dbo.cash_movements AS r
                                 WHERE r.reversal_of_movement_id = f.cash_movement_id)
           ) AS payments
           OUTER APPLY (
               SELECT SUM(a.amount) AS amount FROM dbo.financial_adjustments AS a
               WHERE a.financial_obligation_id = o.financial_obligation_id
           ) AS credits
           ORDER BY CASE WHEN o.due_date IS NULL THEN 1 ELSE 0 END, o.due_date,
                    o.financial_obligation_id DESC"""
    )
    current_day = today()
    for row in rows:
        open_amount = max(ZERO, row["original_amount"] - row["settled_amount"] - row["adjusted_amount"])
        row["open_amount"] = ZERO if row["status"] == "reversed" else open_amount
        row["overdue"] = bool(row["open_amount"] and row["due_date"] and row["due_date"] < current_day)
        if row["status"] == "reversed":
            row["plan_status"] = "cancelled"
        elif not open_amount:
            row["plan_status"] = "paid" if row["balance_type"] == "payable" else "collected"
        elif open_amount < row["original_amount"]:
            row["plan_status"] = "partial"
        else:
            row["plan_status"] = "waiting"
    return [row for row in rows if not outstanding_only or row["open_amount"] > 0]


def sales_by_product(db, start, end):
    first, last = date_bounds(start, end)
    return db.all(
        """WITH facts AS (
             SELECT l.product_id, l.quantity, l.taxable_amount AS revenue,
                    CAST(l.quantity * l.unit_cost_at_sale AS decimal(26,4)) AS cost
             FROM dbo.sale_lines AS l JOIN dbo.sales AS s ON l.sale_id = s.sale_id
             WHERE s.sold_at >= ? AND s.sold_at < ?
               AND (s.status = 'posted' OR EXISTS (
                   SELECT 1 FROM dbo.sale_returns AS cancellation
                   WHERE cancellation.sale_id = s.sale_id AND cancellation.is_cancellation = 1
               ))
             UNION ALL
             SELECT l.product_id, -r.quantity,
                    -(r.refund_amount - COALESCE(r.refund_tax_amount,
                      CAST(ROUND(r.refund_amount * l.tax_amount / NULLIF(l.line_total, 0), 2)
                           AS decimal(19,4)), 0)),
                    -CAST(r.quantity * l.unit_cost_at_sale AS decimal(26,4))
             FROM dbo.sale_return_lines AS r
             JOIN dbo.sale_returns AS h ON h.sale_return_id = r.sale_return_id
             JOIN dbo.sale_lines AS l ON l.sale_line_id = r.sale_line_id
             JOIN dbo.sales AS s ON s.sale_id = h.sale_id
             WHERE h.returned_at >= ? AND h.returned_at < ?
               AND (s.status = 'posted' OR EXISTS (
                   SELECT 1 FROM dbo.sale_returns AS cancellation
                   WHERE cancellation.sale_id = s.sale_id AND cancellation.is_cancellation = 1
               ))
           )
           SELECT f.product_id, p.stock_code, p.name, p.category_id,
                  COALESCE(c.name, N'Kategorisiz') AS category_name,
                  SUM(f.quantity) AS quantity, SUM(f.revenue) AS sales_revenue, SUM(f.cost) AS cost
           FROM facts AS f JOIN dbo.products AS p ON p.product_id = f.product_id
           LEFT JOIN dbo.categories AS c ON c.category_id = p.category_id
           GROUP BY f.product_id, p.stock_code, p.name, p.category_id, c.name
           ORDER BY SUM(f.quantity) DESC, p.name, f.product_id""",
        first, last, first, last,
    )


def expense_by_category(db, start, end):
    first, last = date_bounds(start, end)
    return db.all(
        """WITH facts AS (
               SELECT e.expense_category_id, e.is_operating, e.amount
               FROM dbo.expenses AS e
               WHERE e.expense_period BETWEEN ? AND ?
                 AND (e.status = 'posted' OR EXISTS (
                     SELECT 1 FROM dbo.financial_document_reversals AS r
                     WHERE r.source_type = 'expense' AND r.source_id = e.expense_id))
               UNION ALL
               SELECT e.expense_category_id, e.is_operating, -e.amount
               FROM dbo.expenses AS e
               JOIN dbo.financial_document_reversals AS r
                 ON r.source_type = 'expense' AND r.source_id = e.expense_id
               WHERE r.reversed_at >= ? AND r.reversed_at < ?
           )
           SELECT c.expense_category_id, c.name, f.is_operating, SUM(f.amount) AS amount
           FROM facts AS f
           JOIN dbo.expense_categories AS c ON c.expense_category_id = f.expense_category_id
           GROUP BY c.expense_category_id, c.name, f.is_operating
           ORDER BY SUM(f.amount) DESC, c.name""",
        start, end, first, last,
    )


def income_total(db, start, end):
    first, last = date_bounds(start, end)
    return db.scalar(
        """SELECT COALESCE(SUM(f.amount), 0) FROM (
               SELECT i.amount
               FROM dbo.incomes AS i
               WHERE i.income_period BETWEEN ? AND ?
                 AND (i.status = 'posted' OR EXISTS (
                     SELECT 1 FROM dbo.financial_document_reversals AS r
                     WHERE r.source_type = 'income' AND r.source_id = i.income_id))
               UNION ALL
               SELECT -i.amount FROM dbo.incomes AS i
               JOIN dbo.financial_document_reversals AS r
                 ON r.source_type = 'income' AND r.source_id = i.income_id
               WHERE r.reversed_at >= ? AND r.reversed_at < ?
           ) AS f""",
        start, end, first, last,
    )


def report(db, start, end, *, details=True):
    products = sales_by_product(db, start, end)
    expenses = expense_by_category(db, start, end)
    sales_revenue = sum((row["sales_revenue"] for row in products), ZERO)
    cost = sum((row["cost"] for row in products), ZERO)
    operating_expenses = sum((row["amount"] for row in expenses if row["is_operating"]), ZERO)
    other_expenses = sum((row["amount"] for row in expenses if not row["is_operating"]), ZERO)
    other_income = income_total(db, start, end)
    gross_profit = sales_revenue - cost
    net_profit = gross_profit - operating_expenses
    result = {
        "start": start, "end": end, "channels": channel_totals(db, start, end),
        "summary": {
            "sales_revenue": money(sales_revenue),
            "cost": money(cost),
            "gross_profit": money(gross_profit),
            "operating_expenses": money(operating_expenses),
            "net_profit": money(net_profit),
            "other_income": money(other_income),
            "other_expenses": money(other_expenses),
            "period_result": money(net_profit + other_income - other_expenses),
        },
    }
    if not details:
        return result

    categories = {}
    for row in products:
        row["gross_profit"] = row["sales_revenue"] - row["cost"]
        category = categories.setdefault(row["category_id"], {
            "category_id": row["category_id"], "name": row["category_name"],
            "quantity": ZERO, "sales_revenue": ZERO, "cost": ZERO, "gross_profit": ZERO,
        })
        for key in ("quantity", "sales_revenue", "cost", "gross_profit"):
            category[key] += row[key]
    first, last = date_bounds(start, end)
    result.update(
        products=products, categories=list(categories.values()), best_sellers=products[:10],
        expense_distribution=expenses,
        overdue=[row for row in obligations(db, outstanding_only=True) if row["overdue"]],
        missing_documents=db.all(
            """SELECT document_id, document_type, document_number, document_date, period_date,
                      reference_type, reference_id, delivery_due_date
               FROM dbo.documents
               WHERE delivery_status = 'missing'
                 AND COALESCE(period_date, document_date, delivery_due_date) BETWEEN ? AND ?
               ORDER BY delivery_due_date, document_id""",
            start, end,
        ),
        movements=db.all(
            """SELECT m.cash_movement_id, m.movement_at, m.payment_channel, m.direction, m.amount,
                      m.reference_type, m.reference_id, m.description, m.external_reference
               FROM dbo.cash_movements AS m
               WHERE m.movement_at >= ? AND m.movement_at < ?
               ORDER BY m.movement_at DESC, m.cash_movement_id DESC""",
            first, last,
        ),
    )
    return result
