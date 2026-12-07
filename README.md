# xSYSTEMx Mağaza ERP

xSYSTEMx tek mağazanın satış, stok, vitrin, finans ve takvim kayıtlarını aynı SQL Server veritabanında tutar. Arayüz Türkçe, tutarlar TL, iş günü ve rapor kesimi İstanbul saatine göredir. SQL Server tarih-saat kayıtları UTC saklanır. Arayüz varlıkları yereldir.

## Windows kurulumu

Python 3.11 veya daha yeni bir Python, Microsoft SQL Server 2019 veya üzeri ve Python ile aynı mimaride Microsoft ODBC Driver 18 kurun. SQL Server Express kullanılabilir. PowerShell’de proje klasöründeyken aşağıdaki komutları çalıştırın.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

Son komutun çıktısını `.env` dosyasında `ERP_SECRET_KEY` alanına yerleştirin. Mağaza ortamında aynı anahtarı saklayın. Anahtar değiştiğinde eski oturumlar kapanır.

| Ayar | Değer |
| --- | --- |
| `ERP_DB_SERVER` | Yerel Express örneği için `.\SQLEXPRESS`. Başka bir sunucu için `SUNUCU\ORNEK` veya `tcp:SUNUCU,PORT`. |
| `ERP_DB_NAME` | İşletme için `xSYSTEMx`. |
| `ERP_DB_AUTH` | Windows hesabıyla `windows`. SQL Server oturumuyla `sql` ve ayrıca `ERP_DB_USER`, `ERP_DB_PASSWORD`. |
| `ERP_DB_DRIVER` | Yüklü sürücü adı. Örneğin `ODBC Driver 18 for SQL Server`. |
| `ERP_DB_ENCRYPT` | Şifreleme için `yes`. |
| `ERP_DB_TRUST_CERTIFICATE` | `.env.example` yerel Express’in kendi sertifikası için `yes` kullanır. Güvenilen sertifika kurulu mağaza sunucusunda `no` kullanın. |
| `ERP_HOST`, `ERP_PORT` | Yerel varsayılan `127.0.0.1:5000`. Mağaza ağından erişim için bind adresini ve Windows güvenlik duvarını mağaza ağına göre ayarlayın. |
| `ERP_COOKIE_SECURE` | HTTPS üzerinden bir ters vekil ile yayımlarken `1`. Yerel HTTP için `0`. |

SQL Server sertifikası ve ODBC bağlantı seçenekleri için [Microsoft ODBC Driver belgeleri](https://learn.microsoft.com/en-us/sql/connect/odbc/dsn-connection-string-attribute).

```powershell
.\.venv\Scripts\python.exe kurulum.py schema
.\.venv\Scripts\python.exe kurulum.py baglanti
.\.venv\Scripts\python.exe kurulum.py admin
.\baslat.bat
```

Tarayıcıda `http://127.0.0.1:5000` adresini açın. `admin` komutunda kullanıcı adı, görünen ad ve en az 12 karakterli parola girin. Yönetici, Ana Sayfa içindeki **Kullanıcılar** panelinden diğer kullanıcıları ekler ve rollerini seçer. Uygulama hesabı için ERP veritabanındaki veri erişimi, kurulum hesabı için DDL ve gerekirse veritabanı oluşturma yetkisi gerekir. İşletme hesabına `sysadmin` vermeden kurulum ve çalışma kimliklerini ayırabilirsiniz.

### Mevcut veritabanı ve demo

`schema.sql` ilk teslimin özgün kopyasıdır. `kurulum.py schema` özgün şemayı seçili veritabanına uygular ve stok görünümünü mevcut nesne ve izinlerini koruyarak günceller. Ardından sayısal sırayla `migrations/*.sql` çalışır. Migration’lar miktar, finans ilişkileri, benzersizlik ve işlem anahtarlarını güçlendirir. Eski veride yeni kısıtlarla çelişen durum varsa ilgili migration geri alınır. Yedekten alınan test kopyasında kayıtları inceleyip düzeltmeyi doğruladıktan sonra yeniden uygulayın.

Demo sipariş, kısmi mal kabul, fatura, satış, gider ve planları ayrı komutla ekler. Örnekler mevcut kayıtlarla çakışırsa seed işlemi bütünüyle geri alınır. Başarılı seed tekrarında kayıtlar ve stok adetleri korunur. Demo kullanıcısı kapalıdır. Demo için ayrı veritabanı kullanın.

```powershell
.\.venv\Scripts\python.exe kurulum.py schema --database xSYSTEMx_test
.\.venv\Scripts\python.exe kurulum.py demo --database xSYSTEMx_test
```

## İşlem ve rapor davranışı

- Satış, iade, stok ve para işlemleri SQL transaction içinde kaydedilir. Başarılı bir isteğin aynı kimlikle yeniden gönderilmesi önceki sonucu döndürür. Farklı bir istek aynı işlem anahtarını kullanırsa sunucu çakışmayı reddeder.
- Fiziksel kasanın beklenen nakdi, açılış tutarı ve nakit hareketlerinden hesaplanır. Harici banka/POS işlemlerinin gerçekleşme bilgisi ve referansı uygulamaya girilir. Kart ve havale iadeleri, gerçekleştiğinde kendi hesaplarına kaydedilir.
- Vadesi olan kesinleşmiş belgeler cari ve takvime yansır. Ödeme zamanı ve belgenin gider dönemi farklı olabilir. Aylık tekrarlar, **Bu Ayı Oluştur** ile seçili ay için yeniden oluşturulabilir. Aynı kuralın aynı ayda tek planı vardır.
- Evrak ekranı belge bilgisi, bağlantı ve teslim takibi yapar. Fiş yazdırma dahili kullanım içindir. Excel düğmeleri bilgi bildirimi gösterir.

## Yedek ve geri yükleme

Önce SQL Server Management Studio’da işletme veritabanına sağ tıklayıp **Tasks → Back Up** ile tam `.bak` yedeği alın. Yedek hedefi SQL Server hizmet hesabının yazabildiği bir klasör olmalıdır. Dosyayı işletme erişim kurallarına göre saklayın.

SSMS’de **Databases → Restore Database → Device** ile yedeği seçin. Hedef veritabanını `xSYSTEMx_restore_test` gibi ayrı bir adla girin. **Files** bölümünde ayrı fiziksel veri ve günlük dosyası yolları seçin. Mevcut işletme veritabanının üzerine yazma seçeneğini kullanmadan geri yükleyin. Test bağlantısını doğrulayın ve migration’ları bu kopyaya uygulayın.

```powershell
.\.venv\Scripts\python.exe kurulum.py baglanti --database xSYSTEMx_restore_test
.\.venv\Scripts\python.exe kurulum.py schema --database xSYSTEMx_restore_test
```

## Testler

Gerçek SQL Server senaryoları için ayrı, `_test` ile biten bir veritabanı seçin. Testler burada yeni örnek kayıtlar bırakır. Sonucu işletme raporları için kullanmayın.

```powershell
$env:ERP_TEST_DB_NAME = 'xSYSTEMx_test'
.\.venv\Scripts\python.exe -m pytest -m 'not browser' -q
```

Tarayıcı kontrolü isteğe bağlı Playwright paketi ve Chromium ile çalışır. Kurulu Edge’i kullanmak için `ERP_BROWSER_CHANNEL=msedge` seçilebilir.

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
$env:ERP_TEST_BROWSER = '1'
.\.venv\Scripts\python.exe -m pytest -m browser -q
```

`ERP_TEST_DB_NAME` yoksa SQL testleri atlanır. Açıkça verilen test sunucusuna bağlantı başarısız olduğunda test koşusu hata verir. `ERP_TEST_BROWSER` verilmezse tarayıcı kontrolü atlanır.

## Bağlantı sorunları

- `kurulum.py baglanti` ile sürücü ve sunucu bağlantısını sınayın. Windows Hizmetleri’nde doğru SQL Server örneğinin çalıştığını ve `.env` içindeki örnek adını kontrol edin. İsimli uzak örnek için açık TCP portu kullanabilir veya örnek keşfini yapılandırabilirsiniz.
- Windows kimlik doğrulamasında betiği çalıştıran Windows hesabının SQL Server erişimi olmalıdır. SQL kimlik doğrulamasında sunucu karma kimlik doğrulamasına açık olmalı, oturum adı ve parola doğru girilmelidir.
- Sertifika zinciri hatalarında sunucunun adıyla eşleşen, güvenilen bir sertifika yapılandırın. Yerel Express’in kendi sertifikasıyla bağlantıyı sınarken `.env.example` ayarları kullanılabilir.
- `baslat.bat` başlarken bağlantıyı kontrol eder. Uygulama açılıyor ama tablolar okunamıyorsa `kurulum.py schema` komutunu doğru veritabanına uyguladığınızı ve uygulama hesabının izinlerini kontrol edin.
