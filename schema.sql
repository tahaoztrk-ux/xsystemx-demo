IF DB_ID(N'xSYSTEMx') IS NULL
BEGIN
    EXEC(N'CREATE DATABASE [xSYSTEMx]');
END
GO

USE [xSYSTEMx];
GO

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID(N'dbo.roles', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.roles (
        role_id int IDENTITY(1,1) NOT NULL CONSTRAINT PK_roles PRIMARY KEY,
        role_code varchar(30) NOT NULL CONSTRAINT UQ_roles_role_code UNIQUE,
        role_name nvarchar(80) NOT NULL
    );
END;

IF OBJECT_ID(N'dbo.users', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.users (
        user_id int IDENTITY(1,1) NOT NULL CONSTRAINT PK_users PRIMARY KEY,
        username nvarchar(100) NOT NULL CONSTRAINT UQ_users_username UNIQUE,
        password_hash nvarchar(255) NOT NULL,
        display_name nvarchar(160) NOT NULL,
        is_active bit NOT NULL CONSTRAINT DF_users_is_active DEFAULT (1),
        created_at datetime2(0) NOT NULL CONSTRAINT DF_users_created_at DEFAULT (SYSUTCDATETIME())
    );
END;

IF OBJECT_ID(N'dbo.user_roles', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.user_roles (
        user_id int NOT NULL,
        role_id int NOT NULL,
        CONSTRAINT PK_user_roles PRIMARY KEY (user_id, role_id),
        CONSTRAINT FK_user_roles_users FOREIGN KEY (user_id) REFERENCES dbo.users(user_id),
        CONSTRAINT FK_user_roles_roles FOREIGN KEY (role_id) REFERENCES dbo.roles(role_id)
    );
END;

IF OBJECT_ID(N'dbo.categories', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.categories (
        category_id int IDENTITY(1,1) NOT NULL CONSTRAINT PK_categories PRIMARY KEY,
        name nvarchar(100) NOT NULL CONSTRAINT UQ_categories_name UNIQUE,
        is_active bit NOT NULL CONSTRAINT DF_categories_is_active DEFAULT (1)
    );
END;

IF OBJECT_ID(N'dbo.products', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.products (
        product_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_products PRIMARY KEY,
        category_id int NULL,
        stock_code nvarchar(60) NOT NULL CONSTRAINT UQ_products_stock_code UNIQUE,
        barcode nvarchar(80) NULL,
        name nvarchar(200) NOT NULL,
        purchase_cost decimal(19,4) NOT NULL CONSTRAINT DF_products_purchase_cost DEFAULT (0),
        sale_price decimal(19,4) NOT NULL,
        tax_rate decimal(7,4) NOT NULL CONSTRAINT DF_products_tax_rate DEFAULT (0),
        display_target decimal(19,4) NOT NULL CONSTRAINT DF_products_display_target DEFAULT (0),
        critical_stock decimal(19,4) NOT NULL CONSTRAINT DF_products_critical_stock DEFAULT (0),
        is_active bit NOT NULL CONSTRAINT DF_products_is_active DEFAULT (1),
        created_at datetime2(0) NOT NULL CONSTRAINT DF_products_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_products_categories FOREIGN KEY (category_id) REFERENCES dbo.categories(category_id),
        CONSTRAINT CK_products_purchase_cost CHECK (purchase_cost >= 0),
        CONSTRAINT CK_products_sale_price CHECK (sale_price >= 0),
        CONSTRAINT CK_products_tax_rate CHECK (tax_rate >= 0 AND tax_rate <= 100),
        CONSTRAINT CK_products_display_target CHECK (display_target >= 0),
        CONSTRAINT CK_products_critical_stock CHECK (critical_stock >= 0)
    );
END;

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.products') AND name = N'UX_products_barcode')
    CREATE UNIQUE INDEX UX_products_barcode ON dbo.products(barcode) WHERE barcode IS NOT NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.products') AND name = N'IX_products_name')
    CREATE INDEX IX_products_name ON dbo.products(name) INCLUDE (stock_code, barcode, sale_price, is_active);

IF OBJECT_ID(N'dbo.stock_locations', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.stock_locations (
        location_id int IDENTITY(1,1) NOT NULL CONSTRAINT PK_stock_locations PRIMARY KEY,
        location_code varchar(30) NOT NULL CONSTRAINT UQ_stock_locations_code UNIQUE,
        name nvarchar(80) NOT NULL,
        location_type varchar(20) NOT NULL,
        is_sellable bit NOT NULL,
        CONSTRAINT CK_stock_locations_type CHECK (location_type IN ('warehouse', 'display', 'defective', 'inspection'))
    );
END;

IF NOT EXISTS (SELECT 1 FROM dbo.stock_locations WHERE location_code = 'WAREHOUSE')
    INSERT dbo.stock_locations (location_code, name, location_type, is_sellable) VALUES ('WAREHOUSE', N'Depo', 'warehouse', 1);
IF NOT EXISTS (SELECT 1 FROM dbo.stock_locations WHERE location_code = 'DISPLAY')
    INSERT dbo.stock_locations (location_code, name, location_type, is_sellable) VALUES ('DISPLAY', N'Vitrin', 'display', 1);
IF NOT EXISTS (SELECT 1 FROM dbo.stock_locations WHERE location_code = 'DEFECTIVE')
    INSERT dbo.stock_locations (location_code, name, location_type, is_sellable) VALUES ('DEFECTIVE', N'Defolu', 'defective', 0);
IF NOT EXISTS (SELECT 1 FROM dbo.stock_locations WHERE location_code = 'INSPECTION')
    INSERT dbo.stock_locations (location_code, name, location_type, is_sellable) VALUES ('INSPECTION', N'İnceleme Emaneti', 'inspection', 0);

IF OBJECT_ID(N'dbo.inventory_balances', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.inventory_balances (
        product_id bigint NOT NULL,
        location_id int NOT NULL,
        quantity decimal(19,4) NOT NULL CONSTRAINT DF_inventory_balances_quantity DEFAULT (0),
        unit_cost decimal(19,4) NOT NULL CONSTRAINT DF_inventory_balances_unit_cost DEFAULT (0),
        updated_at datetime2(0) NOT NULL CONSTRAINT DF_inventory_balances_updated_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT PK_inventory_balances PRIMARY KEY (product_id, location_id),
        CONSTRAINT FK_inventory_balances_products FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT FK_inventory_balances_locations FOREIGN KEY (location_id) REFERENCES dbo.stock_locations(location_id),
        CONSTRAINT CK_inventory_balances_quantity CHECK (quantity >= 0),
        CONSTRAINT CK_inventory_balances_unit_cost CHECK (unit_cost >= 0)
    );
END;

IF OBJECT_ID(N'dbo.suppliers', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.suppliers (
        supplier_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_suppliers PRIMARY KEY,
        name nvarchar(200) NOT NULL,
        phone nvarchar(40) NULL,
        email nvarchar(254) NULL,
        tax_number nvarchar(40) NULL,
        is_active bit NOT NULL CONSTRAINT DF_suppliers_is_active DEFAULT (1)
    );
END;

IF OBJECT_ID(N'dbo.customers', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.customers (
        customer_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_customers PRIMARY KEY,
        name nvarchar(200) NOT NULL,
        phone nvarchar(40) NULL,
        email nvarchar(254) NULL,
        is_active bit NOT NULL CONSTRAINT DF_customers_is_active DEFAULT (1)
    );
END;

IF OBJECT_ID(N'dbo.purchase_orders', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.purchase_orders (
        purchase_order_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_purchase_orders PRIMARY KEY,
        order_number nvarchar(60) NOT NULL CONSTRAINT UQ_purchase_orders_number UNIQUE,
        supplier_id bigint NOT NULL,
        ordered_at datetime2(0) NOT NULL,
        expected_at datetime2(0) NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_purchase_orders_status DEFAULT ('open'),
        created_by int NOT NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_purchase_orders_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_purchase_orders_suppliers FOREIGN KEY (supplier_id) REFERENCES dbo.suppliers(supplier_id),
        CONSTRAINT FK_purchase_orders_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_purchase_orders_status CHECK (status IN ('open', 'partial', 'received', 'cancelled'))
    );
END;

IF OBJECT_ID(N'dbo.purchase_order_lines', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.purchase_order_lines (
        purchase_order_line_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_purchase_order_lines PRIMARY KEY,
        purchase_order_id bigint NOT NULL,
        product_id bigint NOT NULL,
        ordered_quantity decimal(19,4) NOT NULL,
        unit_cost decimal(19,4) NOT NULL,
        CONSTRAINT FK_purchase_order_lines_orders FOREIGN KEY (purchase_order_id) REFERENCES dbo.purchase_orders(purchase_order_id),
        CONSTRAINT FK_purchase_order_lines_products FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT UQ_purchase_order_lines_order_product UNIQUE (purchase_order_id, product_id),
        CONSTRAINT CK_purchase_order_lines_quantity CHECK (ordered_quantity > 0),
        CONSTRAINT CK_purchase_order_lines_cost CHECK (unit_cost >= 0)
    );
END;

IF OBJECT_ID(N'dbo.goods_receipts', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.goods_receipts (
        goods_receipt_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_goods_receipts PRIMARY KEY,
        receipt_number nvarchar(60) NOT NULL CONSTRAINT UQ_goods_receipts_number UNIQUE,
        purchase_order_id bigint NULL,
        supplier_id bigint NOT NULL,
        received_at datetime2(0) NOT NULL,
        delivery_note_number nvarchar(80) NULL,
        received_by int NOT NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_goods_receipts_status DEFAULT ('posted'),
        CONSTRAINT FK_goods_receipts_orders FOREIGN KEY (purchase_order_id) REFERENCES dbo.purchase_orders(purchase_order_id),
        CONSTRAINT FK_goods_receipts_suppliers FOREIGN KEY (supplier_id) REFERENCES dbo.suppliers(supplier_id),
        CONSTRAINT FK_goods_receipts_users FOREIGN KEY (received_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_goods_receipts_status CHECK (status IN ('posted', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.goods_receipt_lines', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.goods_receipt_lines (
        goods_receipt_line_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_goods_receipt_lines PRIMARY KEY,
        goods_receipt_id bigint NOT NULL,
        purchase_order_line_id bigint NULL,
        product_id bigint NOT NULL,
        received_quantity decimal(19,4) NOT NULL,
        damaged_quantity decimal(19,4) NOT NULL CONSTRAINT DF_goods_receipt_lines_damaged DEFAULT (0),
        unit_cost decimal(19,4) NOT NULL,
        CONSTRAINT FK_goods_receipt_lines_receipts FOREIGN KEY (goods_receipt_id) REFERENCES dbo.goods_receipts(goods_receipt_id),
        CONSTRAINT FK_goods_receipt_lines_order_lines FOREIGN KEY (purchase_order_line_id) REFERENCES dbo.purchase_order_lines(purchase_order_line_id),
        CONSTRAINT FK_goods_receipt_lines_products FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT CK_goods_receipt_lines_received CHECK (received_quantity > 0),
        CONSTRAINT CK_goods_receipt_lines_damaged CHECK (damaged_quantity >= 0 AND damaged_quantity <= received_quantity),
        CONSTRAINT CK_goods_receipt_lines_cost CHECK (unit_cost >= 0)
    );
END;

IF OBJECT_ID(N'dbo.supplier_invoices', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.supplier_invoices (
        supplier_invoice_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_supplier_invoices PRIMARY KEY,
        supplier_id bigint NOT NULL,
        invoice_number nvarchar(80) NOT NULL,
        invoice_date date NOT NULL,
        expense_period date NOT NULL,
        due_date date NULL,
        total_amount decimal(19,4) NOT NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_supplier_invoices_status DEFAULT ('posted'),
        created_by int NOT NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_supplier_invoices_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_supplier_invoices_suppliers FOREIGN KEY (supplier_id) REFERENCES dbo.suppliers(supplier_id),
        CONSTRAINT FK_supplier_invoices_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT UQ_supplier_invoices_supplier_number UNIQUE (supplier_id, invoice_number),
        CONSTRAINT CK_supplier_invoices_amount CHECK (total_amount >= 0),
        CONSTRAINT CK_supplier_invoices_status CHECK (status IN ('posted', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.supplier_invoice_receipts', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.supplier_invoice_receipts (
        supplier_invoice_id bigint NOT NULL,
        goods_receipt_id bigint NOT NULL,
        CONSTRAINT PK_supplier_invoice_receipts PRIMARY KEY (supplier_invoice_id, goods_receipt_id),
        CONSTRAINT FK_supplier_invoice_receipts_invoice FOREIGN KEY (supplier_invoice_id) REFERENCES dbo.supplier_invoices(supplier_invoice_id),
        CONSTRAINT FK_supplier_invoice_receipts_receipt FOREIGN KEY (goods_receipt_id) REFERENCES dbo.goods_receipts(goods_receipt_id)
    );
END;

IF OBJECT_ID(N'dbo.supplier_invoice_lines', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.supplier_invoice_lines (
        supplier_invoice_line_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_supplier_invoice_lines PRIMARY KEY,
        supplier_invoice_id bigint NOT NULL,
        goods_receipt_line_id bigint NULL,
        product_id bigint NULL,
        description nvarchar(300) NOT NULL,
        quantity decimal(19,4) NULL,
        unit_cost decimal(19,4) NULL,
        line_total decimal(19,4) NOT NULL,
        CONSTRAINT FK_supplier_invoice_lines_invoice FOREIGN KEY (supplier_invoice_id) REFERENCES dbo.supplier_invoices(supplier_invoice_id),
        CONSTRAINT FK_supplier_invoice_lines_receipt_line FOREIGN KEY (goods_receipt_line_id) REFERENCES dbo.goods_receipt_lines(goods_receipt_line_id),
        CONSTRAINT FK_supplier_invoice_lines_product FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT CK_supplier_invoice_lines_quantity CHECK (quantity IS NULL OR quantity > 0),
        CONSTRAINT CK_supplier_invoice_lines_cost CHECK (unit_cost IS NULL OR unit_cost >= 0),
        CONSTRAINT CK_supplier_invoice_lines_total CHECK (line_total >= 0)
    );
END;

IF OBJECT_ID(N'dbo.supplier_returns', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.supplier_returns (
        supplier_return_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_supplier_returns PRIMARY KEY,
        return_number nvarchar(60) NOT NULL CONSTRAINT UQ_supplier_returns_number UNIQUE,
        supplier_id bigint NOT NULL,
        supplier_invoice_id bigint NULL,
        returned_at datetime2(0) NOT NULL,
        reason nvarchar(500) NOT NULL,
        created_by int NOT NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_supplier_returns_status DEFAULT ('posted'),
        CONSTRAINT FK_supplier_returns_suppliers FOREIGN KEY (supplier_id) REFERENCES dbo.suppliers(supplier_id),
        CONSTRAINT FK_supplier_returns_invoices FOREIGN KEY (supplier_invoice_id) REFERENCES dbo.supplier_invoices(supplier_invoice_id),
        CONSTRAINT FK_supplier_returns_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_supplier_returns_status CHECK (status IN ('posted', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.supplier_return_lines', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.supplier_return_lines (
        supplier_return_line_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_supplier_return_lines PRIMARY KEY,
        supplier_return_id bigint NOT NULL,
        product_id bigint NOT NULL,
        quantity decimal(19,4) NOT NULL,
        unit_cost decimal(19,4) NOT NULL,
        CONSTRAINT FK_supplier_return_lines_returns FOREIGN KEY (supplier_return_id) REFERENCES dbo.supplier_returns(supplier_return_id),
        CONSTRAINT FK_supplier_return_lines_products FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT CK_supplier_return_lines_quantity CHECK (quantity > 0),
        CONSTRAINT CK_supplier_return_lines_cost CHECK (unit_cost >= 0)
    );
END;

IF OBJECT_ID(N'dbo.sales', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.sales (
        sale_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_sales PRIMARY KEY,
        receipt_number nvarchar(60) NOT NULL CONSTRAINT UQ_sales_receipt_number UNIQUE,
        customer_id bigint NULL,
        sold_at datetime2(0) NOT NULL,
        sale_location varchar(20) NOT NULL,
        subtotal decimal(19,4) NOT NULL,
        discount_total decimal(19,4) NOT NULL CONSTRAINT DF_sales_discount DEFAULT (0),
        tax_total decimal(19,4) NOT NULL CONSTRAINT DF_sales_tax DEFAULT (0),
        total_amount decimal(19,4) NOT NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_sales_status DEFAULT ('posted'),
        created_by int NOT NULL,
        idempotency_key uniqueidentifier NOT NULL CONSTRAINT UQ_sales_idempotency UNIQUE,
        exchange_id uniqueidentifier NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_sales_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_sales_customers FOREIGN KEY (customer_id) REFERENCES dbo.customers(customer_id),
        CONSTRAINT FK_sales_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_sales_location CHECK (sale_location IN ('store', 'other')),
        CONSTRAINT CK_sales_amounts CHECK (subtotal >= 0 AND discount_total >= 0 AND tax_total >= 0 AND total_amount >= 0),
        CONSTRAINT CK_sales_status CHECK (status IN ('posted', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.sale_lines', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.sale_lines (
        sale_line_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_sale_lines PRIMARY KEY,
        sale_id bigint NOT NULL,
        product_id bigint NOT NULL,
        source_location_id int NOT NULL,
        quantity decimal(19,4) NOT NULL,
        unit_cost_at_sale decimal(19,4) NOT NULL,
        unit_sale_price decimal(19,4) NOT NULL,
        discount_amount decimal(19,4) NOT NULL CONSTRAINT DF_sale_lines_discount DEFAULT (0),
        tax_rate decimal(7,4) NOT NULL CONSTRAINT DF_sale_lines_tax_rate DEFAULT (0),
        taxable_amount decimal(19,4) NOT NULL,
        tax_amount decimal(19,4) NOT NULL CONSTRAINT DF_sale_lines_tax DEFAULT (0),
        line_total decimal(19,4) NOT NULL,
        CONSTRAINT FK_sale_lines_sales FOREIGN KEY (sale_id) REFERENCES dbo.sales(sale_id),
        CONSTRAINT FK_sale_lines_products FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT FK_sale_lines_locations FOREIGN KEY (source_location_id) REFERENCES dbo.stock_locations(location_id),
        CONSTRAINT CK_sale_lines_quantity CHECK (quantity > 0),
        CONSTRAINT CK_sale_lines_values CHECK (unit_cost_at_sale >= 0 AND unit_sale_price >= 0 AND discount_amount >= 0 AND taxable_amount >= 0 AND tax_amount >= 0 AND line_total >= 0),
        CONSTRAINT CK_sale_lines_tax_rate CHECK (tax_rate >= 0 AND tax_rate <= 100)
    );
END;

IF OBJECT_ID(N'dbo.stock_movements', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.stock_movements (
        stock_movement_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_stock_movements PRIMARY KEY,
        product_id bigint NOT NULL,
        quantity decimal(19,4) NOT NULL,
        from_location_id int NULL,
        to_location_id int NULL,
        movement_type varchar(30) NOT NULL,
        reference_type varchar(30) NOT NULL,
        reference_id bigint NULL,
        unit_cost decimal(19,4) NOT NULL,
        moved_at datetime2(0) NOT NULL CONSTRAINT DF_stock_movements_moved_at DEFAULT (SYSUTCDATETIME()),
        user_id int NOT NULL,
        description nvarchar(500) NULL,
        reversal_of_movement_id bigint NULL,
        CONSTRAINT FK_stock_movements_products FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT FK_stock_movements_from_location FOREIGN KEY (from_location_id) REFERENCES dbo.stock_locations(location_id),
        CONSTRAINT FK_stock_movements_to_location FOREIGN KEY (to_location_id) REFERENCES dbo.stock_locations(location_id),
        CONSTRAINT FK_stock_movements_users FOREIGN KEY (user_id) REFERENCES dbo.users(user_id),
        CONSTRAINT FK_stock_movements_reversal FOREIGN KEY (reversal_of_movement_id) REFERENCES dbo.stock_movements(stock_movement_id),
        CONSTRAINT CK_stock_movements_quantity CHECK (quantity > 0),
        CONSTRAINT CK_stock_movements_cost CHECK (unit_cost >= 0),
        CONSTRAINT CK_stock_movements_locations CHECK (from_location_id IS NOT NULL OR to_location_id IS NOT NULL),
        CONSTRAINT CK_stock_movements_different_locations CHECK (from_location_id IS NULL OR to_location_id IS NULL OR from_location_id <> to_location_id)
    );
END;

IF OBJECT_ID(N'dbo.cash_accounts', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.cash_accounts (
        cash_account_id int IDENTITY(1,1) NOT NULL CONSTRAINT PK_cash_accounts PRIMARY KEY,
        account_code varchar(30) NOT NULL CONSTRAINT UQ_cash_accounts_code UNIQUE,
        name nvarchar(100) NOT NULL,
        payment_channel varchar(20) NOT NULL,
        is_active bit NOT NULL CONSTRAINT DF_cash_accounts_is_active DEFAULT (1),
        CONSTRAINT CK_cash_accounts_channel CHECK (payment_channel IN ('cash', 'credit_card', 'debit_card', 'bank_transfer'))
    );
END;

IF NOT EXISTS (SELECT 1 FROM dbo.cash_accounts WHERE account_code = 'CASH')
    INSERT dbo.cash_accounts (account_code, name, payment_channel) VALUES ('CASH', N'Fiziksel Kasa', 'cash');
IF NOT EXISTS (SELECT 1 FROM dbo.cash_accounts WHERE account_code = 'CREDIT_CARD')
    INSERT dbo.cash_accounts (account_code, name, payment_channel) VALUES ('CREDIT_CARD', N'Kredi Kartı', 'credit_card');
IF NOT EXISTS (SELECT 1 FROM dbo.cash_accounts WHERE account_code = 'DEBIT_CARD')
    INSERT dbo.cash_accounts (account_code, name, payment_channel) VALUES ('DEBIT_CARD', N'Banka Kartı', 'debit_card');
IF NOT EXISTS (SELECT 1 FROM dbo.cash_accounts WHERE account_code = 'BANK_TRANSFER')
    INSERT dbo.cash_accounts (account_code, name, payment_channel) VALUES ('BANK_TRANSFER', N'Havale / EFT', 'bank_transfer');

IF OBJECT_ID(N'dbo.cash_movements', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.cash_movements (
        cash_movement_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_cash_movements PRIMARY KEY,
        cash_account_id int NOT NULL,
        direction char(1) NOT NULL,
        amount decimal(19,4) NOT NULL,
        movement_at datetime2(0) NOT NULL,
        reference_type varchar(30) NOT NULL,
        reference_id bigint NULL,
        payment_channel varchar(20) NOT NULL,
        external_reference nvarchar(120) NULL,
        idempotency_key uniqueidentifier NOT NULL CONSTRAINT UQ_cash_movements_idempotency UNIQUE,
        reversal_of_movement_id bigint NULL,
        user_id int NOT NULL,
        description nvarchar(500) NULL,
        CONSTRAINT FK_cash_movements_accounts FOREIGN KEY (cash_account_id) REFERENCES dbo.cash_accounts(cash_account_id),
        CONSTRAINT FK_cash_movements_reversal FOREIGN KEY (reversal_of_movement_id) REFERENCES dbo.cash_movements(cash_movement_id),
        CONSTRAINT FK_cash_movements_users FOREIGN KEY (user_id) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_cash_movements_direction CHECK (direction IN ('I', 'O')),
        CONSTRAINT CK_cash_movements_amount CHECK (amount > 0),
        CONSTRAINT CK_cash_movements_channel CHECK (payment_channel IN ('cash', 'credit_card', 'debit_card', 'bank_transfer'))
    );
END;

IF OBJECT_ID(N'dbo.financial_obligations', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.financial_obligations (
        financial_obligation_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_financial_obligations PRIMARY KEY,
        balance_type varchar(12) NOT NULL,
        counterparty_type varchar(10) NOT NULL,
        counterparty_id bigint NOT NULL,
        source_type varchar(24) NOT NULL,
        source_id bigint NOT NULL,
        document_date date NOT NULL,
        period_date date NOT NULL,
        due_date date NULL,
        original_amount decimal(19,4) NOT NULL,
        status varchar(12) NOT NULL CONSTRAINT DF_financial_obligations_status DEFAULT ('open'),
        created_at datetime2(0) NOT NULL CONSTRAINT DF_financial_obligations_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT UQ_financial_obligations_source UNIQUE (balance_type, source_type, source_id),
        CONSTRAINT CK_financial_obligations_type CHECK (balance_type IN ('receivable', 'payable')),
        CONSTRAINT CK_financial_obligations_counterparty CHECK (counterparty_type IN ('customer', 'supplier')),
        CONSTRAINT CK_financial_obligations_source CHECK (source_type IN ('sale', 'supplier_invoice', 'expense', 'income', 'supplier_return')),
        CONSTRAINT CK_financial_obligations_amount CHECK (original_amount > 0),
        CONSTRAINT CK_financial_obligations_status CHECK (status IN ('open', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.financial_settlements', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.financial_settlements (
        financial_settlement_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_financial_settlements PRIMARY KEY,
        cash_movement_id bigint NOT NULL CONSTRAINT UQ_financial_settlements_movement UNIQUE,
        settlement_date datetime2(0) NOT NULL,
        idempotency_key uniqueidentifier NOT NULL CONSTRAINT UQ_financial_settlements_idempotency UNIQUE,
        created_by int NOT NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_financial_settlements_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_financial_settlements_movement FOREIGN KEY (cash_movement_id) REFERENCES dbo.cash_movements(cash_movement_id),
        CONSTRAINT FK_financial_settlements_user FOREIGN KEY (created_by) REFERENCES dbo.users(user_id)
    );
END;

IF OBJECT_ID(N'dbo.financial_settlement_allocations', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.financial_settlement_allocations (
        financial_settlement_id bigint NOT NULL,
        financial_obligation_id bigint NOT NULL,
        amount decimal(19,4) NOT NULL,
        CONSTRAINT PK_financial_settlement_allocations PRIMARY KEY (financial_settlement_id, financial_obligation_id),
        CONSTRAINT FK_financial_settlement_allocations_settlement FOREIGN KEY (financial_settlement_id) REFERENCES dbo.financial_settlements(financial_settlement_id),
        CONSTRAINT FK_financial_settlement_allocations_obligation FOREIGN KEY (financial_obligation_id) REFERENCES dbo.financial_obligations(financial_obligation_id),
        CONSTRAINT CK_financial_settlement_allocations_amount CHECK (amount > 0)
    );
END;

IF OBJECT_ID(N'dbo.account_transfers', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.account_transfers (
        account_transfer_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_account_transfers PRIMARY KEY,
        from_cash_account_id int NOT NULL,
        to_cash_account_id int NOT NULL,
        amount decimal(19,4) NOT NULL,
        transferred_at datetime2(0) NOT NULL,
        outgoing_movement_id bigint NOT NULL,
        incoming_movement_id bigint NOT NULL,
        idempotency_key uniqueidentifier NOT NULL CONSTRAINT UQ_account_transfers_idempotency UNIQUE,
        created_by int NOT NULL,
        CONSTRAINT FK_account_transfers_from_account FOREIGN KEY (from_cash_account_id) REFERENCES dbo.cash_accounts(cash_account_id),
        CONSTRAINT FK_account_transfers_to_account FOREIGN KEY (to_cash_account_id) REFERENCES dbo.cash_accounts(cash_account_id),
        CONSTRAINT FK_account_transfers_outgoing FOREIGN KEY (outgoing_movement_id) REFERENCES dbo.cash_movements(cash_movement_id),
        CONSTRAINT FK_account_transfers_incoming FOREIGN KEY (incoming_movement_id) REFERENCES dbo.cash_movements(cash_movement_id),
        CONSTRAINT FK_account_transfers_user FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_account_transfers_amount CHECK (amount > 0),
        CONSTRAINT CK_account_transfers_accounts CHECK (from_cash_account_id <> to_cash_account_id),
        CONSTRAINT CK_account_transfers_movements CHECK (outgoing_movement_id <> incoming_movement_id)
    );
END;

IF OBJECT_ID(N'dbo.sale_payments', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.sale_payments (
        sale_payment_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_sale_payments PRIMARY KEY,
        sale_id bigint NOT NULL,
        cash_account_id int NULL,
        amount decimal(19,4) NOT NULL,
        due_date date NULL,
        payment_type varchar(15) NOT NULL,
        payment_channel varchar(20) NULL,
        cash_movement_id bigint NULL,
        CONSTRAINT FK_sale_payments_sales FOREIGN KEY (sale_id) REFERENCES dbo.sales(sale_id),
        CONSTRAINT FK_sale_payments_accounts FOREIGN KEY (cash_account_id) REFERENCES dbo.cash_accounts(cash_account_id),
        CONSTRAINT FK_sale_payments_cash_movement FOREIGN KEY (cash_movement_id) REFERENCES dbo.cash_movements(cash_movement_id),
        CONSTRAINT CK_sale_payments_amount CHECK (amount > 0),
        CONSTRAINT CK_sale_payments_type CHECK (payment_type IN ('payment', 'receivable')),
        CONSTRAINT CK_sale_payments_channel CHECK (payment_channel IS NULL OR payment_channel IN ('cash', 'credit_card', 'debit_card', 'bank_transfer')),
        CONSTRAINT CK_sale_payments_receivable CHECK (
            (payment_type = 'receivable' AND cash_account_id IS NULL AND payment_channel IS NULL AND cash_movement_id IS NULL AND due_date IS NOT NULL)
            OR (payment_type = 'payment' AND cash_account_id IS NOT NULL AND payment_channel IS NOT NULL AND due_date IS NULL)
        )
    );
END;

IF OBJECT_ID(N'dbo.sale_returns', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.sale_returns (
        sale_return_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_sale_returns PRIMARY KEY,
        return_number nvarchar(60) NOT NULL CONSTRAINT UQ_sale_returns_number UNIQUE,
        sale_id bigint NOT NULL,
        returned_at datetime2(0) NOT NULL,
        reason nvarchar(300) NOT NULL,
        created_by int NOT NULL,
        idempotency_key uniqueidentifier NOT NULL CONSTRAINT UQ_sale_returns_idempotency UNIQUE,
        exchange_id uniqueidentifier NULL,
        CONSTRAINT FK_sale_returns_sales FOREIGN KEY (sale_id) REFERENCES dbo.sales(sale_id),
        CONSTRAINT FK_sale_returns_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id)
    );
END;

IF OBJECT_ID(N'dbo.sale_return_lines', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.sale_return_lines (
        sale_return_line_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_sale_return_lines PRIMARY KEY,
        sale_return_id bigint NOT NULL,
        sale_line_id bigint NOT NULL,
        quantity decimal(19,4) NOT NULL,
        refund_amount decimal(19,4) NOT NULL,
        condition varchar(20) NOT NULL,
        destination_location_id int NOT NULL,
        CONSTRAINT FK_sale_return_lines_returns FOREIGN KEY (sale_return_id) REFERENCES dbo.sale_returns(sale_return_id),
        CONSTRAINT FK_sale_return_lines_sale_lines FOREIGN KEY (sale_line_id) REFERENCES dbo.sale_lines(sale_line_id),
        CONSTRAINT FK_sale_return_lines_locations FOREIGN KEY (destination_location_id) REFERENCES dbo.stock_locations(location_id),
        CONSTRAINT CK_sale_return_lines_quantity CHECK (quantity > 0),
        CONSTRAINT CK_sale_return_lines_amount CHECK (refund_amount >= 0),
        CONSTRAINT CK_sale_return_lines_condition CHECK (condition IN ('good', 'damaged', 'inspection'))
    );
END;

IF OBJECT_ID(N'dbo.sale_return_payments', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.sale_return_payments (
        sale_return_payment_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_sale_return_payments PRIMARY KEY,
        sale_return_id bigint NOT NULL,
        original_sale_payment_id bigint NULL,
        cash_account_id int NOT NULL,
        amount decimal(19,4) NOT NULL,
        payment_channel varchar(20) NOT NULL,
        status varchar(12) NOT NULL CONSTRAINT DF_sale_return_payments_status DEFAULT ('pending'),
        cash_movement_id bigint NULL,
        external_reference nvarchar(120) NULL,
        idempotency_key uniqueidentifier NOT NULL CONSTRAINT UQ_sale_return_payments_idempotency UNIQUE,
        created_by int NOT NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_sale_return_payments_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_sale_return_payments_returns FOREIGN KEY (sale_return_id) REFERENCES dbo.sale_returns(sale_return_id),
        CONSTRAINT FK_sale_return_payments_original_payment FOREIGN KEY (original_sale_payment_id) REFERENCES dbo.sale_payments(sale_payment_id),
        CONSTRAINT FK_sale_return_payments_account FOREIGN KEY (cash_account_id) REFERENCES dbo.cash_accounts(cash_account_id),
        CONSTRAINT FK_sale_return_payments_movement FOREIGN KEY (cash_movement_id) REFERENCES dbo.cash_movements(cash_movement_id),
        CONSTRAINT FK_sale_return_payments_user FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_sale_return_payments_amount CHECK (amount > 0),
        CONSTRAINT CK_sale_return_payments_channel CHECK (payment_channel IN ('cash', 'credit_card', 'debit_card', 'bank_transfer')),
        CONSTRAINT CK_sale_return_payments_status CHECK (status IN ('pending', 'completed', 'reversed')),
        CONSTRAINT CK_sale_return_payments_completion CHECK (
            (status = 'completed' AND cash_movement_id IS NOT NULL)
            OR (status IN ('pending', 'reversed'))
        )
    );
END;

IF OBJECT_ID(N'dbo.expense_categories', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.expense_categories (
        expense_category_id int IDENTITY(1,1) NOT NULL CONSTRAINT PK_expense_categories PRIMARY KEY,
        name nvarchar(100) NOT NULL CONSTRAINT UQ_expense_categories_name UNIQUE,
        is_active bit NOT NULL CONSTRAINT DF_expense_categories_is_active DEFAULT (1)
    );
END;

IF OBJECT_ID(N'dbo.expenses', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.expenses (
        expense_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_expenses PRIMARY KEY,
        expense_category_id int NOT NULL,
        description nvarchar(300) NOT NULL,
        document_number nvarchar(80) NULL,
        document_date date NOT NULL,
        expense_period date NOT NULL,
        amount decimal(19,4) NOT NULL,
        due_date date NULL,
        supplier_id bigint NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_expenses_status DEFAULT ('posted'),
        created_by int NOT NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_expenses_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_expenses_categories FOREIGN KEY (expense_category_id) REFERENCES dbo.expense_categories(expense_category_id),
        CONSTRAINT FK_expenses_suppliers FOREIGN KEY (supplier_id) REFERENCES dbo.suppliers(supplier_id),
        CONSTRAINT FK_expenses_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_expenses_amount CHECK (amount >= 0),
        CONSTRAINT CK_expenses_status CHECK (status IN ('posted', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.incomes', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.incomes (
        income_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_incomes PRIMARY KEY,
        description nvarchar(300) NOT NULL,
        document_number nvarchar(80) NULL,
        document_date date NOT NULL,
        income_period date NOT NULL,
        amount decimal(19,4) NOT NULL,
        due_date date NULL,
        customer_id bigint NULL,
        income_type varchar(20) NOT NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_incomes_status DEFAULT ('posted'),
        created_by int NOT NULL,
        CONSTRAINT FK_incomes_customers FOREIGN KEY (customer_id) REFERENCES dbo.customers(customer_id),
        CONSTRAINT FK_incomes_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_incomes_amount CHECK (amount >= 0),
        CONSTRAINT CK_incomes_type CHECK (income_type IN ('other', 'wholesale', 'external')),
        CONSTRAINT CK_incomes_status CHECK (status IN ('posted', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.planned_cashflows', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.planned_cashflows (
        planned_cashflow_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_planned_cashflows PRIMARY KEY,
        flow_type varchar(12) NOT NULL,
        description nvarchar(300) NOT NULL,
        amount decimal(19,4) NULL,
        due_date date NOT NULL,
        customer_id bigint NULL,
        supplier_id bigint NULL,
        source_type varchar(30) NULL,
        source_id bigint NULL,
        recurrence_key nvarchar(120) NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_planned_cashflows_status DEFAULT ('waiting'),
        assigned_to int NULL,
        created_by int NOT NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_planned_cashflows_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_planned_cashflows_customers FOREIGN KEY (customer_id) REFERENCES dbo.customers(customer_id),
        CONSTRAINT FK_planned_cashflows_suppliers FOREIGN KEY (supplier_id) REFERENCES dbo.suppliers(supplier_id),
        CONSTRAINT FK_planned_cashflows_assignee FOREIGN KEY (assigned_to) REFERENCES dbo.users(user_id),
        CONSTRAINT FK_planned_cashflows_creator FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_planned_cashflows_type CHECK (flow_type IN ('payment', 'collection', 'task')),
        CONSTRAINT CK_planned_cashflows_amount CHECK (amount IS NULL OR amount >= 0),
        CONSTRAINT CK_planned_cashflows_status CHECK (status IN ('waiting', 'partial', 'paid', 'collected', 'completed', 'cancelled'))
    );
END;

IF OBJECT_ID(N'dbo.cashflow_settlements', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.cashflow_settlements (
        cashflow_settlement_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_cashflow_settlements PRIMARY KEY,
        planned_cashflow_id bigint NOT NULL,
        amount decimal(19,4) NOT NULL,
        settled_at datetime2(0) NOT NULL,
        cash_movement_id bigint NOT NULL,
        idempotency_key uniqueidentifier NOT NULL CONSTRAINT UQ_cashflow_settlements_idempotency UNIQUE,
        created_by int NOT NULL,
        CONSTRAINT FK_cashflow_settlements_plans FOREIGN KEY (planned_cashflow_id) REFERENCES dbo.planned_cashflows(planned_cashflow_id),
        CONSTRAINT FK_cashflow_settlements_movements FOREIGN KEY (cash_movement_id) REFERENCES dbo.cash_movements(cash_movement_id),
        CONSTRAINT FK_cashflow_settlements_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_cashflow_settlements_amount CHECK (amount > 0)
    );
END;

IF OBJECT_ID(N'dbo.stock_counts', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.stock_counts (
        stock_count_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_stock_counts PRIMARY KEY,
        count_number nvarchar(60) NOT NULL CONSTRAINT UQ_stock_counts_number UNIQUE,
        location_id int NOT NULL,
        counted_at datetime2(0) NOT NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_stock_counts_status DEFAULT ('draft'),
        approved_by int NULL,
        approved_at datetime2(0) NULL,
        created_by int NOT NULL,
        CONSTRAINT FK_stock_counts_locations FOREIGN KEY (location_id) REFERENCES dbo.stock_locations(location_id),
        CONSTRAINT FK_stock_counts_approver FOREIGN KEY (approved_by) REFERENCES dbo.users(user_id),
        CONSTRAINT FK_stock_counts_creator FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_stock_counts_status CHECK (status IN ('draft', 'approved', 'reversed'))
    );
END;

IF OBJECT_ID(N'dbo.stock_count_lines', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.stock_count_lines (
        stock_count_line_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_stock_count_lines PRIMARY KEY,
        stock_count_id bigint NOT NULL,
        product_id bigint NOT NULL,
        system_quantity decimal(19,4) NOT NULL,
        counted_quantity decimal(19,4) NOT NULL,
        reason nvarchar(300) NULL,
        CONSTRAINT FK_stock_count_lines_counts FOREIGN KEY (stock_count_id) REFERENCES dbo.stock_counts(stock_count_id),
        CONSTRAINT FK_stock_count_lines_products FOREIGN KEY (product_id) REFERENCES dbo.products(product_id),
        CONSTRAINT UQ_stock_count_lines_count_product UNIQUE (stock_count_id, product_id),
        CONSTRAINT CK_stock_count_lines_quantities CHECK (system_quantity >= 0 AND counted_quantity >= 0)
    );
END;

IF OBJECT_ID(N'dbo.shipments', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.shipments (
        shipment_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_shipments PRIMARY KEY,
        direction varchar(10) NOT NULL,
        carrier nvarchar(120) NULL,
        tracking_number nvarchar(100) NULL,
        expected_at datetime2(0) NULL,
        delivered_at datetime2(0) NULL,
        responsible_user_id int NULL,
        source_type varchar(30) NULL,
        source_id bigint NULL,
        freight_cost decimal(19,4) NULL,
        status varchar(20) NOT NULL CONSTRAINT DF_shipments_status DEFAULT ('planned'),
        created_by int NOT NULL,
        CONSTRAINT FK_shipments_responsible FOREIGN KEY (responsible_user_id) REFERENCES dbo.users(user_id),
        CONSTRAINT FK_shipments_creator FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_shipments_direction CHECK (direction IN ('incoming', 'outgoing')),
        CONSTRAINT CK_shipments_freight CHECK (freight_cost IS NULL OR freight_cost >= 0),
        CONSTRAINT CK_shipments_status CHECK (status IN ('planned', 'in_transit', 'delivered', 'cancelled'))
    );
END;

IF OBJECT_ID(N'dbo.documents', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.documents (
        document_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_documents PRIMARY KEY,
        document_type varchar(20) NOT NULL,
        document_number nvarchar(100) NULL,
        document_date date NULL,
        period_date date NULL,
        counterparty_type varchar(15) NULL,
        counterparty_id bigint NULL,
        reference_type varchar(30) NULL,
        reference_id bigint NULL,
        delivery_status varchar(20) NOT NULL CONSTRAINT DF_documents_delivery_status DEFAULT ('missing'),
        delivered_at datetime2(0) NULL,
        received_by nvarchar(160) NULL,
        file_name nvarchar(255) NULL,
        file_content_type varchar(100) NULL,
        file_size_bytes bigint NULL,
        created_by int NOT NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_documents_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_documents_users FOREIGN KEY (created_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_documents_type CHECK (document_type IN ('invoice', 'delivery_note', 'receipt', 'payment_proof', 'other')),
        CONSTRAINT CK_documents_delivery_status CHECK (delivery_status IN ('missing', 'ready', 'delivered')),
        CONSTRAINT CK_documents_file_size CHECK (file_size_bytes IS NULL OR file_size_bytes >= 0)
    );
END;

IF OBJECT_ID(N'dbo.register_sessions', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.register_sessions (
        register_session_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_register_sessions PRIMARY KEY,
        opened_at datetime2(0) NOT NULL,
        opening_cash decimal(19,4) NOT NULL,
        closed_at datetime2(0) NULL,
        expected_cash decimal(19,4) NULL,
        counted_cash decimal(19,4) NULL,
        difference decimal(19,4) NULL,
        closing_note nvarchar(500) NULL,
        opened_by int NOT NULL,
        closed_by int NULL,
        CONSTRAINT FK_register_sessions_opened_by FOREIGN KEY (opened_by) REFERENCES dbo.users(user_id),
        CONSTRAINT FK_register_sessions_closed_by FOREIGN KEY (closed_by) REFERENCES dbo.users(user_id),
        CONSTRAINT CK_register_sessions_opening_cash CHECK (opening_cash >= 0),
        CONSTRAINT CK_register_sessions_counted_cash CHECK (counted_cash IS NULL OR counted_cash >= 0)
    );
END;

IF OBJECT_ID(N'dbo.audit_log', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.audit_log (
        audit_log_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_audit_log PRIMARY KEY,
        user_id int NULL,
        action varchar(60) NOT NULL,
        entity_type varchar(40) NOT NULL,
        entity_id bigint NULL,
        reason nvarchar(500) NULL,
        created_at datetime2(0) NOT NULL CONSTRAINT DF_audit_log_created_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT FK_audit_log_users FOREIGN KEY (user_id) REFERENCES dbo.users(user_id)
    );
END;

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.stock_movements') AND name = N'IX_stock_movements_product_date')
    CREATE INDEX IX_stock_movements_product_date ON dbo.stock_movements(product_id, moved_at DESC);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.sales') AND name = N'IX_sales_sold_at')
    CREATE INDEX IX_sales_sold_at ON dbo.sales(sold_at DESC) INCLUDE (total_amount, status);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.cash_movements') AND name = N'IX_cash_movements_account_date')
    CREATE INDEX IX_cash_movements_account_date ON dbo.cash_movements(cash_account_id, movement_at DESC) INCLUDE (direction, amount, payment_channel);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.planned_cashflows') AND name = N'IX_planned_cashflows_due_status')
    CREATE INDEX IX_planned_cashflows_due_status ON dbo.planned_cashflows(due_date, status) INCLUDE (flow_type, amount);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.purchase_orders') AND name = N'IX_purchase_orders_expected_status')
    CREATE INDEX IX_purchase_orders_expected_status ON dbo.purchase_orders(expected_at, status);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.financial_obligations') AND name = N'IX_financial_obligations_due_status')
    CREATE INDEX IX_financial_obligations_due_status ON dbo.financial_obligations(due_date, status) INCLUDE (balance_type, counterparty_type, counterparty_id, original_amount);
GO

IF OBJECT_ID(N'dbo.v_product_stock', N'V') IS NOT NULL
    DROP VIEW dbo.v_product_stock;
GO
CREATE VIEW dbo.v_product_stock
AS
SELECT
    p.product_id,
    p.stock_code,
    p.barcode,
    p.name,
    p.category_id,
    p.purchase_cost,
    p.sale_price,
    p.display_target,
    p.critical_stock,
    p.is_active,
    COALESCE(SUM(CASE WHEN l.location_type = 'warehouse' THEN b.quantity ELSE 0 END), 0) AS warehouse_quantity,
    COALESCE(SUM(CASE WHEN l.location_type = 'display' THEN b.quantity ELSE 0 END), 0) AS display_quantity,
    COALESCE(SUM(CASE WHEN l.location_type = 'defective' THEN b.quantity ELSE 0 END), 0) AS defective_quantity,
    COALESCE(SUM(CASE WHEN l.is_sellable = 1 THEN b.quantity ELSE 0 END), 0) AS sellable_quantity
FROM dbo.products AS p
LEFT JOIN dbo.inventory_balances AS b ON b.product_id = p.product_id
LEFT JOIN dbo.stock_locations AS l ON l.location_id = b.location_id
GROUP BY
    p.product_id, p.stock_code, p.barcode, p.name, p.category_id,
    p.purchase_cost, p.sale_price, p.display_target, p.critical_stock, p.is_active;
GO
