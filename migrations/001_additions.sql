SET XACT_ABORT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

BEGIN TRY
    BEGIN TRANSACTION;

    IF OBJECT_ID(N'dbo.audit_log', N'U') IS NULL
        THROW 51000, N'Önce temel ERP şemasını bu veritabanına kurun.', 1;

    DECLARE @lock_result int;
    EXEC @lock_result = sys.sp_getapplock
        @Resource = N'xSYSTEMx.schema', @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = 15000;
    IF @lock_result < 0
        THROW 51001, N'Şema güncelleme kilidi alınamadı.', 1;

    IF OBJECT_ID(N'dbo.operation_requests', N'U') IS NULL
        CREATE TABLE dbo.operation_requests (
            operation_key uniqueidentifier NOT NULL CONSTRAINT PK_operation_requests PRIMARY KEY,
            operation_type varchar(60) NOT NULL,
            user_id int NOT NULL CONSTRAINT FK_operation_requests_user REFERENCES dbo.users(user_id),
            request_hash char(64) NOT NULL,
            response_json nvarchar(max) NOT NULL,
            created_at datetime2(0) NOT NULL CONSTRAINT DF_operation_requests_created_at DEFAULT (SYSUTCDATETIME()),
            CONSTRAINT CK_operation_requests_response CHECK (ISJSON(response_json) = 1)
        );

    IF COL_LENGTH(N'dbo.products', N'last_purchase_cost') IS NULL
        ALTER TABLE dbo.products ADD last_purchase_cost decimal(19,4) NULL;

    IF COL_LENGTH(N'dbo.sale_return_lines', N'refund_tax_amount') IS NULL
        ALTER TABLE dbo.sale_return_lines ADD refund_tax_amount decimal(19,4) NULL;

    IF COL_LENGTH(N'dbo.sale_returns', N'description') IS NULL
        ALTER TABLE dbo.sale_returns ADD description nvarchar(500) NULL;

    IF COL_LENGTH(N'dbo.sale_returns', N'is_cancellation') IS NULL
        ALTER TABLE dbo.sale_returns ADD is_cancellation bit NOT NULL CONSTRAINT DF_sale_returns_is_cancellation DEFAULT (0);

    IF COL_LENGTH(N'dbo.sale_return_payments', N'original_financial_settlement_id') IS NULL
        ALTER TABLE dbo.sale_return_payments ADD original_financial_settlement_id bigint NULL
            CONSTRAINT FK_sale_return_payments_financial_settlement REFERENCES dbo.financial_settlements(financial_settlement_id);

    IF COL_LENGTH(N'dbo.sale_return_payments', N'original_exchange_payment_id') IS NULL
        ALTER TABLE dbo.sale_return_payments ADD original_exchange_payment_id bigint NULL
            CONSTRAINT FK_sale_return_payments_exchange_credit REFERENCES dbo.sale_return_payments(sale_return_payment_id);

    IF COL_LENGTH(N'dbo.sale_return_payments', N'channel_override_reason') IS NULL
        ALTER TABLE dbo.sale_return_payments ADD channel_override_reason nvarchar(500) NULL;

    IF OBJECT_ID(N'dbo.sale_inspections', N'U') IS NULL
        CREATE TABLE dbo.sale_inspections (
            inspection_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_sale_inspections PRIMARY KEY,
            sale_line_id bigint NOT NULL CONSTRAINT FK_sale_inspections_sale_line REFERENCES dbo.sale_lines(sale_line_id),
            quantity decimal(19,4) NOT NULL CONSTRAINT CK_sale_inspections_quantity CHECK (quantity > 0),
            reason nvarchar(300) NOT NULL,
            description nvarchar(500) NULL,
            responsible_user_id int NOT NULL CONSTRAINT FK_sale_inspections_responsible REFERENCES dbo.users(user_id),
            due_date date NOT NULL,
            created_at datetime2(0) NOT NULL CONSTRAINT DF_sale_inspections_created_at DEFAULT (SYSUTCDATETIME()),
            created_by int NOT NULL CONSTRAINT FK_sale_inspections_creator REFERENCES dbo.users(user_id),
            status varchar(12) NOT NULL CONSTRAINT DF_sale_inspections_status DEFAULT ('pending'),
            resolved_at datetime2(0) NULL,
            resolved_by int NULL CONSTRAINT FK_sale_inspections_resolver REFERENCES dbo.users(user_id),
            sale_return_id bigint NULL CONSTRAINT FK_sale_inspections_return REFERENCES dbo.sale_returns(sale_return_id),
            CONSTRAINT CK_sale_inspections_resolution CHECK (
                (status = 'pending' AND resolved_at IS NULL AND resolved_by IS NULL AND sale_return_id IS NULL)
                OR (status = 'accepted' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL AND sale_return_id IS NOT NULL)
                OR (status = 'rejected' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL AND sale_return_id IS NULL)
            )
        );

    IF COL_LENGTH(N'dbo.supplier_returns', N'source_goods_receipt_id') IS NULL
        ALTER TABLE dbo.supplier_returns ADD source_goods_receipt_id bigint NULL
            CONSTRAINT FK_supplier_returns_goods_receipt REFERENCES dbo.goods_receipts(goods_receipt_id);

    IF COL_LENGTH(N'dbo.supplier_return_lines', N'goods_receipt_line_id') IS NULL
        ALTER TABLE dbo.supplier_return_lines ADD goods_receipt_line_id bigint NULL
            CONSTRAINT FK_supplier_return_lines_goods_receipt_line REFERENCES dbo.goods_receipt_lines(goods_receipt_line_id);

    IF COL_LENGTH(N'dbo.supplier_return_lines', N'source_location_id') IS NULL
        ALTER TABLE dbo.supplier_return_lines ADD source_location_id int NULL
            CONSTRAINT FK_supplier_return_lines_source_location REFERENCES dbo.stock_locations(location_id);

    IF COL_LENGTH(N'dbo.planned_cashflows', N'financial_obligation_id') IS NULL
        ALTER TABLE dbo.planned_cashflows ADD financial_obligation_id bigint NULL
            CONSTRAINT FK_planned_cashflows_financial_obligation REFERENCES dbo.financial_obligations(financial_obligation_id);

    IF COL_LENGTH(N'dbo.planned_cashflows', N'task_type') IS NULL
        ALTER TABLE dbo.planned_cashflows ADD task_type varchar(30) NULL;

    IF COL_LENGTH(N'dbo.planned_cashflows', N'completed_at') IS NULL
        ALTER TABLE dbo.planned_cashflows ADD completed_at datetime2(0) NULL;

    IF COL_LENGTH(N'dbo.planned_cashflows', N'completed_by') IS NULL
        ALTER TABLE dbo.planned_cashflows ADD completed_by int NULL
            CONSTRAINT FK_planned_cashflows_completer REFERENCES dbo.users(user_id);

    IF OBJECT_ID(N'dbo.recurrence_rules', N'U') IS NULL
        CREATE TABLE dbo.recurrence_rules (
            recurrence_rule_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_recurrence_rules PRIMARY KEY,
            flow_type varchar(12) NOT NULL CONSTRAINT CK_recurrence_rules_flow_type CHECK (flow_type IN ('payment', 'collection', 'task')),
            description nvarchar(300) NOT NULL,
            amount decimal(19,4) NULL CONSTRAINT CK_recurrence_rules_amount CHECK (amount >= 0),
            due_day tinyint NOT NULL CONSTRAINT CK_recurrence_rules_due_day CHECK (due_day BETWEEN 1 AND 31),
            start_date date NOT NULL,
            end_date date NULL,
            customer_id bigint NULL CONSTRAINT FK_recurrence_rules_customer REFERENCES dbo.customers(customer_id),
            supplier_id bigint NULL CONSTRAINT FK_recurrence_rules_supplier REFERENCES dbo.suppliers(supplier_id),
            assigned_to int NULL CONSTRAINT FK_recurrence_rules_assignee REFERENCES dbo.users(user_id),
            created_by int NOT NULL CONSTRAINT FK_recurrence_rules_creator REFERENCES dbo.users(user_id),
            CONSTRAINT CK_recurrence_rules_date_range CHECK (end_date IS NULL OR start_date <= end_date),
            CONSTRAINT CK_recurrence_rules_one_counterparty CHECK (customer_id IS NULL OR supplier_id IS NULL)
        );

    IF OBJECT_ID(N'dbo.financial_adjustments', N'U') IS NULL
        CREATE TABLE dbo.financial_adjustments (
            financial_adjustment_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_financial_adjustments PRIMARY KEY,
            financial_obligation_id bigint NOT NULL CONSTRAINT FK_financial_adjustments_obligation REFERENCES dbo.financial_obligations(financial_obligation_id),
            amount decimal(19,4) NOT NULL CONSTRAINT CK_financial_adjustments_amount CHECK (amount > 0),
            source_type varchar(30) NOT NULL,
            source_id bigint NOT NULL,
            adjusted_at datetime2(0) NOT NULL CONSTRAINT DF_financial_adjustments_adjusted_at DEFAULT (SYSUTCDATETIME()),
            created_by int NOT NULL CONSTRAINT FK_financial_adjustments_creator REFERENCES dbo.users(user_id),
            reason nvarchar(500) NULL,
            CONSTRAINT UQ_financial_adjustments_source UNIQUE (financial_obligation_id, source_type, source_id)
        );

    IF OBJECT_ID(N'dbo.financial_document_reversals', N'U') IS NULL
        CREATE TABLE dbo.financial_document_reversals (
            financial_document_reversal_id bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_financial_document_reversals PRIMARY KEY,
            source_type varchar(30) NOT NULL,
            source_id bigint NOT NULL,
            reversed_at datetime2(0) NOT NULL CONSTRAINT DF_financial_document_reversals_at DEFAULT (SYSUTCDATETIME()),
            reason nvarchar(500) NOT NULL CONSTRAINT CK_financial_document_reversals_reason CHECK (LEN(LTRIM(RTRIM(reason))) > 0),
            created_by int NOT NULL CONSTRAINT FK_financial_document_reversals_creator REFERENCES dbo.users(user_id),
            CONSTRAINT UQ_financial_document_reversals_source UNIQUE (source_type, source_id)
        );

    IF COL_LENGTH(N'dbo.cash_movements', N'register_session_id') IS NULL
        ALTER TABLE dbo.cash_movements ADD register_session_id bigint NULL
            CONSTRAINT FK_cash_movements_register_session REFERENCES dbo.register_sessions(register_session_id);

    IF COL_LENGTH(N'dbo.expenses', N'is_operating') IS NULL
        ALTER TABLE dbo.expenses ADD is_operating bit NOT NULL CONSTRAINT DF_expenses_is_operating DEFAULT (1);

    IF OBJECT_ID(N'dbo.income_categories', N'U') IS NULL
        CREATE TABLE dbo.income_categories (
            income_category_id int IDENTITY(1,1) NOT NULL CONSTRAINT PK_income_categories PRIMARY KEY,
            name nvarchar(100) NOT NULL CONSTRAINT UQ_income_categories_name UNIQUE,
            is_active bit NOT NULL CONSTRAINT DF_income_categories_is_active DEFAULT (1)
        );

    IF COL_LENGTH(N'dbo.incomes', N'income_category_id') IS NULL
        ALTER TABLE dbo.incomes ADD income_category_id int NULL
            CONSTRAINT FK_incomes_category REFERENCES dbo.income_categories(income_category_id);

    IF COL_LENGTH(N'dbo.shipments', N'freight_expense_id') IS NULL
        ALTER TABLE dbo.shipments ADD freight_expense_id bigint NULL
            CONSTRAINT FK_shipments_freight_expense REFERENCES dbo.expenses(expense_id);

    IF COL_LENGTH(N'dbo.documents', N'delivery_due_date') IS NULL
        ALTER TABLE dbo.documents ADD delivery_due_date date NULL;

    IF OBJECT_ID(N'dbo.demo_seed_runs', N'U') IS NULL
        CREATE TABLE dbo.demo_seed_runs (
            seed_name varchar(60) NOT NULL CONSTRAINT PK_demo_seed_runs PRIMARY KEY,
            applied_at datetime2(0) NOT NULL CONSTRAINT DF_demo_seed_runs_at DEFAULT (SYSUTCDATETIME())
        );

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
