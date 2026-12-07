"""Posting, settlement, reversal and physical drawer services."""

from datetime import datetime, time

from .common import DomainError, day, money, now_utc, today
from .finance_reports import local_day, local_to_utc
from .ledger import (
    CHANNELS, SOURCES, ZERO, adjust_obligation, create_obligation, lock_obligation,
    lock_obligation_id, record_cash, register_lock, update_plan_status,
)


def text_field(value, label, length, *, required=False):
    if value is not None and not isinstance(value, str):
        raise DomainError(f"{label} metin olmalıdır.")
    value = value.strip() if value else None
    if required and not value:
        raise DomainError(f"{label} gerekli.")
    if value and len(value.encode("utf-16-le", errors="surrogatepass")) > 2 * length:
        raise DomainError(f"{label} için en fazla {length} karakter girin.")
    return value


def record_id(value, label="Kayıt", *, required=False):
    if value in (None, "") and not required:
        return None
    raw = str(value)
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 19:
        raise DomainError(f"{label} seçimi geçersiz.")
    value = int(raw)
    if not 0 < value <= 9223372036854775807:
        raise DomainError(f"{label} seçimi geçersiz.")
    return value


def money_field(value, label, *, zero_allowed=False):
    amount = money(value)
    if amount < 0 or (amount == 0 and not zero_allowed):
        raise DomainError(f"{label} için geçerli bir pozitif tutar girin.")
    return amount


def optional_day(value):
    return day(value) if value not in (None, "") else None


def occurred_at(value=None):
    current = now_utc()
    if not value:
        return current
    if not isinstance(value, str):
        raise DomainError("Gerçekleşme tarihi geçersiz.")
    try:
        if len(value) == 10:
            selected = day(value)
            timestamp = current if selected == today() else local_to_utc(datetime.combine(selected, time(12)))
        else:
            local = datetime.fromisoformat(value)
            if local.tzinfo is not None:
                raise ValueError()
            timestamp = local_to_utc(local).replace(microsecond=0)
    except (ValueError, OverflowError) as exc:
        raise DomainError("Gerçekleşme tarihi geçersiz.") from exc
    if timestamp > current:
        raise DomainError("Gerçekleşme tarihi gelecekte olamaz.")
    return timestamp


def contact(db, kind, value, *, required=False):
    party_id = record_id(value, "Cari", required=required)
    if party_id is None:
        return None
    sql = {
        "customer": "SELECT 1 FROM dbo.customers WHERE customer_id = ? AND is_active = 1",
        "supplier": "SELECT 1 FROM dbo.suppliers WHERE supplier_id = ? AND is_active = 1",
    }.get(kind)
    if not sql or not db.scalar(sql, party_id):
        raise DomainError("Etkin cari bulunamadı.", 404)
    return party_id


def add_document(db, actor, *, document_type, document_number, document_date, period_date,
                 counterparty_type, counterparty_id, source_type, source_id):
    db.execute(
        """INSERT dbo.documents (
               document_type, document_number, document_date, period_date, counterparty_type,
               counterparty_id, reference_type, reference_id, delivery_status, created_by
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        document_type, document_number, document_date, period_date,
        counterparty_type if counterparty_id else None, counterparty_id,
        source_type, source_id, "ready" if document_number else "missing", actor,
    )


def post_entry(db, actor, payload):
    kind = payload.get("type")
    mode = payload.get("mode")
    if kind not in ("expense", "income") or mode not in ("now", "deferred"):
        raise DomainError("Belge türü ve ödeme zamanı seçin.")
    kind_is_expense = kind == "expense"
    party_type = "supplier" if kind_is_expense else "customer"
    party_id = contact(db, party_type, payload.get("counterparty_id"), required=mode == "deferred")
    amount = money_field(payload.get("amount"), "Belge tutarı")
    desc = text_field(payload.get("description"), "Açıklama", 300, required=True)
    document_number = text_field(payload.get("document_number"), "Belge numarası", 80)
    document_date = day(payload["document_date"]) if payload.get("document_date") else today()
    period_date = day(payload["period_date"]) if payload.get("period_date") else document_date
    due_date = optional_day(payload.get("due_date"))
    plan_id = record_id(payload.get("plan_id"), "Plan")
    flow_type = "payment" if kind_is_expense else "collection"
    if plan_id is not None:
        plan = db.one(
            """SELECT * FROM dbo.planned_cashflows WITH (UPDLOCK, HOLDLOCK)
               WHERE planned_cashflow_id = ?""",
            plan_id,
        )
        if not plan or plan["flow_type"] != flow_type or plan["status"] != "waiting":
            raise DomainError("Bu plan kesinleşmeye uygun değil.", 409)
        if mode != "deferred" or plan["financial_obligation_id"] or plan["source_id"]:
            raise DomainError("Hatırlatmayı henüz bağlı olmayan vadeli bir belgeyle kesinleştirin.", 409)
        due_date = due_date or plan["due_date"]
    if mode == "deferred" and due_date is None:
        raise DomainError("Vadeli belge için vade tarihi gerekli.")

    category = record_id(payload.get("category_id"), "Kategori", required=False)
    if kind_is_expense:
        if category is None:
            category = db.scalar(
                "SELECT expense_category_id FROM dbo.expense_categories WHERE name = N'Diğer' AND is_active = 1"
            )
        if not db.scalar(
            "SELECT 1 FROM dbo.expense_categories WHERE expense_category_id = ? AND is_active = 1",
            category,
        ):
            raise DomainError("Etkin gider kategorisi bulunamadı.", 404)
        is_operating = payload.get("is_operating", True)
        if not isinstance(is_operating, bool):
            raise DomainError("Gider sınıflandırması geçersiz.")
        entity_id = db.scalar(
            """INSERT dbo.expenses (
                   expense_category_id, description, document_number, document_date, expense_period,
                   amount, due_date, supplier_id, created_by, is_operating
               ) OUTPUT INSERTED.expense_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            category, desc, document_number, document_date, period_date, amount, due_date,
            party_id, actor, is_operating,
        )
    else:
        income_type = payload.get("income_type") or "other"
        if income_type not in ("other", "wholesale", "external"):
            raise DomainError("Gelir türü geçersiz.")
        if category and not db.scalar(
            "SELECT 1 FROM dbo.income_categories WHERE income_category_id = ? AND is_active = 1",
            category,
        ):
            raise DomainError("Etkin gelir kategorisi bulunamadı.", 404)
        entity_id = db.scalar(
            """INSERT dbo.incomes (
                   description, document_number, document_date, income_period, amount,
                   due_date, customer_id, income_type, created_by, income_category_id
               ) OUTPUT INSERTED.income_id VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            desc, document_number, document_date, period_date, amount,
            due_date, party_id, income_type, actor, category,
        )
    add_document(
        db, actor, document_type="invoice" if kind_is_expense else "receipt",
        document_number=document_number, document_date=document_date, period_date=period_date,
        counterparty_type=party_type, counterparty_id=party_id, source_type=kind, source_id=entity_id,
    )

    result = {"type": kind, "id": entity_id, f"{kind}_id": entity_id, "amount": amount}
    if mode == "deferred":
        result["financial_obligation_id"] = create_obligation(
            db, balance_type="payable" if kind_is_expense else "receivable",
            counterparty_type=party_type, counterparty_id=party_id, source_type=kind,
            source_id=entity_id, document_date=document_date, period_date=period_date,
            due_date=due_date, amount=amount, description=desc, user_id=actor, plan_id=plan_id,
        )
    else:
        result.update(record_cash(
            db, channel=payload.get("channel") or "cash", direction="O" if kind_is_expense else "I",
            amount=amount, occurred_at=occurred_at(payload.get("paid_at")), source_type=kind,
            source_id=entity_id, user_id=actor, description=desc,
            external_reference=text_field(payload.get("external_reference"), "Ödeme referansı", 120),
        ))
    return result


def settle_obligation(db, actor, payload, *, obligation_id=None, plan_id=None):
    if plan_id is not None:
        plan = db.one(
            """SELECT planned_cashflow_id, flow_type, source_type, source_id, financial_obligation_id
               FROM dbo.planned_cashflows WHERE planned_cashflow_id = ?""",
            plan_id,
        )
        if plan is None or plan["flow_type"] == "task":
            raise DomainError("Finans planı bulunamadı.", 404)
        if plan["financial_obligation_id"]:
            obligation = lock_obligation_id(db, plan["financial_obligation_id"])
        elif plan["source_type"] and plan["source_id"]:
            obligation = lock_obligation(db, plan["source_type"], plan["source_id"])
        else:
            obligation = None
        if not obligation:
            raise DomainError("Önce hatırlatmayı kesinleşmiş bir belgeye bağlayın.", 409)
    else:
        obligation = lock_obligation_id(db, obligation_id)
        if not obligation:
            raise DomainError("Cari belge bulunamadı.", 404)
    obligation_id = obligation["financial_obligation_id"]
    flow_type = "payment" if obligation["balance_type"] == "payable" else "collection"
    if plan_id is not None and flow_type != plan["flow_type"]:
        raise DomainError("Plan türü, bağlı cari belgeyle uyuşmuyor.", 409)
    if plan_id is None:
        plan_id = db.scalar(
            """SELECT TOP (1) planned_cashflow_id FROM dbo.planned_cashflows
               WHERE financial_obligation_id = ?
                  OR (financial_obligation_id IS NULL AND source_type = ? AND source_id = ? AND flow_type = ?)
               ORDER BY CASE WHEN financial_obligation_id IS NULL THEN 1 ELSE 0 END, planned_cashflow_id""",
            obligation_id, obligation["source_type"], obligation["source_id"], flow_type,
        )
    amount = money_field(payload.get("amount"), "Gerçekleşen tutar")
    if amount > obligation["open_amount"]:
        raise DomainError("Gerçekleşen tutar açık bakiyeyi aşıyor.", 409)
    timestamp = occurred_at(payload.get("paid_at"))
    cash = record_cash(
        db, channel=payload.get("channel"), direction="O" if flow_type == "payment" else "I",
        amount=amount, occurred_at=timestamp, source_type="financial_obligation",
        source_id=obligation_id, user_id=actor,
        description=SOURCES[obligation["source_type"]],
        external_reference=text_field(payload.get("external_reference"), "Ödeme referansı", 120),
    )
    movement = cash["cash_movement_id"]
    settlement = db.scalar(
        """INSERT dbo.financial_settlements (cash_movement_id, settlement_date, idempotency_key, created_by)
           OUTPUT INSERTED.financial_settlement_id
           VALUES (?, ?, NEWID(), ?)""",
        movement, timestamp, actor,
    )
    db.execute(
        """INSERT dbo.financial_settlement_allocations (
               financial_settlement_id, financial_obligation_id, amount
           ) VALUES (?, ?, ?)""",
        settlement, obligation_id, amount,
    )
    if plan_id is not None:
        db.execute(
            """INSERT dbo.cashflow_settlements (
                   planned_cashflow_id, amount, settled_at, cash_movement_id, idempotency_key, created_by
               ) VALUES (?, ?, ?, ?, NEWID(), ?)""",
            plan_id, amount, timestamp, movement, actor,
        )
    remaining = obligation["open_amount"] - amount
    update_plan_status(db, obligation, remaining)
    return {
        "financial_obligation_id": obligation_id, "financial_settlement_id": settlement,
        "planned_cashflow_id": plan_id, "cash_movement_id": movement, "open_amount": remaining,
        "status": ("paid" if flow_type == "payment" else "collected") if remaining == 0 else "partial",
    }


def reversal_values(payload):
    if payload.get("refunded") is not True:
        raise DomainError("Para hareketinin haricen ters yönde gerçekleştiğini onaylayın.")
    return (
        occurred_at(payload.get("paid_at")),
        text_field(payload.get("external_reference"), "İade referansı", 120),
    )


def _reverse_cash(db, actor, original, *, reason, timestamp, reference, source_type, source_id):
    return record_cash(
        db, channel=original["payment_channel"],
        direction="I" if original["direction"] == "O" else "O",
        amount=original["amount"], occurred_at=timestamp,
        source_type=source_type, source_id=source_id, user_id=actor,
        description=reason, external_reference=reference, reversal_of=original["cash_movement_id"],
    )


def reverse_settlement(db, actor, payload, settlement_id):
    reason = text_field(payload.get("reason"), "İptal gerekçesi", 500, required=True)
    timestamp, reference = reversal_values(payload)
    original = db.one(
        """SELECT m.* FROM dbo.financial_settlements AS s
           JOIN dbo.cash_movements AS m ON m.cash_movement_id = s.cash_movement_id
           WHERE s.financial_settlement_id = ?""",
        settlement_id,
    )
    if not original:
        raise DomainError("Ödeme/tahsilat bulunamadı.", 404)
    allocations = db.all(
        """SELECT financial_obligation_id, amount
           FROM dbo.financial_settlement_allocations
           WHERE financial_settlement_id = ?
           ORDER BY financial_obligation_id""",
        settlement_id,
    )
    locked = [lock_obligation_id(db, item["financial_obligation_id"]) for item in allocations]
    if any(obligation["status"] != "open" for obligation in locked):
        raise DomainError("Bu ödeme iptal edilmiş bir cari belgeye bağlı.", 409)
    if db.scalar(
        "SELECT 1 FROM dbo.cash_movements WHERE reversal_of_movement_id = ?", original["cash_movement_id"]
    ):
        raise DomainError("Bu ödeme daha önce ters kaydedildi.", 409)
    if db.scalar(
        """SELECT 1 FROM dbo.sale_return_payments
           WHERE original_financial_settlement_id = ? AND status <> 'reversed'""",
        settlement_id,
    ):
        raise DomainError("Bu tahsilata bağlı iade kaydını önce çözün.", 409)
    reversal = _reverse_cash(
        db, actor, original, reason=reason, timestamp=timestamp, reference=reference,
        source_type="settlement_reversal", source_id=settlement_id,
    )
    for allocation, obligation in zip(allocations, locked, strict=True):
        update_plan_status(db, obligation, obligation["open_amount"] + allocation["amount"])
    return reversal


def reverse_entry(db, actor, payload, kind, entry_id):
    lookup_sql = {
        "expense": "SELECT status FROM dbo.expenses WITH (UPDLOCK, HOLDLOCK) WHERE expense_id = ?",
        "income": "SELECT status FROM dbo.incomes WITH (UPDLOCK, HOLDLOCK) WHERE income_id = ?",
    }.get(kind)
    if not lookup_sql:
        raise DomainError("Belge türü geçersiz.")
    status = db.scalar(lookup_sql, entry_id)
    if status != "posted":
        raise DomainError("İptal edilebilen bir belge bulunamadı.", 409)
    reason = text_field(payload.get("reason"), "İptal gerekçesi", 500, required=True)
    obligation = lock_obligation(db, kind, entry_id)
    if obligation and obligation["settled_amount"] > 0:
        raise DomainError("Önce bağlı ödeme veya tahsilatları çözün.", 409)
    cash_rows = db.all(
        """SELECT * FROM dbo.cash_movements WHERE reference_type = ? AND reference_id = ?
           AND reversal_of_movement_id IS NULL
           ORDER BY cash_movement_id""",
        kind, entry_id,
    )
    reverse_at = now_utc()
    reversal_id = db.scalar(
        """INSERT dbo.financial_document_reversals (source_type, source_id, reversed_at, reason, created_by)
           OUTPUT INSERTED.financial_document_reversal_id VALUES (?, ?, ?, ?, ?)""",
        kind, entry_id, reverse_at, reason, actor,
    )
    if cash_rows:
        timestamp, reference = reversal_values(payload)
        for original in cash_rows:
            _reverse_cash(db, actor, original, reason=reason, timestamp=timestamp, reference=reference,
                          source_type="document_reversal", source_id=reversal_id)
    if obligation:
        obligation_id = obligation["financial_obligation_id"]
        if obligation["open_amount"] > 0:
            adjust_obligation(
                db, obligation_id, amount=obligation["open_amount"], source_type="document_reversal",
                source_id=reversal_id, user_id=actor, reason=reason, occurred_at=reverse_at,
            )
        db.execute("UPDATE dbo.financial_obligations SET status = 'reversed' WHERE financial_obligation_id = ?", obligation_id)
        db.execute(
            """UPDATE dbo.planned_cashflows SET status = 'cancelled'
               WHERE financial_obligation_id = ? OR (financial_obligation_id IS NULL AND source_type = ? AND source_id = ?)""",
            obligation_id, kind, entry_id,
        )
    db.execute(
        {
            "expense": "UPDATE dbo.expenses SET status = 'reversed' WHERE expense_id = ?",
            "income": "UPDATE dbo.incomes SET status = 'reversed' WHERE income_id = ?",
        }[kind],
        entry_id,
    )
    return {"type": kind, "id": entry_id, "reversal_id": reversal_id, "status": "reversed"}


def post_transfer(db, actor, payload):
    source, target = payload.get("from_channel"), payload.get("to_channel")
    if not isinstance(source, str) or not isinstance(target, str) or source not in CHANNELS or target not in CHANNELS or source == target:
        raise DomainError("İki farklı ödeme hesabı seçin.")
    amount = money_field(payload.get("amount"), "Aktarım tutarı")
    commission = money_field(payload.get("commission") or 0, "Komisyon", zero_allowed=True)
    if commission > amount or (commission > 0 and source not in ("credit_card", "debit_card")):
        raise DomainError("POS komisyonu aktarım tutarını aşamaz ve yalnızca kart hesabından alınır.")
    timestamp = occurred_at(payload.get("paid_at"))
    reference = text_field(payload.get("external_reference"), "Aktarım referansı", 120)
    common = {
        "amount": amount, "occurred_at": timestamp, "source_type": "account_transfer",
        "source_id": None, "user_id": actor, "external_reference": reference,
        "description": "Hesaplar arası aktarım",
    }
    outgoing = record_cash(db, channel=source, direction="O", **common)
    incoming = record_cash(db, channel=target, direction="I", **common)
    transfer_id = db.scalar(
        """INSERT dbo.account_transfers (
               from_cash_account_id, to_cash_account_id, amount, transferred_at,
               outgoing_movement_id, incoming_movement_id, idempotency_key, created_by
           ) OUTPUT INSERTED.account_transfer_id VALUES (?, ?, ?, ?, ?, ?, NEWID(), ?)""",
        outgoing["cash_account_id"], incoming["cash_account_id"], amount, timestamp,
        outgoing["cash_movement_id"], incoming["cash_movement_id"], actor,
    )
    db.execute(
        "UPDATE dbo.cash_movements SET reference_id = ? WHERE cash_movement_id IN (?, ?)",
        transfer_id, outgoing["cash_movement_id"], incoming["cash_movement_id"],
    )
    if commission:
        category = db.scalar("SELECT expense_category_id FROM dbo.expense_categories WHERE name = N'POS Komisyonu'")
        if not category:
            raise DomainError("POS Komisyonu gider kategorisi bulunamadı.", 409)
        commission_date = local_day(timestamp)
        expense_id = db.scalar(
            """INSERT dbo.expenses (
                   expense_category_id, description, document_date, expense_period, amount, created_by
               ) OUTPUT INSERTED.expense_id VALUES (?, ?, ?, ?, ?, ?)""",
            category, f"POS komisyonu · aktarım {transfer_id}", commission_date, commission_date, commission, actor,
        )
        record_cash(
            db, channel=target, direction="O", amount=commission, occurred_at=timestamp,
            source_type="expense", source_id=expense_id, user_id=actor,
            external_reference=reference, description="POS komisyonu",
        )
    return {"account_transfer_id": transfer_id, "amount": amount, "commission": commission}


def register_state(db):
    session = db.one(
        """SELECT TOP (1) s.*, opener.display_name AS opener, closer.display_name AS closer
           FROM dbo.register_sessions AS s
           JOIN dbo.users AS opener ON opener.user_id = s.opened_by
           LEFT JOIN dbo.users AS closer ON closer.user_id = s.closed_by
           ORDER BY CASE WHEN s.closed_at IS NULL THEN 0 ELSE 1 END, s.register_session_id DESC"""
    )
    if session and session["closed_at"] is None:
        session["expected_cash"] = drawer_cash(db, session, now_utc())
    return session


def drawer_cash(db, session, cut):
    delta = db.scalar(
        """SELECT COALESCE(SUM(CASE WHEN direction = 'I' THEN amount ELSE -amount END), 0)
           FROM dbo.cash_movements
           WHERE payment_channel = 'cash'
             AND (register_session_id = ? OR
               (register_session_id IS NULL AND movement_at > ? AND movement_at <= ?))""",
        session["register_session_id"], session["opened_at"], cut,
    )
    return session["opening_cash"] + delta


def open_register(db, actor, payload):
    opening = money_field(payload.get("opening_cash"), "Açılış nakdi", zero_allowed=True)
    register_lock(db)
    if db.scalar("SELECT 1 FROM dbo.register_sessions WHERE closed_at IS NULL"):
        raise DomainError("Fiziksel kasa zaten açık.", 409)
    return db.one(
        """INSERT dbo.register_sessions (opened_at, opening_cash, opened_by)
           OUTPUT INSERTED.register_session_id, INSERTED.opening_cash, INSERTED.opened_at
           VALUES (?, ?, ?)""",
        now_utc(), opening, actor,
    )


def close_register(db, actor, payload):
    counted = money_field(payload.get("counted_cash"), "Fiilî nakit", zero_allowed=True)
    note = text_field(payload.get("note"), "Kapanış açıklaması", 500)
    register_lock(db)
    session = db.one(
        """SELECT register_session_id, opening_cash, opened_at
           FROM dbo.register_sessions WITH (UPDLOCK, HOLDLOCK)
           WHERE closed_at IS NULL"""
    )
    if not session:
        raise DomainError("Açık fiziksel kasa bulunamadı.", 409)
    cut = now_utc()
    expected = drawer_cash(db, session, cut)
    difference = counted - expected
    if difference and not note:
        raise DomainError("Kasa farkı için kapanış açıklaması gerekli.")
    return db.one(
        """UPDATE dbo.register_sessions
           SET closed_at = ?, expected_cash = ?, counted_cash = ?, difference = ?, closing_note = ?, closed_by = ?
           OUTPUT INSERTED.register_session_id, INSERTED.closed_at, INSERTED.expected_cash,
                  INSERTED.counted_cash, INSERTED.difference
           WHERE register_session_id = ?""",
        cut, expected, counted, difference, note, actor, session["register_session_id"],
    )
