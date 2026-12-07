import argparse
import os
import re
import sys
from contextlib import closing
from getpass import getpass
from pathlib import Path

import pyodbc
from dotenv import load_dotenv

from erp.auth import password_hash, set_roles, user_fields
from erp.common import DomainError
from erp.db import connect, transaction


ROOT = Path(__file__).resolve().parent
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,119}')
GO = re.compile(r'^[ \t]*GO[ \t]*(?:--[^\n]*)?$', re.MULTILINE | re.IGNORECASE)


def execute_script(connection, script):
    with closing(connection.cursor()) as cursor:
        for batch in GO.split(script):
            if not batch.strip():
                continue
            cursor.execute(batch)
            while cursor.nextset():
                pass


def install(database):
    if database.lower() in {'master', 'model', 'msdb', 'tempdb'} or not IDENTIFIER.fullmatch(database):
        raise DomainError('Geçerli bir ERP veritabanı adı girin.')
    with closing(connect('master', autocommit=True)) as connection, closing(connection.cursor()) as cursor:
        if cursor.execute('SELECT DB_ID(?)', database).fetchone()[0] is None:
            try:
                cursor.execute(f'CREATE DATABASE [{database}]')
            except pyodbc.Error as error:
                if '(1801)' not in str(error):
                    raise

    original = (ROOT / 'schema.sql').read_text(encoding='utf-8-sig')
    original = 'GO'.join(GO.split(original)[2:])
    old_view_ddl = "IF OBJECT_ID(N'dbo.v_product_stock', N'V') IS NOT NULL\n    DROP VIEW dbo.v_product_stock;\nGO\nCREATE VIEW dbo.v_product_stock"
    if old_view_ddl not in original:
        raise DomainError('Özgün şema biçimi değişti. Kurulum kapsayıcısını gözden geçirin.')
    baseline = original.replace(old_view_ddl, 'CREATE OR ALTER VIEW dbo.v_product_stock', 1)
    with transaction(database) as db:
        lock = db.scalar('''DECLARE @result int;
            EXEC @result = sys.sp_getapplock @Resource = 'erp.schema.baseline', @LockMode = 'Exclusive',
                @LockOwner = 'Transaction', @LockTimeout = 10000;
            SELECT @result;''')
        if lock is None or lock < 0:
            raise DomainError('Şema kurulumu sürüyor. Yeniden deneyin.')
        execute_script(db.connection, baseline)
    with closing(connect(database, autocommit=True)) as connection:
        for migration in sorted((ROOT / 'migrations').glob('*.sql')):
            execute_script(connection, migration.read_text(encoding='utf-8-sig'))


def seed(database):
    with closing(connect(database, autocommit=True)) as connection:
        execute_script(connection, (ROOT / 'seed_demo.sql').read_text(encoding='utf-8-sig'))


def create_admin(database, username, display_name, password, minimum=12):
    username, display_name = user_fields({'username': username, 'display_name': display_name})
    encoded = password_hash(password, minimum)
    with transaction(database) as db:
        db.scalar('SELECT COUNT(*) FROM dbo.users WITH (TABLOCKX, HOLDLOCK)')
        if db.scalar('''SELECT COUNT(*) FROM dbo.users u JOIN dbo.user_roles ur ON ur.user_id = u.user_id
                         JOIN dbo.roles r ON r.role_id = ur.role_id WHERE u.is_active = 1 AND r.role_code = 'admin' '''):
            raise DomainError('Etkin bir yönetici zaten var. Kullanıcıları uygulamadan yönetebilirsiniz.')
        user_id = db.scalar('''INSERT dbo.users(username, display_name, password_hash)
                                OUTPUT inserted.user_id VALUES (?, ?, ?)''', username, display_name, encoded)
        set_roles(db, user_id, ['admin'])


def main():
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description='xSYSTEMx veritabanı kurulumu')
    parser.add_argument('command', choices=('schema', 'demo', 'admin', 'baglanti'))
    parser.add_argument('--database', default=os.getenv('ERP_DB_NAME', 'xSYSTEMx'))
    args = parser.parse_args()
    try:
        if args.command == 'schema':
            install(args.database)
        elif args.command == 'demo':
            seed(args.database)
        elif args.command == 'admin':
            username = input('Kullanıcı adı: ')
            name = input('Görünen ad: ')
            password = getpass('Parola: ')
            if password != getpass('Parolayı tekrar girin: '):
                raise DomainError('Parolalar eşleşmiyor.')
            create_admin(args.database, username, name, password)
        else:
            with transaction(args.database) as db:
                result = db.one("SELECT DB_NAME() AS db, SERVERPROPERTY('ProductVersion') AS version")
                print(f"{result['db']} · SQL Server {result['version']}")
    except (DomainError, pyodbc.Error, KeyError, ValueError, OSError) as error:
        print(f'İşlem tamamlanamadı. {error}', file=sys.stderr)
        return 1
    print(f'{args.database} için işlem tamamlandı.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
