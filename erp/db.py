import os
from contextlib import contextmanager


def connection_string(database=None):
    def value(item):
        return '{' + str(item).replace('}', '}}') + '}'

    settings = {
        'DRIVER': os.getenv('ERP_DB_DRIVER', 'ODBC Driver 18 for SQL Server'),
        'SERVER': os.getenv('ERP_DB_SERVER', r'.\SQLEXPRESS'),
        'DATABASE': database or os.getenv('ERP_DB_NAME', 'xSYSTEMx'),
        'Encrypt': os.getenv('ERP_DB_ENCRYPT', 'yes'),
        'TrustServerCertificate': os.getenv('ERP_DB_TRUST_CERTIFICATE', 'no'),
    }
    authentication = os.getenv('ERP_DB_AUTH', 'windows').lower()
    if authentication == 'windows':
        settings['Trusted_Connection'] = 'yes'
    elif authentication == 'sql':
        settings['UID'] = os.environ['ERP_DB_USER']
        settings['PWD'] = os.environ['ERP_DB_PASSWORD']
    else:
        raise ValueError('ERP_DB_AUTH için windows veya sql girin.')
    return ';'.join(f'{key}={value(item)}' for key, item in settings.items())


def postgres_enabled():
    return os.getenv('ERP_DB_DIALECT', '').lower() == 'postgres'


def connect(database=None, *, autocommit=False):
    if postgres_enabled():
        from .pg import connect_postgres
        connection = connect_postgres()
        connection.autocommit = autocommit
        return connection
    import pyodbc
    return pyodbc.connect(connection_string(database), timeout=5, autocommit=autocommit)


class Database:
    def __init__(self, connection, postgres=False):
        self.connection = connection
        self.postgres = postgres

    def execute(self, sql, *parameters):
        cursor = self.connection.cursor()
        if self.postgres:
            from .pg import translate
            sql, parameters = translate(sql, parameters)
            cursor.execute(sql, parameters)
            return cursor
        return cursor.execute(sql, *parameters)

    def _columns(self, cursor):
        if not self.postgres:
            while cursor.description is None:
                if not cursor.nextset():
                    return []
        if not cursor.description:
            return []
        return [getattr(column, 'name', column[0]) for column in cursor.description]

    def one(self, sql, *parameters):
        with self._cursor(sql, parameters) as cursor:
            columns = self._columns(cursor)
            row = cursor.fetchone() if columns else None
            return dict(zip(columns, row)) if row is not None else None

    def all(self, sql, *parameters):
        with self._cursor(sql, parameters) as cursor:
            columns = self._columns(cursor)
            return [dict(zip(columns, row)) for row in cursor.fetchall()] if columns else []

    def scalar(self, sql, *parameters):
        if self.postgres and 'sp_getapplock' in sql.lower():
            key = str(parameters[0] if parameters else '')
            with self.connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)', (key,))
            return 0
        row = self.one(sql, *parameters)
        return next(iter(row.values())) if row else None

    @contextmanager
    def _cursor(self, sql, parameters):
        cursor = self.connection.cursor()
        try:
            if self.postgres:
                from .pg import translate
                sql, parameters = translate(sql, parameters)
                cursor.execute(sql, parameters)
                yield cursor
            else:
                yield cursor.execute(sql, *parameters)
        finally:
            cursor.close()


@contextmanager
def transaction(database=None):
    postgres = postgres_enabled()
    connection = connect(database)
    try:
        if not postgres:
            connection.execute('SET XACT_ABORT ON; SET LOCK_TIMEOUT 10000;')
        yield Database(connection, postgres=postgres)
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
