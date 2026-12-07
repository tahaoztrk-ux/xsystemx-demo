import os
from threading import Thread
from urllib.parse import urlsplit

import pytest
from werkzeug.serving import make_server

from kurulum import seed


pytestmark = [
    pytest.mark.browser,
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv('ERP_TEST_BROWSER') != '1', reason='ERP_TEST_BROWSER=1 ile tarayıcı testini açın.'),
]


@pytest.fixture
def local_app_url(app, test_database):
    seed(test_database)
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_six_screens_barcode_and_excel(local_app_url, admin):
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        pytest.fail(f'Tarayıcı testi için Playwright kurulmalı. {error}')

    screens = (
        ('ana-sayfa', 'Ana Sayfa', False),
        ('hizli-satis', 'Hızlı Satış', True),
        ('urunler-ve-stok', 'Ürünler ve Stok', True),
        ('vitrin', 'Vitrin Yönetimi', False),
        ('kasa-ve-finans', 'Kasa ve Finans', True),
        ('takvim', 'Takvim ve Planlayıcı', False),
    )
    origin_host = urlsplit(local_app_url).netloc
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv('ERP_BROWSER_CHANNEL') or None, headless=True, timeout=15000)
        context = browser.new_context()
        try:
            page = context.new_page()
            page.set_default_timeout(10000)
            errors = []
            foreign_hosts = set()
            page.on('pageerror', lambda error: errors.append(str(error)))

            def check_request(request):
                url = urlsplit(request.url)
                if url.scheme in ('https', 'http') and url.netloc != origin_host:
                    foreign_hosts.add(url.netloc)

            def check_response(response):
                if response.status >= 400 and response.request.resource_type in ('document', 'fetch', 'xhr', 'script', 'stylesheet'):
                    errors.append(f'{response.status} {urlsplit(response.url).path}')

            page.on('request', check_request)
            page.on('response', check_response)
            page.goto(f'{local_app_url}/giris')
            page.get_by_label('Kullanıcı adı').fill(admin['username'])
            page.get_by_label('Parola').fill(admin['password'])
            page.get_by_role('button', name='Oturum Aç').click()
            expect(page).to_have_url(f'{local_app_url}/ana-sayfa')
            nav = page.get_by_role('navigation', name='Ana ekranlar')
            expect(nav.get_by_role('link')).to_have_count(6)
            notice = page.get_by_role('dialog', name='Bu özellik şu an kullanılmamaktadır.')

            for path, name, can_export in screens:
                nav.get_by_role('link', name=name, exact=True).click()
                expect(page).to_have_url(f'{local_app_url}/{path}')
                expect(page.get_by_role('heading', name=name, exact=True)).to_be_visible()
                expect(page.get_by_text('Yükleniyor…', exact=True)).to_have_count(0, timeout=10_000)
                expect(page.locator('#status.error')).to_have_count(0)
                if can_export:
                    control = page.get_by_role('button', name="Excel'e Aktar (.xlsx)", exact=True)
                    expect(control).to_be_enabled()
                    control.press('Enter')
                    expect(notice).to_be_visible()
                    page.keyboard.press('Escape')
                    expect(notice).not_to_be_visible()

                if path == 'hizli-satis':
                    search = page.get_by_role('searchbox', name='Barkod veya ürün adı')
                    search.fill('DEMO10000001')
                    search.press('Enter')
                    expect(page.get_by_text('DEMO Pamuklu Tişört / Beyaz / M', exact=True)).to_be_visible()
                    expect(search).to_be_empty()
                    expect(search).to_be_focused()
                    page.get_by_role('button', name='Satışı Tamamla', exact=True).click()
                    checkout = page.get_by_role('dialog', name='Satış Ödemesi')
                    expect(checkout.get_by_text('Ödenecek tutar', exact=False)).to_be_visible()
                    page.keyboard.press('Escape')
                    expect(checkout).not_to_be_visible()

                if path == 'urunler-ve-stok':
                    control = page.get_by_role('button', name="Excel'den Toplu Aktar", exact=True)
                    expect(control).to_be_enabled()
                    control.click()
                    expect(notice).to_be_visible()
                    notice.get_by_role('button', name='Kapat').click()
                    expect(notice).not_to_be_visible()

            assert not foreign_hosts, f'Haricî ağ istekleri: {sorted(foreign_hosts)}'
            assert not errors, errors
        finally:
            context.close()
            browser.close()
