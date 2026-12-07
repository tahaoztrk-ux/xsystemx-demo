SET XACT_ABORT ON;
SET ANSI_NULLS ON;
SET ANSI_PADDING ON;
SET ANSI_WARNINGS ON;
SET ARITHABORT ON;
SET CONCAT_NULL_YIELDS_NULL ON;
SET NUMERIC_ROUNDABORT OFF;
SET QUOTED_IDENTIFIER ON;

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @lock_result int;
    EXEC @lock_result = sys.sp_getapplock
        @Resource = N'xSYSTEMx.schema', @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = 15000;
    IF @lock_result < 0
        THROW 51001, N'Şema güncelleme kilidi alınamadı.', 1;

    IF OBJECT_ID(N'dbo.operation_requests', N'U') IS NULL
        THROW 51000, N'Önce 001_additions.sql güncellemesini bu veritabanına kurun.', 1;

    IF OBJECT_ID(N'dbo.CK_purchase_orders_status', N'C') IS NOT NULL
       AND OBJECT_DEFINITION(OBJECT_ID(N'dbo.CK_purchase_orders_status')) NOT LIKE N'%''draft''%'
        ALTER TABLE dbo.purchase_orders DROP CONSTRAINT CK_purchase_orders_status;
    IF OBJECT_ID(N'dbo.CK_purchase_orders_status', N'C') IS NULL
        ALTER TABLE dbo.purchase_orders WITH CHECK ADD CONSTRAINT CK_purchase_orders_status
            CHECK (status IN ('draft', 'open', 'partial', 'received', 'cancelled'));

    IF OBJECT_ID(N'dbo.CK_products_last_purchase_cost', N'C') IS NULL
        ALTER TABLE dbo.products WITH CHECK ADD CONSTRAINT CK_products_last_purchase_cost
            CHECK (last_purchase_cost IS NULL OR last_purchase_cost >= 0);

    IF OBJECT_ID(N'dbo.CK_stock_locations_sellability', N'C') IS NULL
        ALTER TABLE dbo.stock_locations WITH CHECK ADD CONSTRAINT CK_stock_locations_sellability
            CHECK ((location_type IN ('warehouse', 'display') AND is_sellable = 1)
                OR (location_type IN ('defective', 'inspection') AND is_sellable = 0));

    IF OBJECT_ID(N'dbo.CK_sale_return_lines_refund_tax_amount', N'C') IS NULL
        ALTER TABLE dbo.sale_return_lines WITH CHECK ADD CONSTRAINT CK_sale_return_lines_refund_tax_amount
            CHECK (refund_tax_amount IS NULL OR refund_tax_amount BETWEEN 0 AND refund_amount);

    IF OBJECT_ID(N'dbo.CK_sale_return_payments_one_original', N'C') IS NOT NULL
       AND OBJECT_DEFINITION(OBJECT_ID(N'dbo.CK_sale_return_payments_one_original')) NOT LIKE N'%original_exchange_payment_id%'
        ALTER TABLE dbo.sale_return_payments DROP CONSTRAINT CK_sale_return_payments_one_original;
    IF OBJECT_ID(N'dbo.CK_sale_return_payments_one_original', N'C') IS NULL
        ALTER TABLE dbo.sale_return_payments WITH CHECK ADD CONSTRAINT CK_sale_return_payments_one_original
            CHECK ((CASE WHEN original_sale_payment_id IS NULL THEN 0 ELSE 1 END
                + CASE WHEN original_financial_settlement_id IS NULL THEN 0 ELSE 1 END
                + CASE WHEN original_exchange_payment_id IS NULL THEN 0 ELSE 1 END) <= 1
                AND (original_exchange_payment_id IS NULL OR original_exchange_payment_id <> sale_return_payment_id));

    IF OBJECT_ID(N'dbo.CK_sale_return_payments_status', N'C') IS NOT NULL
       AND OBJECT_DEFINITION(OBJECT_ID(N'dbo.CK_sale_return_payments_status')) NOT LIKE N'%''exchanged''%'
        ALTER TABLE dbo.sale_return_payments DROP CONSTRAINT CK_sale_return_payments_status;
    IF OBJECT_ID(N'dbo.CK_sale_return_payments_status', N'C') IS NULL
        ALTER TABLE dbo.sale_return_payments WITH CHECK ADD CONSTRAINT CK_sale_return_payments_status
            CHECK (status IN ('pending', 'completed', 'reversed', 'exchanged'));

    IF OBJECT_ID(N'dbo.CK_sale_return_payments_completion', N'C') IS NOT NULL
       AND OBJECT_DEFINITION(OBJECT_ID(N'dbo.CK_sale_return_payments_completion')) NOT LIKE N'%''exchanged''%'
        ALTER TABLE dbo.sale_return_payments DROP CONSTRAINT CK_sale_return_payments_completion;
    IF OBJECT_ID(N'dbo.CK_sale_return_payments_completion', N'C') IS NULL
        ALTER TABLE dbo.sale_return_payments WITH CHECK ADD CONSTRAINT CK_sale_return_payments_completion
            CHECK ((status = 'completed' AND cash_movement_id IS NOT NULL)
                OR (status IN ('pending', 'exchanged') AND cash_movement_id IS NULL)
                OR status = 'reversed');

    IF OBJECT_ID(N'dbo.CK_planned_cashflows_accountability', N'C') IS NULL
        ALTER TABLE dbo.planned_cashflows WITH CHECK ADD CONSTRAINT CK_planned_cashflows_accountability
            CHECK ((customer_id IS NULL OR supplier_id IS NULL) AND (completed_at IS NULL AND completed_by IS NULL
                OR flow_type = 'task' AND status = 'completed' AND completed_at IS NOT NULL AND completed_by IS NOT NULL));

    IF OBJECT_ID(N'dbo.CK_planned_cashflows_link_type', N'C') IS NULL
        ALTER TABLE dbo.planned_cashflows WITH CHECK ADD CONSTRAINT CK_planned_cashflows_link_type
            CHECK (financial_obligation_id IS NULL OR (flow_type IN ('payment', 'collection') AND amount > 0 AND amount IS NOT NULL));

    IF OBJECT_ID(N'dbo.CK_cash_movements_register_channel', N'C') IS NULL
        ALTER TABLE dbo.cash_movements WITH CHECK ADD CONSTRAINT CK_cash_movements_register_channel
            CHECK (register_session_id IS NULL OR payment_channel = 'cash');

    IF OBJECT_ID(N'dbo.CK_cash_movements_no_self_reversal', N'C') IS NULL
        ALTER TABLE dbo.cash_movements WITH CHECK ADD CONSTRAINT CK_cash_movements_no_self_reversal
            CHECK (reversal_of_movement_id IS NULL OR reversal_of_movement_id <> cash_movement_id);

    IF OBJECT_ID(N'dbo.CK_stock_movements_no_self_reversal', N'C') IS NULL
        ALTER TABLE dbo.stock_movements WITH CHECK ADD CONSTRAINT CK_stock_movements_no_self_reversal
            CHECK (reversal_of_movement_id IS NULL OR reversal_of_movement_id <> stock_movement_id);

    IF OBJECT_ID(N'dbo.CK_register_sessions_close', N'C') IS NULL
        ALTER TABLE dbo.register_sessions WITH CHECK ADD CONSTRAINT CK_register_sessions_close
            CHECK ((closed_at IS NULL AND closed_by IS NULL AND expected_cash IS NULL AND counted_cash IS NULL AND difference IS NULL)
                OR (closed_at IS NOT NULL AND closed_at >= opened_at AND closed_by IS NOT NULL
                    AND expected_cash IS NOT NULL AND counted_cash IS NOT NULL AND difference IS NOT NULL
                    AND difference = counted_cash - expected_cash));

    IF OBJECT_ID(N'dbo.UQ_cash_accounts_account_channel', N'UQ') IS NULL
        ALTER TABLE dbo.cash_accounts ADD CONSTRAINT UQ_cash_accounts_account_channel UNIQUE (cash_account_id, payment_channel);

    IF OBJECT_ID(N'dbo.FK_cash_movements_account_channel', N'F') IS NULL
        ALTER TABLE dbo.cash_movements WITH CHECK ADD CONSTRAINT FK_cash_movements_account_channel
            FOREIGN KEY (cash_account_id, payment_channel) REFERENCES dbo.cash_accounts(cash_account_id, payment_channel);

    IF OBJECT_ID(N'dbo.FK_sale_payments_account_channel', N'F') IS NULL
        ALTER TABLE dbo.sale_payments WITH CHECK ADD CONSTRAINT FK_sale_payments_account_channel
            FOREIGN KEY (cash_account_id, payment_channel) REFERENCES dbo.cash_accounts(cash_account_id, payment_channel);

    IF OBJECT_ID(N'dbo.FK_sale_return_payments_account_channel', N'F') IS NULL
        ALTER TABLE dbo.sale_return_payments WITH CHECK ADD CONSTRAINT FK_sale_return_payments_account_channel
            FOREIGN KEY (cash_account_id, payment_channel) REFERENCES dbo.cash_accounts(cash_account_id, payment_channel);

    IF OBJECT_ID(N'dbo.UQ_purchase_orders_order_supplier', N'UQ') IS NULL
        ALTER TABLE dbo.purchase_orders ADD CONSTRAINT UQ_purchase_orders_order_supplier UNIQUE (purchase_order_id, supplier_id);

    IF OBJECT_ID(N'dbo.FK_goods_receipts_order_supplier', N'F') IS NULL
        ALTER TABLE dbo.goods_receipts WITH CHECK ADD CONSTRAINT FK_goods_receipts_order_supplier
            FOREIGN KEY (purchase_order_id, supplier_id) REFERENCES dbo.purchase_orders(purchase_order_id, supplier_id);

    IF OBJECT_ID(N'dbo.UQ_goods_receipts_receipt_supplier', N'UQ') IS NULL
        ALTER TABLE dbo.goods_receipts ADD CONSTRAINT UQ_goods_receipts_receipt_supplier UNIQUE (goods_receipt_id, supplier_id);

    IF OBJECT_ID(N'dbo.FK_supplier_returns_receipt_supplier', N'F') IS NULL
        ALTER TABLE dbo.supplier_returns WITH CHECK ADD CONSTRAINT FK_supplier_returns_receipt_supplier
            FOREIGN KEY (source_goods_receipt_id, supplier_id) REFERENCES dbo.goods_receipts(goods_receipt_id, supplier_id);

    IF OBJECT_ID(N'dbo.UQ_supplier_invoices_invoice_supplier', N'UQ') IS NULL
        ALTER TABLE dbo.supplier_invoices ADD CONSTRAINT UQ_supplier_invoices_invoice_supplier UNIQUE (supplier_invoice_id, supplier_id);

    IF OBJECT_ID(N'dbo.FK_supplier_returns_invoice_supplier', N'F') IS NULL
        ALTER TABLE dbo.supplier_returns WITH CHECK ADD CONSTRAINT FK_supplier_returns_invoice_supplier
            FOREIGN KEY (supplier_invoice_id, supplier_id) REFERENCES dbo.supplier_invoices(supplier_invoice_id, supplier_id);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.planned_cashflows') AND name = N'UX_planned_cashflows_recurrence')
        CREATE UNIQUE INDEX UX_planned_cashflows_recurrence ON dbo.planned_cashflows(recurrence_key) WHERE recurrence_key IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.planned_cashflows') AND name = N'UX_planned_cashflows_obligation')
        CREATE UNIQUE INDEX UX_planned_cashflows_obligation ON dbo.planned_cashflows(financial_obligation_id) WHERE financial_obligation_id IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.register_sessions') AND name = N'UX_register_sessions_open')
        CREATE UNIQUE INDEX UX_register_sessions_open ON dbo.register_sessions(closed_at) WHERE closed_at IS NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.cash_accounts') AND name = N'UX_cash_accounts_drawer')
        CREATE UNIQUE INDEX UX_cash_accounts_drawer ON dbo.cash_accounts(payment_channel) WHERE payment_channel = 'cash';

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.stock_locations') AND name = N'UX_stock_locations_type')
        CREATE UNIQUE INDEX UX_stock_locations_type ON dbo.stock_locations(location_type);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.cash_movements') AND name = N'UX_cash_movements_reversal')
        CREATE UNIQUE INDEX UX_cash_movements_reversal ON dbo.cash_movements(reversal_of_movement_id) WHERE reversal_of_movement_id IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.stock_movements') AND name = N'UX_stock_movements_reversal')
        CREATE UNIQUE INDEX UX_stock_movements_reversal ON dbo.stock_movements(reversal_of_movement_id) WHERE reversal_of_movement_id IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.sale_returns') AND name = N'UX_sale_returns_cancellation')
        CREATE UNIQUE INDEX UX_sale_returns_cancellation ON dbo.sale_returns(sale_id) WHERE is_cancellation = 1;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.shipments') AND name = N'UX_shipments_freight_expense')
        CREATE UNIQUE INDEX UX_shipments_freight_expense ON dbo.shipments(freight_expense_id) WHERE freight_expense_id IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.cashflow_settlements') AND name = N'UX_cashflow_settlements_movement')
        CREATE UNIQUE INDEX UX_cashflow_settlements_movement ON dbo.cashflow_settlements(cash_movement_id);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.sale_return_payments') AND name = N'UX_sale_return_payments_movement')
        CREATE UNIQUE INDEX UX_sale_return_payments_movement ON dbo.sale_return_payments(cash_movement_id) WHERE cash_movement_id IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.sale_payments') AND name = N'UX_sale_payments_movement')
        CREATE UNIQUE INDEX UX_sale_payments_movement ON dbo.sale_payments(cash_movement_id) WHERE cash_movement_id IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.financial_settlement_allocations') AND name = N'IX_financial_settlement_allocations_obligation')
        CREATE INDEX IX_financial_settlement_allocations_obligation ON dbo.financial_settlement_allocations(financial_obligation_id) INCLUDE (amount);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.cashflow_settlements') AND name = N'IX_cashflow_settlements_plan')
        CREATE INDEX IX_cashflow_settlements_plan ON dbo.cashflow_settlements(planned_cashflow_id) INCLUDE (amount, settled_at);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.sale_return_lines') AND name = N'IX_sale_return_lines_sale_line')
        CREATE INDEX IX_sale_return_lines_sale_line ON dbo.sale_return_lines(sale_line_id) INCLUDE (quantity, refund_amount, refund_tax_amount);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.sale_inspections') AND name = N'IX_sale_inspections_due_status')
        CREATE INDEX IX_sale_inspections_due_status ON dbo.sale_inspections(due_date, status) INCLUDE (sale_line_id, responsible_user_id);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.goods_receipt_lines') AND name = N'IX_goods_receipt_lines_order_line')
        CREATE INDEX IX_goods_receipt_lines_order_line ON dbo.goods_receipt_lines(purchase_order_line_id) INCLUDE (goods_receipt_id, received_quantity);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.goods_receipt_lines') AND name = N'IX_goods_receipt_lines_product')
        CREATE INDEX IX_goods_receipt_lines_product ON dbo.goods_receipt_lines(product_id) INCLUDE (goods_receipt_id, unit_cost);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.stock_movements') AND name = N'IX_stock_movements_reference')
        CREATE INDEX IX_stock_movements_reference ON dbo.stock_movements(reference_type, reference_id);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.cash_movements') AND name = N'IX_cash_movements_reference')
        CREATE INDEX IX_cash_movements_reference ON dbo.cash_movements(reference_type, reference_id);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.cash_movements') AND name = N'IX_cash_movements_register')
        CREATE INDEX IX_cash_movements_register ON dbo.cash_movements(register_session_id) INCLUDE (direction, amount) WHERE register_session_id IS NOT NULL;

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.expenses') AND name = N'IX_expenses_period')
        CREATE INDEX IX_expenses_period ON dbo.expenses(expense_period, status) INCLUDE (amount, expense_category_id, is_operating);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.incomes') AND name = N'IX_incomes_period')
        CREATE INDEX IX_incomes_period ON dbo.incomes(income_period, status) INCLUDE (amount, income_type);

    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.documents') AND name = N'IX_documents_period_status')
        CREATE INDEX IX_documents_period_status ON dbo.documents(period_date, delivery_status) INCLUDE (document_type, delivery_due_date);

    INSERT dbo.roles (role_code, role_name)
    SELECT defaults.role_code, defaults.role_name
    FROM (VALUES ('admin', N'Yönetici'), ('cashier', N'Kasiyer'), ('purchasing', N'Satın Alma'),
                 ('warehouse', N'Depo ve Lojistik'), ('accounting', N'Muhasebe')) AS defaults (role_code, role_name)
    WHERE NOT EXISTS (SELECT 1 FROM dbo.roles AS existing WHERE existing.role_code = defaults.role_code);

    INSERT dbo.expense_categories (name)
    SELECT defaults.name
    FROM (VALUES (N'Kira'), (N'Elektrik / Su / Doğalgaz'), (N'İnternet / Telefon'), (N'Muhasebeci'),
                 (N'Personel'), (N'Lojistik / Kargo / Nakliye'), (N'Ambalaj / Sarf'), (N'Bakım / Onarım'),
                 (N'POS Komisyonu'), (N'Vergi / SGK'), (N'Fire'), (N'Diğer')) AS defaults (name)
    WHERE NOT EXISTS (SELECT 1 FROM dbo.expense_categories AS existing WHERE existing.name = defaults.name);

    INSERT dbo.income_categories (name)
    SELECT defaults.name
    FROM (VALUES (N'Satış Dışı Gelir'), (N'Toptan Tahsilat'), (N'Harici Tahsilat'), (N'Diğer')) AS defaults (name)
    WHERE NOT EXISTS (SELECT 1 FROM dbo.income_categories AS existing WHERE existing.name = defaults.name);

    -- Eski ürünlere, yalnızca kesinleşmiş bir mal kabulden bilinen son alış fiyatını ekle.
    UPDATE product
    SET last_purchase_cost = latest.unit_cost
    FROM dbo.products AS product
    CROSS APPLY (
        SELECT TOP (1) line.unit_cost
        FROM dbo.goods_receipt_lines AS line
        JOIN dbo.goods_receipts AS receipt ON receipt.goods_receipt_id = line.goods_receipt_id
        WHERE line.product_id = product.product_id AND receipt.status = 'posted'
        ORDER BY receipt.received_at DESC, line.goods_receipt_line_id DESC
    ) AS latest
    WHERE product.last_purchase_cost IS NULL;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
