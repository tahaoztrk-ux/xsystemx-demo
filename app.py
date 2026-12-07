import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    import psycopg
except ImportError:
    psycopg = None
try:
    import pyodbc
except ImportError:
    pyodbc = None
from dotenv import load_dotenv
from flask import Flask, abort, g, jsonify, redirect, render_template, request, url_for
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException

from erp import auth
from erp.common import DomainError


ROOT = Path(__file__).resolve().parent
TRIAL_FILE = ROOT / 'deneme.baslangic'


def trial_left():
    days = int(os.getenv('ERP_TRIAL_DAYS') or '0')
    if days <= 0:
        return None
    if not TRIAL_FILE.exists():
        TRIAL_FILE.write_text(date.today().isoformat(), encoding='utf-8')
    start = date.fromisoformat(TRIAL_FILE.read_text(encoding='utf-8').strip())
    return days - (date.today() - start).days


def mobile_browser():
    agent = (request.user_agent.string or '').lower()
    marks = ('iphone', 'ipad', 'ipod', 'android', 'mobile', 'iemobile', 'opera mini', 'blackberry', 'webos')
    return any(mark in agent for mark in marks)


SCREENS = {
    'ana-sayfa': ('Ana Sayfa', 'dashboard.read', '#1E293B', 'home'),
    'hizli-satis': ('Hızlı Satış', 'sales.read', '#059669', 'cart'),
    'urunler-ve-stok': ('Ürünler ve Stok', 'products.read', '#2563EB', 'box'),
    'vitrin': ('Vitrin Yönetimi', 'inventory.read', '#D97706', 'layout'),
    'kasa-ve-finans': ('Kasa ve Finans', 'finance.read', '#BE123C', 'wallet'),
    'takvim': ('Takvim ve Planlayıcı', 'calendar.read', '#4F46E5', 'calendar'),
}
HTTP_MESSAGES = {
    400: 'İstek geçersiz.', 401: 'Oturum açmanız gerekiyor.', 403: 'Bu işlem için yetkiniz yok.',
    404: 'Kayıt veya sayfa bulunamadı.', 405: 'İşlem yöntemi geçersiz.',
    413: 'Gönderilen veri çok büyük.', 415: 'İstek veri türü geçersiz.', 500: 'İşlem tamamlanamadı.',
}


class ERPJSON(DefaultJSONProvider):
    @staticmethod
    def default(value):
        if isinstance(value, datetime):
            return value.replace(tzinfo=value.tzinfo or timezone.utc).isoformat()
        if isinstance(value, date):
            return value.isoformat()
        return DefaultJSONProvider.default(value)


def create_app(config=None):
    load_dotenv(ROOT / '.env')
    app = Flask(__name__)
    app.json = ERPJSON(app)
    app.config.from_mapping(
        SECRET_KEY=os.getenv('ERP_SECRET_KEY'), SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.getenv('ERP_COOKIE_SECURE') == '1',
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8), MAX_CONTENT_LENGTH=12 * 1024 * 1024,
    )
    if config:
        app.config.update(config)
    if not app.secret_key or len(app.secret_key) < 32:
        raise RuntimeError('ERP_SECRET_KEY için .env dosyasında en az 32 karakterlik bir anahtar tanımlayın.')

    from erp import finance, inventory, sales
    for blueprint in (auth.bp, inventory.bp, sales.bp, finance.bp):
        app.register_blueprint(blueprint)

    @app.before_request
    def trial_guard():
        if request.endpoint == 'static':
            return None
        if os.getenv('ERP_DEMO') == '1' and mobile_browser():
            message = 'Demo sürümünde mobil ile girilmez. Sadece bilgisayar bağlantısı gereklidir.'
            if request.path.startswith('/api/'):
                return jsonify(error=message), 403
            return render_template('mobile.html'), 403
        left = trial_left()
        g.trial_left = left
        if left is None or left > 0 or request.endpoint == 'static':
            return None
        message = 'Deneme süresi bitti. Devam etmek için asıl sürüm gerekir.'
        if request.path.startswith('/api/'):
            return jsonify(error=message), 403
        return render_template('error.html', error=message, status=403), 403

    @app.context_processor
    def page_context():
        return {
            'screens': SCREENS, 'can': auth.can, 'csrf_token': auth.csrf_token,
            'demo': os.getenv('ERP_DEMO') == '1', 'demo_lock': os.getenv('ERP_DEMO_LOCK') == '1',
            'trial_left': getattr(g, 'trial_left', None),
        }

    @app.get('/')
    def index():
        return redirect(url_for('screen', screen='ana-sayfa'))

    @app.get('/<screen>')
    @auth.require()
    def screen(screen):
        if screen not in SCREENS:
            abort(404)
        title, permission, accent, icon = SCREENS[screen]
        if not auth.can(permission):
            abort(403)
        return render_template('screen.html', screen=screen, title=title, accent=accent,
                               permissions=sorted(g.permissions), roles=auth.ROLE_NAMES)

    def error_response(message, status):
        if request.path.startswith('/api/'):
            return jsonify(error=message), status
        return render_template('error.html', error=message, status=status), status

    @app.errorhandler(DomainError)
    def domain_error(error):
        return error_response(str(error), error.status)

    @app.errorhandler(HTTPException)
    def http_error(error):
        return error_response(HTTP_MESSAGES.get(error.code, 'İstek tamamlanamadı.'), error.code)

    if pyodbc is not None:
        @app.errorhandler(pyodbc.Error)
        def database_error(error):
            state = str(error.args[0]) if error.args else ''
            if state == '23000':
                return error_response('Kayıt başka bir kayıtla çakışıyor veya veri kuralını ihlal ediyor.', 409)
            if state in {'40001', 'HYT00', 'HYT01'} or '(1222)' in str(error):
                return error_response('İşlem şu anda meşgul. Aynı işlem anahtarıyla tekrar deneyin.', 409)
            app.logger.error('SQL Server işlemi başarısız. SQLSTATE=%s', state)
            return error_response('Veritabanına erişilemedi. Bağlantıyı kontrol edin.', 503)

    if psycopg is not None:
        @app.errorhandler(psycopg.Error)
        def postgres_error(error):
            state = getattr(error, 'sqlstate', '') or ''
            if state == '23505':
                return error_response('Kayıt başka bir kayıtla çakışıyor veya veri kuralını ihlal ediyor.', 409)
            if state in {'40001', '40P01'}:
                return error_response('İşlem şu anda meşgul. Aynı işlem anahtarıyla tekrar deneyin.', 409)
            app.logger.error('Postgres işlemi başarısız. SQLSTATE=%s', state)
            return error_response('Veritabanına erişilemedi. Bağlantıyı kontrol edin.', 503)

    @app.after_request
    def response_headers(response):
        if request.endpoint != 'static':
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "form-action 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    return app


if __name__ == '__main__':
    from waitress import serve
    application = create_app()
    port = int(os.getenv('PORT') or os.getenv('ERP_PORT', '5000'))
    host = os.getenv('ERP_HOST') or ('0.0.0.0' if os.getenv('PORT') else '127.0.0.1')
    serve(application, host=host, port=port)
