"""Shared cash and counterparty ledger operations within a caller's transaction."""

from decimal import Decimal
from uuid import uuid4

from .common import DomainError, now_utc


ZERO = Decimal("0.00")

CHANNELS = {
    "cash": ("CASH", "Nakit"),
    "credit_card": ("CREDIT_CARD", "Kredi kartı"),
    "debit_card": ("DEBIT_CARD", "Banka kartı"),
    "bank_transfer": ("BANK_TRANSFER", "Havale / EFT"),
}

SOURCES = {
    "sale": "Satış",
    "supplier_invoice": "Alış faturası",
    "supplier_return": "Tedarikçi iadesi",
    "expense": "Gider",
    "income": "Gelir",
}


def register_lock(db):
    """Serialize drawer movements, opening and closing against each other."""
    result = db.scalar(
        """DECLARE @status int;
           EXEC @status = sys.sp_getapplock
                @Resource = 'maerp:physical-register',
                @LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 10000;
           SELECT @status;"""
    )
    if result is None or result < 0:
        raise DomainError("Kasa şu anda başka bir işlemde. Lütfen tekrar deneyin.", 409)


def record_cash(
    db, *, channel, direction, amount, occurred_at, source_type, source_id,
    user_id, external_reference=None, description=None, reversal_of=None,
):
    account = CHANNELS.get(channel) if isinstance(channel, str) else None
    if account is None:
        raise DomainError("Ödeme kanalı geçersiz.")
    cash_account_id = db.scalar(
        "SELECT cash_account_id FROM dbo.cash_accounts WHERE account_code = ? AND is_active = 1",
        account[0],
    )
    if cash_account_id is None:
        raise DomainError("Ödeme hesabı etkin değil.", 409)

    register_session_id = None
    if channel == "cash":
        register_lock(db)
        # A closed drawer's reconciliation must stay reproducible. Older cash
        # outside a recorded session can still be entered as opening history.
        session = db.one(
            """SELECT TOP (1) register_session_id, closed_at
               FROM dbo.register_sessions
               WHERE opened_at <= ? AND (closed_at IS NULL OR closed_at > ?)
               ORDER BY opened_at DESC, register_session_id DESC""",
            occurred_at, occurred_at,
        )
        if session and session["closed_at"] is not None:
            raise DomainError("Kapatılmış kasa oturumuna geriye dönük nakit hareketi eklenemez.", 409)
        if session:
            register_session_id = session["register_session_id"]

    return db.one(
        """INSERT dbo.cash_movements (
               cash_account_id, direction, amount, movement_at, reference_type, reference_id,
               payment_channel, external_reference, idempotency_key, reversal_of_movement_id,
               user_id, description, register_session_id
           )
           OUTPUT INSERTED.cash_movement_id, INSERTED.cash_account_id, INSERTED.payment_channel
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        cash_account_id, direction, amount, occurred_at, source_type, source_id,
        channel, external_reference, str(uuid4()), reversal_of, user_id, description,
        register_session_id,
    )


def create_obligation(
    db, *, balance_type, counterparty_type, counterparty_id, source_type,
    source_id, document_date, period_date, due_date, amount, description, user_id,
    plan_id=None,
):
    obligation_id = db.scalar(
        """INSERT dbo.financial_obligations (
               balance_type, counterparty_type, counterparty_id, source_type, source_id,
               document_date, period_date, due_date, original_amount
           ) OUTPUT INSERTED.financial_obligation_id
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        balance_type, counterparty_type, counterparty_id, source_type, source_id,
        document_date, period_date, due_date, amount,
    )
    customer = counterparty_id if counterparty_type == "customer" else None
    supplier = counterparty_id if counterparty_type == "supplier" else None
    flow_type = "collection" if balance_type == "receivable" else "payment"
    if plan_id is not None:
        db.execute(
            """UPDATE dbo.planned_cashflows
               SET financial_obligation_id = ?, flow_type = ?, amount = ?, due_date = ?,
                   customer_id = ?, supplier_id = ?, source_type = ?, source_id = ?
               WHERE planned_cashflow_id = ?""",
            obligation_id, flow_type, amount, due_date, customer, supplier, source_type,
            source_id, plan_id,
        )
    elif due_date is not None:
        db.execute(
            """INSERT dbo.planned_cashflows (
                   flow_type, description, amount, due_date, customer_id, supplier_id,
                   source_type, source_id, financial_obligation_id, created_by
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            flow_type, description, amount, due_date, customer, supplier, source_type,
            source_id, obligation_id, user_id,
        )
    return obligation_id


def _locked_balance(db, obligation):
    if not obligation:
        return None
    obligation_id = obligation["financial_obligation_id"]
    totals = db.one(
        """SELECT
               COALESCE((SELECT SUM(a.amount)
                         FROM dbo.financial_settlement_allocations AS a
                         JOIN dbo.financial_settlements AS s
                           ON s.financial_settlement_id = a.financial_settlement_id
                         WHERE a.financial_obligation_id = ?
                           AND NOT EXISTS (SELECT 1 FROM dbo.cash_movements AS reversal
                                           WHERE reversal.reversal_of_movement_id = s.cash_movement_id)
                        ), 0) AS settled_amount,
               COALESCE((SELECT SUM(a.amount) FROM dbo.financial_adjustments AS a
                         WHERE a.financial_obligation_id = ?), 0) AS adjusted_amount""",
        obligation_id, obligation_id,
    )
    obligation.update(totals)
    if obligation["status"] == "open":
        obligation["open_amount"] = max(
            ZERO, obligation["original_amount"] - totals["settled_amount"] - totals["adjusted_amount"]
        )
    else:
        obligation["open_amount"] = ZERO
    return obligation


def lock_obligation(db, source_type, source_id):
    return _locked_balance(
        db, db.one(
            """SELECT * FROM dbo.financial_obligations WITH (UPDLOCK, HOLDLOCK)
               WHERE source_type = ? AND source_id = ?""",
            source_type, source_id,
        ),
    )


def lock_obligation_id(db, obligation_id):
    return _locked_balance(
        db, db.one(
            """SELECT * FROM dbo.financial_obligations WITH (UPDLOCK, HOLDLOCK)
               WHERE financial_obligation_id = ?""",
            obligation_id,
        ),
    )


def update_plan_status(db, obligation, remaining):
    flow_type = "payment" if obligation["balance_type"] == "payable" else "collection"
    if remaining == 0:
        status = "paid" if flow_type == "payment" else "collected"
    elif remaining == obligation["original_amount"]:
        status = "waiting"
    else:
        status = "partial"
    db.execute(
        """UPDATE dbo.planned_cashflows
           SET status = ?
           WHERE (financial_obligation_id = ?
              OR (financial_obligation_id IS NULL AND source_type = ? AND source_id = ? AND flow_type = ?))
             AND status <> 'cancelled'""",
        status, obligation["financial_obligation_id"], obligation["source_type"],
        obligation["source_id"], flow_type,
    )


def adjust_obligation(
    db, obligation_id, *, amount, source_type, source_id, user_id, reason=None,
    occurred_at=None,
):
    obligation = lock_obligation_id(db, obligation_id)
    if not obligation or not ZERO < amount <= obligation["open_amount"]:
        raise DomainError("Cari düzeltme açık bakiyeyi aşıyor.", 409)
    db.execute(
        """INSERT dbo.financial_adjustments (
               financial_obligation_id, amount, source_type, source_id, adjusted_at, created_by, reason
           ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        obligation_id, amount, source_type, source_id, occurred_at or now_utc(), user_id, reason,
    )
    remaining = obligation["open_amount"] - amount
    update_plan_status(db, obligation, remaining)
    return remaining


def settlement_payments(db, obligation_id):
    return db.all(
        """SELECT s.financial_settlement_id, m.payment_channel, a.amount,
                  m.external_reference, m.cash_movement_id
           FROM dbo.financial_settlement_allocations AS a
           JOIN dbo.financial_settlements AS s ON s.financial_settlement_id = a.financial_settlement_id
           JOIN dbo.cash_movements AS m ON m.cash_movement_id = s.cash_movement_id
           WHERE a.financial_obligation_id = ?
             AND NOT EXISTS (SELECT 1 FROM dbo.cash_movements AS reversal
                             WHERE reversal.reversal_of_movement_id = m.cash_movement_id)
           ORDER BY m.movement_at, m.cash_movement_id""",
        obligation_id,
    )
