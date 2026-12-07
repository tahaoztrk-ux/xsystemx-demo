# Cursor devir notu

Çalışma dizini `C:\Users\User\Desktop\ERP\maerp`. Kullanıcının ekindeki gereksinimler `C:\Users\User\.codex\attachments\fe47964e-8fa6-4ad4-9072-10294bb1c165\Pasted text.txt` dosyasında. ERP’nin dili Türkçe. V1 tek mağaza, depo, vitrin ve fiziksel nakit kasası kullanıyor.

## Mevcut durum

- Copilot’un teslim ettiği `schema.sql` özgün haliyle duruyor. SHA-256 `21A4CE83E749E5BC713206C20C62D21B0A21C0CD3644B66D9BCE9C77F3495BE8`.
- `migrations/001_additions.sql`, `migrations/002_integrity.sql`, `seed_demo.sql`, `kurulum.py`, `app.py`, Flask servisleri, Jinja şablonları ve altı ekranın yerel ön yüz dosyaları mevcut. Bağımlılıklar `.venv` içine kuruldu. Kurulum ve geri yükleme adımları `README.md` içinde. Başlatıcı `baslat.bat`.
- Gerçek yerel SQL Server Express `16.0.1220.3` örneği `.\SQLEXPRESS`. Yalnızca `xSYSTEMx_test` üzerinde kurulum ve demo çalıştırıldı. Python/SQL komutları Windows kimliğiyle bağlantı kurabilmek için Codex'in varsayılan sandbox'ı dışında çalıştırılmak zorunda kaldı. Bu sandbox dışında bağlantı başarılı.
- Son kabul koşusunda 27 test 18,16 saniyede geçti. Bunların 26’sı gerçek SQL Server testi, biri Chromium tarayıcı kontrolü. Tarayıcı tüm altı ekranı, barkod Enter akışını, ödeme panelini, Escape ve dört Excel düğmesini kontrol etti. Edge ile tekrarlanan son koşu da 27 testle geçti. Waitress üzerinden `app.py` giriş sayfası HTTP 200 döndürdü.
- SQL kapsamına tekrar kurulum ve seed sırasında mevcut verinin korunması, eşzamanlı son ürün satışı ve ödeme, fiyat ve maliyetin tarihçesi, iade/değişim, işlem ortasında geri alma, parçalı alım ve tedarikçi borcu, sevkiyat, kasa, fire, sayım ve aylık planlar dahil. Test veritabanı verilmediğinde SQL testleri atlanır.

## İşletmeye geçişte doğrulanacaklar

1. Kodu değiştireceksen `ERP_TEST_DB_NAME=xSYSTEMx_test`, `ERP_DB_TRUST_CERTIFICATE=yes` ile `.venv\Scripts\python.exe -m pytest -m 'not browser' -q` çalıştır. Tarayıcı testinde `ERP_TEST_BROWSER=1` kullan ve Playwright kurulu Python ile `-m pytest -m browser -q` çalıştır. Özgün şemayı koru ve SQL testleri için ayrı veritabanını kullan.
2. İşletmeye kurulum istendiğinde README'deki yedekleme adımlarını uygula ve varsa yedeği ayrı test kopyasına geri yükleyerek dene. İşletme ayarlarını `.env` dosyasında tanımla, `kurulum.py schema` çalıştır ve ilk yönetici parolasını `kurulum.py admin` sırasında etkileşimli al.
3. Mağaza ağından erişim, kullanılan kimlik doğrulaması ve yazıcıyı hedef ortamda doğrula. Yerel SQL doğrulamaları Windows kimliğiyle yapıldı.
