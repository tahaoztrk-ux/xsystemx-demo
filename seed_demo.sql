-- İsteğe bağlı örnek veri. Kurulu hedef veritabanına açıkça uygulanır.
-- Demo kayıtları bütün olarak bir kez kurulur. Uygulama aynı verileri düzenleyebilir.
SET XACT_ABORT ON;
SET NOCOUNT ON;

BEGIN TRY
    BEGIN TRANSACTION;

    IF OBJECT_ID(N'dbo.demo_seed_runs', N'U') IS NULL
        THROW 51010, N'Demo verisinden önce şema güncellemelerini çalıştırın.', 1;

    DECLARE @lock_result int;
    EXEC @lock_result = sys.sp_getapplock
        @Resource = N'xSYSTEMx.demo.v1', @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = 15000;
    IF @lock_result < 0
        THROW 51011, N'Demo veri kilidi alınamadı.', 1;

    IF EXISTS (SELECT 1 FROM dbo.demo_seed_runs WHERE seed_name = 'retail-v1')
    BEGIN
        COMMIT TRANSACTION;
        RETURN;
    END;

    IF EXISTS (SELECT 1 FROM dbo.users WHERE username = N'__demo_seed__')
       OR EXISTS (SELECT 1 FROM dbo.categories WHERE name = N'DEMO / Giyim')
       OR EXISTS (SELECT 1 FROM dbo.suppliers WHERE name = N'DEMO Tekstil Tedarikçisi')
       OR EXISTS (SELECT 1 FROM dbo.customers WHERE name = N'DEMO Mağaza Müşterisi')
        THROW 51012, N'Demo anahtarı mevcut bir kayıtla çakışıyor. Veriler değiştirilmedi.', 1;

    DECLARE @now datetime2(0) = SYSUTCDATETIME();
    DECLARE @today date = CONVERT(date, @now AT TIME ZONE 'UTC' AT TIME ZONE 'Turkey Standard Time');
    DECLARE @period date = DATEFROMPARTS(YEAR(@today), MONTH(@today), 1);
    DECLARE @invoice_due date = DATEADD(day, 3, @today);
    DECLARE @expense_due date = DATEADD(day, 5, @today);
    DECLARE @warehouse int = (SELECT location_id FROM dbo.stock_locations WHERE location_code = 'WAREHOUSE' AND is_sellable = 1);
    DECLARE @display int = (SELECT location_id FROM dbo.stock_locations WHERE location_code = 'DISPLAY' AND is_sellable = 1);
    DECLARE @defective int = (SELECT location_id FROM dbo.stock_locations WHERE location_code = 'DEFECTIVE' AND is_sellable = 0);
    DECLARE @card_account int = (SELECT cash_account_id FROM dbo.cash_accounts WHERE account_code = 'CREDIT_CARD' AND is_active = 1);
    DECLARE @expense_category int = (SELECT expense_category_id FROM dbo.expense_categories WHERE name = N'Elektrik / Su / Doğalgaz' AND is_active = 1);

    IF @warehouse IS NULL OR @display IS NULL OR @defective IS NULL OR @card_account IS NULL OR @expense_category IS NULL
        THROW 51013, N'Demo için gerekli stok konumu, kredi kartı hesabı veya gider kategorisi bulunamadı.', 1;

    INSERT dbo.users (username, password_hash, display_name, is_active)
    VALUES (N'__demo_seed__', N'!deactivated', N'Demo Kurulumu', 0);
    DECLARE @actor int = CONVERT(int, SCOPE_IDENTITY());

    INSERT dbo.categories (name) VALUES (N'DEMO / Giyim');
    DECLARE @category int = CONVERT(int, SCOPE_IDENTITY());

    INSERT dbo.suppliers (name) VALUES (N'DEMO Tekstil Tedarikçisi');
    DECLARE @supplier bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.customers (name) VALUES (N'DEMO Mağaza Müşterisi');
    DECLARE @customer bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.products (category_id, stock_code, barcode, name, purchase_cost, last_purchase_cost, sale_price, display_target, critical_stock)
    VALUES (@category, N'DEMO-TS-BEYAZ-M', N'DEMO10000001', N'DEMO Pamuklu Tişört / Beyaz / M', 500, 500, 1050, 3, 5);
    DECLARE @shirt bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.products (category_id, stock_code, barcode, name, purchase_cost, last_purchase_cost, sale_price, display_target, critical_stock)
    VALUES (@category, N'DEMO-SWEAT', N'DEMO10000002', N'DEMO Sweatshirt', 450, 450, 800, 5, 3);
    DECLARE @sweatshirt bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.purchase_orders (order_number, supplier_id, ordered_at, expected_at, status, created_by)
    VALUES (N'DEMO-SIP-001', @supplier, DATEADD(day, -2, @now), DATEADD(day, 2, @now), 'partial', @actor);
    DECLARE @order bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.purchase_order_lines (purchase_order_id, product_id, ordered_quantity, unit_cost)
    VALUES (@order, @shirt, 10, 500);
    DECLARE @order_line bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.goods_receipts (receipt_number, purchase_order_id, supplier_id, received_at, delivery_note_number, received_by)
    VALUES (N'DEMO-MK-001', @order, @supplier, DATEADD(day, -1, @now), N'DEMO-IRS-001', @actor);
    DECLARE @receipt bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.goods_receipt_lines (goods_receipt_id, purchase_order_line_id, product_id, received_quantity, damaged_quantity, unit_cost)
    VALUES (@receipt, @order_line, @shirt, 6, 1, 500);
    DECLARE @receipt_line bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.goods_receipts (receipt_number, supplier_id, received_at, delivery_note_number, received_by)
    VALUES (N'DEMO-MK-002', @supplier, DATEADD(day, -1, @now), N'DEMO-IRS-002', @actor);
    DECLARE @extra_receipt bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.goods_receipt_lines (goods_receipt_id, product_id, received_quantity, damaged_quantity, unit_cost)
    VALUES (@extra_receipt, @sweatshirt, 3, 0, 450);

    INSERT dbo.stock_movements (product_id, quantity, from_location_id, to_location_id, movement_type, reference_type,
                                reference_id, unit_cost, moved_at, user_id, description)
    VALUES (@shirt, 5, NULL, @warehouse, 'receipt', 'goods_receipt', @receipt, 500, DATEADD(day, -1, @now), @actor, N'DEMO sağlam teslim'),
           (@shirt, 1, NULL, @defective, 'receipt', 'goods_receipt', @receipt, 500, DATEADD(day, -1, @now), @actor, N'DEMO hasarlı teslim'),
           (@sweatshirt, 3, NULL, @warehouse, 'receipt', 'goods_receipt', @extra_receipt, 450, DATEADD(day, -1, @now), @actor, N'DEMO siparişsiz teslim'),
           (@shirt, 3, @warehouse, @display, 'transfer', 'inventory_transfer', NULL, 500, DATEADD(hour, -1, @now), @actor, N'DEMO vitrine yerleştirme'),
           (@sweatshirt, 2, @warehouse, @display, 'transfer', 'inventory_transfer', NULL, 450, DATEADD(hour, -1, @now), @actor, N'DEMO vitrine yerleştirme');

    INSERT dbo.supplier_invoices (supplier_id, invoice_number, invoice_date, expense_period, due_date, total_amount, created_by)
    VALUES (@supplier, N'DEMO-ALIS-001', @today, @period, @invoice_due, 3000, @actor);
    DECLARE @invoice bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.supplier_invoice_receipts (supplier_invoice_id, goods_receipt_id)
    VALUES (@invoice, @receipt);

    INSERT dbo.supplier_invoice_lines (supplier_invoice_id, goods_receipt_line_id, product_id, description, quantity, unit_cost, line_total)
    VALUES (@invoice, @receipt_line, @shirt, N'DEMO pamuklu tişört teslimi', 6, 500, 3000);

    INSERT dbo.financial_obligations (balance_type, counterparty_type, counterparty_id, source_type, source_id,
                                     document_date, period_date, due_date, original_amount)
    VALUES ('payable', 'supplier', @supplier, 'supplier_invoice', @invoice, @today, @period, @invoice_due, 3000);
    DECLARE @invoice_obligation bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.planned_cashflows (flow_type, description, amount, due_date, supplier_id, source_type, source_id,
                                  financial_obligation_id, created_by)
    VALUES ('payment', N'DEMO alış faturası ödemesi', 3000, @invoice_due, @supplier, 'supplier_invoice', @invoice, @invoice_obligation, @actor);

    INSERT dbo.sales (receipt_number, customer_id, sold_at, sale_location, subtotal, discount_total, tax_total,
                       total_amount, created_by, idempotency_key)
    VALUES (N'DEMO-FIS-001', @customer, @now, 'store', 1050, 50, 0, 1000, @actor, '410B4F42-58F2-4B1D-9BA4-C466DA5C5991');
    DECLARE @sale bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.sale_lines (sale_id, product_id, source_location_id, quantity, unit_cost_at_sale, unit_sale_price,
                            discount_amount, tax_rate, taxable_amount, tax_amount, line_total)
    VALUES (@sale, @shirt, @display, 1, 500, 1050, 50, 0, 1000, 0, 1000);

    INSERT dbo.stock_movements (product_id, quantity, from_location_id, movement_type, reference_type,
                                reference_id, unit_cost, moved_at, user_id, description)
    VALUES (@shirt, 1, @display, 'sale', 'sale', @sale, 500, @now, @actor, N'DEMO satış');

    INSERT dbo.cash_movements (cash_account_id, direction, amount, movement_at, reference_type, reference_id,
                               payment_channel, external_reference, idempotency_key, user_id, description)
    VALUES (@card_account, 'I', 1000, @now, 'sale', @sale, 'credit_card', N'DEMO-POS-001',
            'CB25AD56-E05C-469E-B55C-0974FA9852AD', @actor, N'DEMO kart satışı');
    DECLARE @sale_movement bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.sale_payments (sale_id, cash_account_id, amount, payment_type, payment_channel, cash_movement_id)
    VALUES (@sale, @card_account, 1000, 'payment', 'credit_card', @sale_movement);

    INSERT dbo.inventory_balances (product_id, location_id, quantity, unit_cost)
    VALUES (@shirt, @warehouse, 2, 500), (@shirt, @display, 2, 500), (@shirt, @defective, 1, 500),
           (@sweatshirt, @warehouse, 1, 450), (@sweatshirt, @display, 2, 450);

    INSERT dbo.expenses (expense_category_id, description, document_number, document_date, expense_period, amount, due_date,
                         supplier_id, created_by)
    VALUES (@expense_category, N'DEMO mağaza elektrik gideri', N'DEMO-GIDER-001', @today, @period, 1500, @expense_due, @supplier, @actor);
    DECLARE @expense bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.financial_obligations (balance_type, counterparty_type, counterparty_id, source_type, source_id,
                                     document_date, period_date, due_date, original_amount)
    VALUES ('payable', 'supplier', @supplier, 'expense', @expense, @today, @period, @expense_due, 1500);
    DECLARE @expense_obligation bigint = CONVERT(bigint, SCOPE_IDENTITY());

    INSERT dbo.planned_cashflows (flow_type, description, amount, due_date, supplier_id, source_type, source_id,
                                  financial_obligation_id, created_by)
    VALUES ('payment', N'DEMO elektrik faturası ödemesi', 1500, @expense_due, @supplier, 'expense', @expense, @expense_obligation, @actor);

    INSERT dbo.planned_cashflows (flow_type, description, amount, due_date, task_type, created_by)
    VALUES ('payment', N'DEMO gelecek dönem elektrik faturası hatırlatması', NULL, DATEADD(month, 1, @expense_due), NULL, @actor),
           ('task', N'DEMO vitrin kontrolü', NULL, @today, 'display', @actor);

    INSERT dbo.documents (document_type, period_date, counterparty_type, counterparty_id, reference_type,
                          reference_id, delivery_due_date, created_by)
    VALUES ('invoice', @period, 'supplier', @supplier, 'expense', @expense, @expense_due, @actor);

    INSERT dbo.demo_seed_runs (seed_name) VALUES ('retail-v1');

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
