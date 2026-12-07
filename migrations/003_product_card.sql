SET XACT_ABORT ON;
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @lock_result int;
    EXEC @lock_result = sys.sp_getapplock
        @Resource = N'xSYSTEMx.schema', @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = 15000;
    IF @lock_result < 0
        THROW 51001, N'Şema güncelleme kilidi alınamadı.', 1;

    IF COL_LENGTH(N'dbo.products', N'notes') IS NULL
        ALTER TABLE dbo.products ADD notes nvarchar(1000) NULL;

    IF COL_LENGTH(N'dbo.products', N'image_name') IS NULL
        ALTER TABLE dbo.products ADD image_name nvarchar(80) NULL;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH
GO
