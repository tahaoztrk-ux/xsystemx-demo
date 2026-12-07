"""Boş mağaza senaryosu: 18 ürün, dört tedarikçi, her üründe 50 depo ve 50 vitrin.

Satın alma tutarı yazılmaz. Sipariş rakamlarını ekrandan girince hesap orada yapılır.
"""

from dotenv import load_dotenv

from erp.db import transaction
from erp.inventory import save_product


SUPPLIERS = (
    ('Kuzey Tekstil', '05320001101', 'siparis@kuzeytekstil.example', '1111111111'),
    ('Ege Konfeksiyon', '05320001102', 'siparis@egekonfeksiyon.example', '2222222222'),
    ('Marmara Giyim', '05320001103', 'siparis@marmaragiyim.example', '3333333333'),
    ('Anadolu Dokuma', '05320001104', 'siparis@anadoludokuma.example', '4444444444'),
)

PRODUCTS = (
    ('Gömlek Beyaz M', 'GOMLEK-BEYAZ-M', '869100000001', 180, 450, 'Poplin gömlek, beyaz, beden M.'),
    ('Gömlek Beyaz L', 'GOMLEK-BEYAZ-L', '869100000002', 180, 450, 'Poplin gömlek, beyaz, beden L.'),
    ('Gömlek Lacivert M', 'GOMLEK-LACIVERT-M', '869100000003', 190, 470, 'Poplin gömlek, lacivert, beden M.'),
    ('Gömlek Lacivert L', 'GOMLEK-LACIVERT-L', '869100000004', 190, 470, 'Poplin gömlek, lacivert, beden L.'),
    ('Tişört Siyah M', 'TISORT-SIYAH-M', '869100000005', 70, 220, 'Pamuk tişört, siyah, beden M.'),
    ('Tişört Siyah L', 'TISORT-SIYAH-L', '869100000006', 70, 220, 'Pamuk tişört, siyah, beden L.'),
    ('Tişört Beyaz M', 'TISORT-BEYAZ-M', '869100000007', 65, 210, 'Pamuk tişört, beyaz, beden M.'),
    ('Sweatshirt Gri M', 'SWEAT-GRI-M', '869100000008', 240, 690, 'Üç iplik sweatshirt, gri, beden M.'),
    ('Sweatshirt Gri L', 'SWEAT-GRI-L', '869100000009', 240, 690, 'Üç iplik sweatshirt, gri, beden L.'),
    ('Kazak Bordo M', 'KAZAK-BORDO-M', '869100000010', 210, 580, 'Triko kazak, bordo, beden M.'),
    ('Kumaş Pantolon 32', 'PANTOLON-32', '869100000011', 280, 790, 'Kumaş pantolon, bel 32.'),
    ('Kumaş Pantolon 34', 'PANTOLON-34', '869100000012', 280, 790, 'Kumaş pantolon, bel 34.'),
    ('Kot Pantolon 32', 'KOT-32', '869100000013', 260, 740, 'Kot pantolon, bel 32.'),
    ('Kot Pantolon 34', 'KOT-34', '869100000014', 260, 740, 'Kot pantolon, bel 34.'),
    ('Ceket Siyah M', 'CEKET-SIYAH-M', '869100000015', 520, 1450, 'Blazer ceket, siyah, beden M.'),
    ('Ceket Siyah L', 'CEKET-SIYAH-L', '869100000016', 520, 1450, 'Blazer ceket, siyah, beden L.'),
    ('Etek Midi S', 'ETEK-MIDI-S', '869100000017', 160, 460, 'Midi etek, beden S.'),
    ('Elbise Desenli M', 'ELBISE-M', '869100000018', 340, 980, 'Desenli elbise, beden M.'),
)


def load(database=None):
    load_dotenv()
    with transaction(database) as db:
        if db.scalar('SELECT COUNT(*) FROM dbo.products'):
            raise SystemExit('Ürün kaydı var. Senaryo yalnızca boş mağazaya yüklenir.')
        actor = db.scalar("SELECT user_id FROM dbo.users WHERE username = N'yonetici' AND is_active = 1")
        if not actor:
            actor = db.scalar('SELECT TOP (1) user_id FROM dbo.users WHERE is_active = 1 ORDER BY user_id')
        if not actor:
            raise SystemExit('Etkin kullanıcı yok.')
        category_id = db.scalar("INSERT dbo.categories (name) OUTPUT INSERTED.category_id VALUES (N'Giyim')")
        for name, phone, email, tax_number in SUPPLIERS:
            db.scalar('''INSERT dbo.suppliers (name, phone, email, tax_number)
                         OUTPUT INSERTED.supplier_id VALUES (?, ?, ?, ?)''', name, phone, email, tax_number)
        for name, code, barcode, cost, price, notes in PRODUCTS:
            save_product(db, {
                'name': name, 'stock_code': code, 'barcode': barcode, 'category_id': category_id,
                'sale_price': price, 'tax_rate': 0, 'display_target': 50, 'critical_stock': 5,
                'notes': notes, 'purchase_cost': cost, 'warehouse_quantity': 50, 'display_quantity': 50,
            }, actor)
    print(f'{len(PRODUCTS)} ürün, {len(SUPPLIERS)} tedarikçi yüklendi. Her üründe depo 50, vitrin 50.')


if __name__ == '__main__':
    load()
