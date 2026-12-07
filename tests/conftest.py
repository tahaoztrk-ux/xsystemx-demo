import os
from uuid import uuid4

import pytest
from werkzeug.security import generate_password_hash


@pytest.fixture(scope='session')
def test_database():
    name = os.getenv('ERP_TEST_DB_NAME')
    if not name:
        pytest.skip('ERP_TEST_DB_NAME verilmedi. Gerçek SQL Server doğrulaması yapılmadı.')
    if not name.lower().endswith('_test'):
        pytest.fail('Entegrasyon testleri yalnızca adı _test ile biten ayrı bir veritabanında çalışır.')
    from erp.db import transaction
    with transaction(name) as db:
        if db.scalar('SELECT DB_NAME()').lower() != name.lower():
            pytest.fail('Açılan veritabanı ile ERP_TEST_DB_NAME farklı.')
        if not db.scalar("SELECT OBJECT_ID(N'dbo.operation_requests', N'U')"):
            pytest.fail('Test veritabanına önce şemayı uygulayın.')
    previous = os.environ.get('ERP_DB_NAME')
    os.environ['ERP_DB_NAME'] = name
    try:
        yield name
    finally:
        if previous is None:
            del os.environ['ERP_DB_NAME']
        else:
            os.environ['ERP_DB_NAME'] = previous


@pytest.fixture(scope='session')
def app(test_database):
    from app import create_app
    return create_app({'TESTING': True, 'SECRET_KEY': uuid4().hex * 2})


@pytest.fixture(scope='session')
def make_user(test_database):
    from erp.auth import set_roles
    from erp.db import transaction

    user_ids = []

    def create(role='admin'):
        username = f'test-{role}-{uuid4().hex[:10]}'
        password = uuid4().hex
        with transaction(test_database) as db:
            user_id = db.scalar('''INSERT dbo.users(username, display_name, password_hash)
                OUTPUT inserted.user_id VALUES (?, ?, ?)''', username, username, generate_password_hash(password))
            set_roles(db, user_id, [role])
        user_ids.append(user_id)
        return {'user_id': user_id, 'username': username, 'password': password}

    yield create
    with transaction(test_database) as db:
        for user_id in user_ids:
            db.execute('UPDATE dbo.users SET is_active = 0 WHERE user_id = ?', user_id).close()


@pytest.fixture(scope='session')
def admin(make_user):
    return make_user()


@pytest.fixture
def client(app, admin):
    return signed_client(app, admin)


def signed_client(app, user):
    result = app.test_client()
    with result.session_transaction() as session:
        session.update(user_id=user['user_id'], csrf=uuid4().hex)
    return result


def post(client, path, data, key=None, method='POST'):
    with client.session_transaction() as session:
        csrf = session['csrf']
    return client.open(path, method=method, json=data, headers={
        'X-CSRF-Token': csrf,
        'Idempotency-Key': key or str(uuid4()),
    })


@pytest.fixture
def api_post(client):
    return lambda path, data, key=None, method='POST': post(client, path, data, key, method)
