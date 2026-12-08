"""Postgres çevirisi. SQL Server sorguları demo Supabase'te bu katmandan geçer."""

import os
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def translate(sql, parameters):
    text = sql
    text = re.sub(r'\s+WITH\s*\(\s*(?:UPDLOCK|HOLDLOCK|TABLOCKX|ROWLOCK|NOLOCK)[^)]*\)', '', text, flags=re.I)
    text = rewrite_apply(text)
    text = rewrite_top(text)
    text = rewrite_output(text)
    text = re.sub(
        r'\bOFFSET\s+(\d+)\s+ROWS\s+FETCH\s+NEXT\s+(\d+)\s+ROWS\s+ONLY',
        r'OFFSET \1 LIMIT \2',
        text,
        flags=re.I,
    )
    text = re.sub(r'\bINSERT\s+dbo\.', 'INSERT INTO dbo.', text, flags=re.I)
    text = re.sub(r'\bDELETE\s+dbo\.', 'DELETE FROM dbo.', text, flags=re.I)
    text = re.sub(r'\bSYSUTCDATETIME\s*\(\s*\)', 'CURRENT_TIMESTAMP', text, flags=re.I)
    text = re.sub(r'\bNEWID\s*\(\s*\)', 'gen_random_uuid()::text', text, flags=re.I)
    text = re.sub(r'\bAS\s+bit\b', 'AS smallint', text, flags=re.I)
    text = rewrite_charindex(text)
    text = re.sub(r'\?\s+IS\s+NULL', 'CAST(? AS text) IS NULL', text, flags=re.I)
    text = re.sub(r"(?i)(?<![\w])N'", "'", text)
    text = text.replace('%', '%%').replace('?', '%s')
    return text, parameters


def rewrite_apply(sql):
    pattern = re.compile(r'\b(CROSS|OUTER)\s+APPLY\s*\(', re.I)
    keywords = {
        'WHERE', 'ORDER', 'GROUP', 'LEFT', 'RIGHT', 'INNER', 'FULL', 'JOIN', 'CROSS',
        'OUTER', 'ON', 'UNION', 'LIMIT', 'OFFSET', 'RETURNING', 'AND', 'OR',
    }
    while True:
        match = pattern.search(sql)
        if not match:
            return sql
        open_paren = match.end() - 1
        close_paren = _match_paren(sql, open_paren)
        inner = sql[open_paren:close_paren + 1]
        rest = sql[close_paren + 1:]
        alias = re.match(r'(\s*(?:AS\s+)?[A-Za-z_][\w]*)', rest, re.I)
        alias_text = ''
        if alias:
            word = alias.group(1).strip()
            word = re.sub(r'(?i)^AS\s+', '', word)
            if word.upper() not in keywords:
                alias_text = alias.group(1)
                rest = rest[alias.end():]
        if match.group(1).upper() == 'CROSS':
            replacement = 'CROSS JOIN LATERAL ' + inner + alias_text
        else:
            replacement = 'LEFT JOIN LATERAL ' + inner + alias_text + ' ON TRUE'
        sql = sql[:match.start()] + replacement + rest


def rewrite_top(sql):
    pattern = re.compile(r'\bSELECT\s+TOP\s+\(?\s*(\d+)\s*\)?', re.I)
    pieces = []
    cursor = 0
    while True:
        match = pattern.search(sql, cursor)
        if not match:
            pieces.append(sql[cursor:])
            break
        pieces.append(sql[cursor:match.start()])
        end = _select_end(sql, match.end())
        body = rewrite_top(sql[match.end():end]).rstrip()
        if not re.search(r'\bLIMIT\s+\d+\s*$', body, re.I):
            body = f'{body} LIMIT {match.group(1)}'
        pieces.append('SELECT ' + body)
        cursor = end
    return ''.join(pieces)


def rewrite_charindex(sql):
    pattern = re.compile(r'\bCHARINDEX\s*\(', re.I)
    while True:
        match = pattern.search(sql)
        if not match:
            return sql
        open_paren = match.end() - 1
        close_paren = _match_paren(sql, open_paren)
        inner = sql[open_paren + 1:close_paren]
        depth = 0
        split_at = None
        for index, char in enumerate(inner):
            if char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
            elif char == ',' and depth == 0:
                split_at = index
                break
        if split_at is None:
            return sql
        needle = inner[:split_at].strip()
        haystack = inner[split_at + 1:].strip()
        sql = sql[:match.start()] + f'STRPOS({haystack}, {needle})' + sql[close_paren + 1:]


def rewrite_output(sql):
    match = re.search(
        r'\bOUTPUT\s+((?:INSERTED\.\w+(?:\s+AS\s+\w+)?)(?:\s*,\s*INSERTED\.\w+(?:\s+AS\s+\w+)?)*)',
        sql,
        flags=re.I,
    )
    if not match:
        return sql
    columns = re.sub(r'\bINSERTED\.', '', match.group(1), flags=re.I)
    sql = sql[:match.start()] + sql[match.end():]
    sql = sql.rstrip().rstrip(';')
    return sql + ' RETURNING ' + columns


def _select_end(sql, start):
    depth = 0
    index = start
    while index < len(sql):
        char = sql[index]
        if char == "'":
            index += 1
            while index < len(sql):
                if sql[index] == "'":
                    if index + 1 < len(sql) and sql[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == '(':
            depth += 1
        elif char == ')':
            if depth == 0:
                return index
            depth -= 1
        index += 1
    return len(sql)


def _match_paren(sql, open_index):
    depth = 0
    index = open_index
    while index < len(sql):
        char = sql[index]
        if char == "'":
            index += 1
            while index < len(sql):
                if sql[index] == "'":
                    index += 1
                    break
                index += 1
            continue
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise ValueError('Parantez kapanmadı.')


def _types(sql):
    sql = re.sub(r'\bnvarchar\s*\(\s*max\s*\)', 'text', sql, flags=re.I)
    sql = re.sub(r'\bnvarchar\s*\(\s*(\d+)\s*\)', r'varchar(\1)', sql, flags=re.I)
    sql = re.sub(r'\bdatetime2\s*\(\s*\d+\s*\)', 'timestamp(0)', sql, flags=re.I)
    sql = re.sub(r'\buniqueidentifier\b', 'text', sql, flags=re.I)
    sql = re.sub(r'\btinyint\b', 'smallint', sql, flags=re.I)
    sql = re.sub(r'\bbit\b', 'smallint', sql, flags=re.I)
    sql = re.sub(r'\bLEN\s*\(', 'char_length(', sql, flags=re.I)
    sql = re.sub(r'\bIDENTITY\s*\(\s*1\s*,\s*1\s*\)', 'GENERATED BY DEFAULT AS IDENTITY', sql, flags=re.I)
    sql = re.sub(r'\bSYSUTCDATETIME\s*\(\s*\)', 'CURRENT_TIMESTAMP', sql, flags=re.I)
    sql = re.sub(r"(?i)(?<![\w])N'", "'", sql)
    sql = sql.replace('ISJSON(response_json) = 1', 'true')
    sql = re.sub(r'\s+WITH\s+CHECK\s+', ' ', sql, flags=re.I)
    return sql


def _statement_end(text, start):
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "'":
            index += 1
            while index < len(text):
                if text[index] == "'":
                    if index + 1 < len(text) and text[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ';' and depth == 0:
            return index + 1
        index += 1
    return len(text)


def schema_statements():
    chunks = []
    for name in ('schema.sql', 'migrations/001_additions.sql', 'migrations/003_product_card.sql'):
        chunks.append((ROOT / name).read_text(encoding='utf-8-sig'))
    source = '\n'.join(chunks)
    pattern = re.compile(
        r'\b(CREATE\s+TABLE|CREATE\s+UNIQUE\s+INDEX|CREATE\s+INDEX|CREATE\s+VIEW|ALTER\s+TABLE)\b',
        re.I,
    )
    statements = ['CREATE SCHEMA IF NOT EXISTS dbo']
    for match in pattern.finditer(source):
        end = _statement_end(source, match.start())
        statement = source[match.start():end].strip().rstrip(';')
        kind = match.group(1).upper()
        if kind == 'ALTER TABLE':
            if re.search(r'\bDROP\s+CONSTRAINT\b', statement, re.I):
                continue
            if re.search(r'\bADD\s+CONSTRAINT\b', statement, re.I) and not re.search(
                r'\bADD\s+(?!CONSTRAINT\b)\w+', statement, re.I
            ):
                continue
            statement = re.sub(r'\bADD\s+(?!COLUMN\b)(?!CONSTRAINT\b)', 'ADD COLUMN IF NOT EXISTS ', statement, count=1, flags=re.I)
        elif kind == 'CREATE TABLE':
            statement = re.sub(r'\bCREATE\s+TABLE\b', 'CREATE TABLE IF NOT EXISTS', statement, count=1, flags=re.I)
        elif kind.startswith('CREATE UNIQUE'):
            statement = re.sub(r'\bCREATE\s+UNIQUE\s+INDEX\b', 'CREATE UNIQUE INDEX IF NOT EXISTS', statement, count=1, flags=re.I)
        elif kind == 'CREATE INDEX':
            statement = re.sub(r'\bCREATE\s+INDEX\b', 'CREATE INDEX IF NOT EXISTS', statement, count=1, flags=re.I)
        elif kind == 'CREATE VIEW':
            statement = re.sub(r'\bCREATE\s+VIEW\b', 'CREATE OR REPLACE VIEW', statement, count=1, flags=re.I)
        statements.append(_types(statement))
    statements.extend(_seeds())
    return statements


def _seeds():
    return [
        """INSERT INTO dbo.roles (role_code, role_name) VALUES
           ('admin', 'Yönetici'), ('cashier', 'Kasiyer'), ('purchasing', 'Satın Alma'),
           ('warehouse', 'Depo ve Lojistik'), ('accounting', 'Muhasebe')
           ON CONFLICT (role_code) DO NOTHING""",
        """INSERT INTO dbo.stock_locations (location_code, name, location_type, is_sellable) VALUES
           ('WAREHOUSE', 'Depo', 'warehouse', 1),
           ('DISPLAY', 'Vitrin', 'display', 1),
           ('DEFECTIVE', 'Defolu', 'defective', 0),
           ('INSPECTION', 'İnceleme Emaneti', 'inspection', 0)
           ON CONFLICT (location_code) DO NOTHING""",
        """INSERT INTO dbo.cash_accounts (account_code, name, payment_channel) VALUES
           ('CASH', 'Fiziksel Kasa', 'cash'),
           ('CREDIT_CARD', 'Kredi Kartı', 'credit_card'),
           ('DEBIT_CARD', 'Banka Kartı', 'debit_card'),
           ('BANK_TRANSFER', 'Havale / EFT', 'bank_transfer')
           ON CONFLICT (account_code) DO NOTHING""",
        """INSERT INTO dbo.expense_categories (name)
           SELECT name FROM (VALUES
             ('Kira'), ('Elektrik / Su / Doğalgaz'), ('İnternet / Telefon'), ('Muhasebeci'),
             ('Personel'), ('Lojistik / Kargo / Nakliye'), ('Ambalaj / Sarf'), ('Bakım / Onarım'),
             ('POS Komisyonu'), ('Vergi / SGK'), ('Fire'), ('Diğer')
           ) AS defaults(name)
           WHERE NOT EXISTS (SELECT 1 FROM dbo.expense_categories AS existing WHERE existing.name = defaults.name)""",
        """INSERT INTO dbo.income_categories (name)
           SELECT name FROM (VALUES
             ('Satış Dışı Gelir'), ('Toptan Tahsilat'), ('Harici Tahsilat'), ('Diğer')
           ) AS defaults(name)
           WHERE NOT EXISTS (SELECT 1 FROM dbo.income_categories AS existing WHERE existing.name = defaults.name)""",
    ]


def install_schema():
    connection = connect_postgres(autocommit=True)
    statements = schema_statements()
    for index, statement in enumerate(statements, start=1):
        try:
            connection.execute(statement)
        except Exception as error:
            preview = ' '.join(statement.split())[:180]
            raise RuntimeError(f'{index}. ifade kurulamadı: {preview}') from error
    connection.close()
    return len(statements)


def connect_postgres(*, autocommit=False):
    import psycopg

    ref = os.environ.get('SUPABASE_PROJECT_REF', 'vvpzxatbwlhdoosgiqua')
    password = os.environ['SUPABASE_DB_PASSWORD']
    database = os.environ.get('SUPABASE_DB_NAME', 'postgres')
    attempts = [
        ('aws-1-eu-central-1.pooler.supabase.com', 5432, f'postgres.{ref}'),
    ]
    last = None
    for host, port, user in attempts:
        try:
            connection = psycopg.connect(
                host=host, port=port, dbname=database, user=user, password=password,
                sslmode='require', connect_timeout=12,
            )
            connection.execute("SET TIME ZONE 'UTC'")
            connection.execute("SET statement_timeout = '20000'")
            connection.commit()
            if autocommit:
                connection.autocommit = True
            return connection
        except Exception as error:
            print(f'baglanti olmadi {host}:{port} {error.__class__.__name__}', file=sys.stderr)
            last = error
    raise last
