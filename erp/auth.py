import hmac
import secrets
from functools import wraps

from flask import Blueprint, abort, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .common import DomainError, payload_json, run_operation
from .db import transaction


bp = Blueprint('auth', __name__)
ROLE_NAMES = {
    'admin': 'Yönetici', 'cashier': 'Kasiyer', 'purchasing': 'Satın Alma',
    'warehouse': 'Depo ve Lojistik', 'accounting': 'Muhasebe',
}
ROLE_PERMISSIONS = {
    'cashier': {'dashboard.read', 'sales.read', 'sales.write', 'returns.write', 'products.read',
                'customer.write', 'register.write', 'calendar.read'},
    'purchasing': {'dashboard.read', 'products.read', 'costs.read', 'inventory.read',
                   'purchase.read', 'purchase.write', 'calendar.read', 'calendar.write'},
    'warehouse': {'dashboard.read', 'products.read', 'inventory.read', 'inventory.write',
                  'purchase.read', 'calendar.read', 'calendar.write'},
    'accounting': {'dashboard.read', 'products.read', 'sales.read', 'costs.read', 'purchase.read',
                   'finance.read', 'finance.write', 'finance.report', 'calendar.read', 'calendar.write',
                   'documents.read', 'documents.write', 'customer.write', 'register.write'},
}
DUMMY_PASSWORD = generate_password_hash(secrets.token_hex(32))


def csrf_token():
    if 'csrf' not in session:
        session['csrf'] = secrets.token_urlsafe(32)
    return session['csrf']


def can(permission):
    permissions = getattr(g, 'permissions', set())
    return '*' in permissions or permission in permissions


def require(*permissions):
    def decorate(view):
        @wraps(view)
        def secured(*args, **kwargs):
            if g.user is None:
                if request.path.startswith('/api/'):
                    abort(401)
                return redirect(url_for('auth.login'))
            if not all(can(permission) for permission in permissions):
                abort(403)
            return view(*args, **kwargs)
        return secured
    return decorate


@bp.before_app_request
def load_session():
    g.user = None
    g.permissions = set()
    if request.endpoint == 'static':
        return
    if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
        expected = session.get('csrf', '')
        received = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token', '')
        if not expected or not hmac.compare_digest(expected.encode(), received.encode()):
            raise DomainError('İstek doğrulanamadı. Sayfayı yenileyip tekrar deneyin.', 403)
    user_id = session.get('user_id')
    if user_id is None:
        return
    with transaction() as db:
        user = db.one('''SELECT user_id, username, display_name FROM dbo.users
                         WHERE user_id = ? AND is_active = 1''', user_id)
        roles = db.all('''SELECT r.role_code FROM dbo.roles r JOIN dbo.user_roles ur ON ur.role_id = r.role_id
                          WHERE ur.user_id = ?''', user_id) if user else []
    if not user:
        session.clear()
        return
    g.user = user
    for role in roles:
        code = role['role_code']
        g.permissions.update({'*'} if code == 'admin' else ROLE_PERMISSIONS.get(code, ()))


@bp.get('/giris')
def login():
    if g.user:
        return redirect(url_for('screen', screen='ana-sayfa'))
    return render_template('login.html')


@bp.post('/giris')
def authenticate():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    if 0 < len(username) <= 100 and 0 < len(password) <= 256:
        with transaction() as db:
            user = db.one('''SELECT user_id, password_hash FROM dbo.users
                             WHERE username = ? AND is_active = 1''', username)
        if check_password_hash(user['password_hash'] if user else DUMMY_PASSWORD, password) and user:
            session.clear()
            session['user_id'] = user['user_id']
            session.permanent = True
            csrf_token()
            return redirect(url_for('screen', screen='ana-sayfa'), code=303)
    return render_template('login.html', error='Kullanıcı adı veya parola hatalı.'), 401


@bp.post('/cikis')
def logout():
    session.clear()
    return redirect(url_for('auth.login'), code=303)


def user_fields(data):
    username = str(data.get('username') or '').strip()
    display_name = str(data.get('display_name') or '').strip()
    if not username or len(username) > 100 or not display_name or len(display_name) > 160:
        raise DomainError('Kullanıcı adı ve görünen ad zorunludur.')
    return username, display_name


def password_hash(password, minimum=12):
    if not isinstance(password, str) or not minimum <= len(password) <= 256:
        raise DomainError(f'Parola {minimum}–256 karakter arasında olmalıdır.')
    return generate_password_hash(password)


def set_roles(db, user_id, roles):
    db.execute('DELETE dbo.user_roles WHERE user_id = ?', user_id).close()
    for role in roles:
        db.execute('''INSERT dbo.user_roles(user_id, role_id)
                       SELECT ?, role_id FROM dbo.roles WHERE role_code = ?''', user_id, role).close()


@bp.get('/api/users/lookup')
@require()
def users_lookup():
    if not any(can(permission) for permission in ('admin.users', 'inventory.write', 'returns.write', 'calendar.write')):
        abort(403)
    with transaction() as db:
        return db.all('SELECT user_id, display_name FROM dbo.users WHERE is_active = 1 ORDER BY display_name')


@bp.get('/api/users')
@require('admin.users')
def list_users():
    with transaction() as db:
        return db.all('''SELECT u.user_id, u.username, u.display_name, u.is_active,
                                (SELECT STRING_AGG(r.role_code, ',') FROM dbo.user_roles ur JOIN dbo.roles r
                                 ON r.role_id = ur.role_id WHERE ur.user_id = u.user_id) AS roles
                         FROM dbo.users u ORDER BY u.username''')


@bp.post('/api/users')
@bp.post('/api/users/<int:user_id>')
@require('admin.users')
def save_user(user_id=None):
    data = payload_json()
    username, display_name = user_fields(data)
    roles = data.get('roles')
    if not isinstance(roles, list) or not roles or any(not isinstance(role, str) or role not in ROLE_NAMES for role in roles):
        raise DomainError('En az bir geçerli rol seçin.')
    active = data.get('is_active', True)
    if not isinstance(active, bool):
        raise DomainError('Kullanıcı durumunu seçin.')
    encoded = password_hash(data.get('password')) if user_id is None or data.get('password') else None

    def save(db, actor):
        db.scalar('SELECT COUNT(*) FROM dbo.users WITH (TABLOCKX, HOLDLOCK)')
        if user_id is None:
            saved_id = db.scalar('''INSERT dbo.users(username, display_name, password_hash, is_active)
                                     OUTPUT inserted.user_id VALUES (?, ?, ?, ?)''', username, display_name, encoded, active)
        else:
            saved_id = db.scalar('''UPDATE dbo.users SET username = ?, display_name = ?, is_active = ?,
                                     password_hash = COALESCE(?, password_hash) OUTPUT inserted.user_id
                                     WHERE user_id = ? AND username <> N'__demo_seed__' ''',
                                 username, display_name, active, encoded, user_id)
            if saved_id is None:
                raise DomainError('Kullanıcı bulunamadı.', 404)
        set_roles(db, saved_id, sorted(set(roles)))
        if not db.scalar('''SELECT COUNT(*) FROM dbo.users u JOIN dbo.user_roles ur ON ur.user_id = u.user_id
                            JOIN dbo.roles r ON r.role_id = ur.role_id WHERE u.is_active = 1 AND r.role_code = 'admin' '''):
            raise DomainError('En az bir etkin yönetici kalmalıdır.', 409)
        return {'user_id': saved_id}

    return run_operation('users.save', data, save)
