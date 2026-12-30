# PDFMotor-MD

[![test](https://github.com/hasanimer/pdfmotor-md/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/hasanimer/pdfmotor-md/actions/workflows/test.yml) [![PyPI](https://img.shields.io/pypi/v/pdfmotor)](https://pypi.org/project/pdfmotor/) [![lisans: MIT](https://img.shields.io/badge/lisans-MIT-blue.svg)](LICENSE)

**Doğrulanabilir PDF → Markdown dönüştürücü.** `convert` komutu PDF'in metnini Markdown'a, yani başlıkları `#` ile işaretlenmiş düz metne çevirir. Ayrı bir komut olan `verify` bu metni kaynak PDF'le karakter karakter karşılaştırır ve farkları sayfasıyla gösterir.

- **PDFium ile dönüştürür.** Metni, Chrome'un da kullandığı PDFium'un üstüne kurulu kendi motoruyla okur. Başlıkları, paragrafları ve dipnotları yazı tipinden ve konumdan tahmin eder.
- **Poppler ile bağımsız doğrular.** Aynı PDF'i, dönüştürmede hiç kullanılmayan ikinci bir motorla yeniden okur ve iki metni karşılaştırır.
- **Farkı sayfa sayfa gösterir.** Eksik, fazla ve yeri değişmiş metni yazar; bilerek attığı üstbilgi, altbilgi ve sayfa numaralarını da ayrıca listeler.

Mevzuat, karar derlemesi, tez ve rapor gibi uzun Türkçe metinler için geliştirildi. Bilgisayarınızda, komut satırından çalışır; araç belgeyi hiçbir yere göndermez ([Claude Code ile kullanım](#claude-code-ile-isteğe-bağlı) bunun dışındadır).

En iyi sonuç tek sütunlu, metin katmanlı belgelerde alınır. **`--ocr`** taranmış sayfalardaki yazıyı yerel Tesseract ile okur. **`--tables`** çizgili tablolarda boş ve birleşik hücreleri korur. **[`--advanced`](#beş-gelişmiş-özellik)** çok sütunlu sayfalar, çizgisiz tablolar ve soluk taramalar için ek işlemleri açar, tabloları Excel ve CSV olarak da yazar. Hepsi isteğe bağlıdır. Tarama hatalarını, başlıkları ve hücrelerin yerini PDF'ten denetleyin.

[Hızlı başlangıç](#hızlı-başlangıç) · [Fark raporu](#fark-raporu) · [Kurulum](#kurulum) · [Kullanım](#kullanım) · [Sınırlar](#bilinen-sınırlar) · [English](#english)

## Hızlı başlangıç

Önce git, uv ve Poppler'ı [kurun](#kurulum), sonra depoyu indirin:

```bash
git clone https://github.com/hasanimer/pdfmotor-md
```

```bash
cd pdfmotor-md
```

Belgenin uygun olup olmadığına bakın. `belge.pdf` yerine kendi dosyanızın yolunu yazın; adında boşluk varsa tırnak içine alın (`"Yargıtay Kararı 2024.pdf"`):

```bash
uv run scripts/pdf2md.py probe belge.pdf
```

Dönüştürün. Çıktı, bulunduğunuz klasörde `belge-md/belge.md` olur; dosya PDF'in adını taşır:

```bash
uv run scripts/pdf2md.py convert belge.pdf belge-md
```

Doğrulayın; dönüştürme bunu kendiliğinden yapmaz:

```bash
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

GDPR'nin 88 sayfalık PDF'inden çıkan Markdown'ın bir bölümü:

```markdown
*Article 33*

### Notification of a personal data breach to the supervisory authority

1\. In the case of a personal data breach, the controller shall without undue delay and,
where feasible, not later than 72 hours after having become aware of it, notify …
```

## Fark raporu

Yukarıdaki dosyada iki sayıyı bilerek bozunca (`72 hours` → `27 hours`, `20 000 000 EUR` → `20 000 EUR`) `verify` ikisini de bulur. Çıktı kısaltılmıştır:

```text
Karşılaştırma motoru: pdftotext | sayfa 1–88
Karakter (boşluksuz) : PDF 295592 | MD 295589
Bilerek atılan, karşılaştırma dışı: üst/altbilgi 88 satır / 4391 karakter
  üst/altbilgi: '#.#.# EN Official Journal of the European Union L #/#'×44 …
PDF'te olup MD'de olmayan : 2 yer, 5 karakter
MD'de olup PDF'te olmayan : 1 yer, 2 karakter
  s. 17: …and,wherefeasible,notlaterthan▶ EKSİK [2] 72 FAZLA [2] 27
  s. 83: …toadministrativefinesupto20000▶ EKSİK [3] 000
Sonuç: KABUL EDİLEBİLİR (her farkı ve uyarıyı oku, açıkla) — fark oranı %0.0024
```

`EKSİK` PDF'te olup Markdown'da olmayan, `FAZLA` Markdown'da olup PDF'te olmayan, `YERİ FARKLI` iki tarafta da bulunup sırası değişmiş metindir. `▶` farkın yerini, köşeli ayraç kaç karakter olduğunu gösterir. Boşluklar karşılaştırılmadığı için metin bitişik yazılır. Bilerek atılan satırlarda `#`, değişen rakamın yerini tutar.

| Sonuç | Anlamı | Ne yapmalı |
|---|---|---|
| `TAM EŞLEŞME` | Metinde fark yok, uyarı yok | Atılan satırların listesine, başlıklara ve belgedeki görsellere göz atın |
| `KABUL EDİLEBİLİR` | Az fark ya da bir uyarı var | Farkların **hepsini** okuyun |
| `SIRA FARKI` | Metnin %2'den çoğu başka sırada; belge çok sütunlu olabilir | Sırayı gözle denetleyin, `EKSİK` ve `FAZLA` satırlarını da okuyun |
| `BAŞARISIZ` | Fark çok ya da uzun veya üretilen tablo sonradan değişmiş | Nedenini bulmadan çıktıyı kullanmayın |
| `GÖRSEL KONTROL GEREKLİ` | OCR ile okunan metni karşılaştıracak bağımsız metin katmanı yok | Çıktıyı sayfa görüntüleriyle karşılaştırın |

**`KABUL EDİLEBİLİR` "sorun yok" demek değildir.** Sonuç fark oranına göre verilir ve tek bir rakamın değişmesi oranı çok az oynatır: yukarıdaki örnekte para cezası bin kat küçülmüştür.

**Liste kısaltılmış olabilir.** `verify` her türden yalnız en büyük 8 farkı yazar; tek rakamlık fark bu listeye giremeyebilir. Sonda `… fark daha var` yazıyorsa komutu orada verilen `--show` sayısıyla yeniden çalıştırın.

**Doğrulama neyi ölçmez?** Başlık düzeylerini, paragraf sınırlarını, sözcük arası boşlukları, hücrelerin yerini ve bilerek atılan satırların doğru seçilip seçilmediğini. Metinli bir sayfaya resim olarak yapıştırılmış tablo ya da kaşe Markdown'a geçmese bile sonuç `TAM EŞLEŞME` olabilir. Bunlara gözle bakmak gerekir.

Betiklerde kullanacaklar için: ilk iki sonuçta çıkış kodu 0, ötekilerde 1'dir.

## Hangi belgeler için

| Belge | Durum |
|---|---|
| Bilgisayarda hazırlanmış (taranmamış), tek sütunlu PDF | Uygundur |
| Taranmış veya kısmen taranmış PDF | `convert --ocr` ile deneyin. Özellikle tarihleri ve tutarları sayfa görüntüsünden kontrol edin |
| OCR'dan geçmiş tarama (sayfa resimdir ama metni seçilebilir) | `probe` `UYGUN DEĞİL` der. Yine de dönüştürebilirsiniz, ama doğrulama OCR'ın harfleri doğru okuyup okumadığını göremez; birkaç sayfayı görüntüyle karşılaştırın |
| Metin katmanlı, çizgili tablolar | `convert --tables` ile normal ve birleşik hücreleri aktarın. OCR gerekmez |
| Taranmış, çizgili tablolar | `convert --ocr --tables` ile aynı sayfadaki tabloları ayrı aktarın. Tek bir liste birkaç sayfaya yayılıyorsa `--ocr --join-tables` kullanın |
| Çizgisiz tablolar veya iki, üç sütunlu PDF | `convert --advanced` ile deneyin. Metin sırasını ve hücreleri PDF ile karşılaştırın. Sonuç uygun değilse [PyMuPDF4LLM](https://pypi.org/project/pymupdf4llm/) da denenebilir |
| Hafif eğik veya soluk tarama | `convert --ocr --enhance-scans` ile deneyin. Tablo varsa `--tables` ekleyin |
| Parolayla açılan PDF | Açılmaz; parolasız kopya gerekir |

`probe` belgeyi inceler ve şunları yazar: başlık sandığı yazı stilleri (`16b` = 16 punto kalın) ile önerdiği düzeyler, atacağı üst ve altbilgiler, uyarılar ve `UYGUN` ya da `UYGUN DEĞİL` sonucu. Başlıkları doğrulayan bir adım olmadığından bu listeye dönüştürmeden önce bakın. Sonuç `UYGUN DEĞİL` ise uyarının başındaki büyük harfli sözcüğü [SKILL.md](SKILL.md) dosyasının 2. adımındaki tabloda bulun; ne yapılacağı orada yazar.

## Kurulum

### Dönüştürücü

Depoyu indirmek için [git](https://git-scm.com/downloads), aracı çalıştırmak için şu ikisi gerekir:

- **[uv](https://docs.astral.sh/uv/getting-started/installation/)** betiği çalıştırır; Python'u (3.10 ya da üstü) ve gereken üç paketi (`pypdfium2`, `Pillow`, `XlsxWriter`) kendisi kurar.
- **Poppler**'ın `pdftotext` komutu bağımsız doğrulamayı yapar. Yoksa `verify` dönüştürmeyi yapan motorla karşılaştırır; bu bağımsız bir denetim olmadığından sonuç en çok `KABUL EDİLEBİLİR` olur.

macOS ([Homebrew](https://brew.sh) ile):

```bash
brew install uv poppler
```

Debian ve Ubuntu:

```bash
sudo apt install git curl poppler-utils && curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows ([Scoop](https://scoop.sh) ile):

```bash
scoop install git uv poppler
```

Kurulumdan sonra yeni bir terminal açın; açık olan terminal `uv` komutunu bulamayabilir. Ardından [hızlı başlangıcı](#hızlı-başlangıç) izleyin. Aracı güncellemek için depo klasöründe `git pull` yeterlidir.

### İsteğe bağlı OCR kurulumu

Tarama okuyacaksanız [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) ve belgenin dil paketini kurun. Örneğin Ubuntu veya Debian'da `sudo apt install tesseract-ocr tesseract-ocr-tur`, macOS'ta Homebrew ile `brew install tesseract tesseract-lang` kullanabilirsiniz. Windows'ta Tesseract'ı `PATH`'e ekleyin ve dil verilerinde `tur.traineddata` bulunduğundan emin olun.

`tesseract --list-langs` çıktısında Türkçe için `tur` görünmelidir. Betik dil paketi indirmez. Sayfa görüntüsünü bellekte Tesseract'a verir.

### Yalnız metin çıkarma motoru: `pdfmotor`

Kendi Python programınızda PDF'ten konumlu ve stilli metin okumak için:

```bash
pip install pdfmotor
```

**`pdfmotor` paketi yalnız metin çıkarma motorunu içerir.** Markdown dönüştürücü, `verify` ve komut satırı aracı bu pakette yoktur; onlar için depoyu indirin. İşlevleri ve sınırları [PAKET.md](PAKET.md) dosyasındadır.

### Claude Code ile (isteğe bağlı)

Aynı depo bir Claude Code skill'idir. Skill klasörüne indirdikten sonra "şu PDF'i Markdown'a çevir" demek yeterlidir; Claude aynı komutları çalıştırır, farkları ve çıktıdan birkaç kesiti okur. **Bu yolda belgenin okunan bölümleri Anthropic'in sunucularına gider;** belgenin bilgisayarınızda kalması gerekiyorsa komutları kendiniz çalıştırın.

```bash
git clone https://github.com/hasanimer/pdfmotor-md "$HOME/.claude/skills/pdfmotor-md"
```

## Kullanım

`convert`, verdiğiniz klasöre `belge.md` ve `belge.rapor.json` dosyalarını yazar. Raporu Markdown'ın yanında tutun. `verify`, sayfa aralığını ve atılan satırları kullanmadan önce PDF'in içerik özetini (SHA-256) rapordakiyle karşılaştırır. Dosyanın adı değişebilir. PDF'in içeriği değişmişse, rapor bozuksa veya eski sürümde üretilmiş ve özet içermiyorsa yeni bir klasöre tekrar dönüştürün.

**Yeniden dönüştürürken** aynı adlı farklı PDF'ler için ayrı klasörler kullanın. `convert` ana Markdown, içindekiler ve bölüm dosyalarını değiştirmeden önce içeriklerini önceki raporla karşılaştırır. Elle düzenlenmiş dosyanın üzerine yazmaz. Başka bir PDF'in raporunu, bozuk bir raporu veya hangi belgeye ait olduğu belirsiz bölümleri değiştirmez. Çakışma bildirirse boş bir klasör seçin.

Önceki raporda ana dosyanın veya içindekilerin özeti yoksa araç bu dosyaları yalnızca aynı içeriği yeniden üretebildiğinde yeniler. Dosyaların taşınması sırasında hata olursa eski çıktıları geri yüklemeyi dener. Geri yükleme de engellenirse hata mesajındaki yedek yollarını kontrol edin.

Sık gereken seçenekler:

| Seçenek | Ne yapar |
|---|---|
| `--ocr` | Tarama olarak algılanan sayfaları Türkçe okur |
| `--ocr-lang tur+eng` | `--ocr` ile Türkçe ve İngilizceyi birlikte kullanır. İki dil paketi de kurulu olmalı |
| `--tables` | Çizgili tabloları ve dikdörtgen birleşik hücreleri aktarır. Taranmış sayfalar için `--ocr` da ekleyin |
| `--join-tables` | `--tables` seçeneğini açar. Ardışık sayfalarda aynı başlıkla devam eden tabloları birleştirir ve birleşik hücreleri korur. Taramalar için `--ocr` ekleyin |
| `--ocr-check-numbers` | `--ocr --tables` veya `--ocr --join-tables` ile rakam içeren hücreleri yeniden okur ve farkları raporlar |
| `--advanced` | Sütun sırası, çizgisiz tablo, tarama düzeltme, sayı düzeltme ve Excel/CSV çıktısını birlikte açar. Ayrıntılar [aşağıda](#beş-gelişmiş-özellik) |
| `--split-level 2` | 1. ve 2. düzey başlıkları ayrı dosyalara da böler: `00-icindekiler.md` ve `bolumler/`. `belge.md` bütün olarak yine yazılır; `verify` yalnız onu denetler |
| `--start-page 5 --end-page 90` | Yalnız o sayfaları dönüştürür (kapağı atlamak gibi) |
| `--headings "16b=1,13b=2,22b=0"` | Yanlış seçilen başlık düzeyini düzeltir: 16 punto kalın 1. düzey, 13 punto kalın 2. düzey, 22 punto kalın başlık değil |
| `--keep 'regex'` / `--drop 'regex'` | Üstbilgi sanılan satırı korur / yakalanmamış üstbilgiyi atar. `regex`, aranan kalıptır (`'^MADDE '` gibi) |
| `--page-markers` | Her sayfanın başladığı yere `<!-- s. 12 -->` işareti koyar; sayfaya atıf yapacaklar için |
| `--dehyphenate` | Satır sonunda heceden bölünmüş sözcükleri birleştirir (`dava-` / `lının`). Satır sonuna denk gelen gerçek tireyi de siler (`tehir-i` → `tehiri`); `verify` bunu fark saymaz |
| `--para-mode gap` | Paragraflar yanlış bölünüyor ya da birleşiyorsa başka yöntem dener (`space`, `margin`, `gap`) |

Başlık ve üstbilgi seçeneklerini önce `probe` ile deneyebilirsiniz. Tümü: `probe --help`, `convert --help`, `verify --help`.

`verify` başka bir aracın ürettiği Markdown'ı da PDF'iyle karşılaştırır. O zaman atılan üstbilgiler ve yeniden biçimlenen tablolar da fark sayılır, sonuç çoğu kez `BAŞARISIZ` ya da `SIRA FARKI` çıkar; sonuca değil fark listesine bakın.

### Beş gelişmiş özellik

`--advanced` aşağıdaki beş özelliği tek seferde açar. Devam eden tabloları birleştirir ve sayfa işaretlerini de ekler. Taranmış sayfa varsa [Tesseract](#isteğe-bağlı-ocr-kurulumu) gerekir.

```bash
uv run scripts/pdf2md.py convert belge.pdf belge-md --advanced
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

Her özelliği ayrı da kullanabilirsiniz. Hiçbirini seçmezseniz çıktı değişmez.

| Seçenek | Ne yapar | Kendiliğinden açtığı seçenekler |
|---|---|---|
| `--ocr-fix-numbers` | Adet sütunundaki belirli OCR hatalarını düzeltir | `--ocr`, `--tables`, `--ocr-check-numbers` |
| `--borderless-tables` | Çizgisiz veya yatay çizgili, hizalı tabloları bulur | `--tables` |
| `--enhance-scans` | Hafif eğik ve soluk taramaları okumadan önce düzeltir | `--ocr` |
| `--columns` | İki veya üç sütunlu metni sütun sütun okur | |
| `--export-tables csv`, `xlsx` veya `both` | Tabloları CSV, Excel veya iki biçimde yazar | `--tables` |

**Sayı düzeltme.** Yalnız eğik çizgi gibi okunan 7 rakamı için çalışır. Örneğin adet sütunundaki `13/2`, ek okumalar aynı sayıyı verirse `1372` olur. Sütun başlığı “Adet”, “Miktar”, “Tane”, “Qty”, “Quantity”, “Count” veya “Units” olmalı. Sayı 4 ile 12 basamak arasında olmalı ve aynı sütunda aynı uzunlukta en az üç güvenilir sayı bulunmalı. Tarihler, tutarlar, kodlar ve birleşik hücreli sütunlar değişmez. İlk okuma raporda kalır. Sayfa başına 64 okuma ve 10 saniye sınırı bu kontrolleri de kapsar.

**Çizgisiz tablolar.** Başlık satırı ve en az iki veri satırı gerekir. Değerler sütunlarda hizalanmalı, en az bir sütun yalnız sayı içermeli. Uzun açıklamalı hücreler, iki satıra yayılan başlıklar ve sayısız listeler düz metin olarak kalır. Seçilebilir metinde tamamlanamayan bir çizim veya yan yazılmış metin varsa o sayfada çizgisiz tablo aranmaz. Yan yana iki metin sütunundan birinin içinde kalan çizgisiz tablo da algılanmaz.

**Yatay çizgili tablolar.** Metni seçilebilen makalelerde `--borderless-tables` veya `--advanced` kullanın. Üst kenarı, başlığın altını ve alt kenarı işaretleyen aynı genişlikte en az üç yatay çizgi gerekir. Tablonun yanındaki paragraf hücrelere katılmaz. Aynı sütunlara hizalanan ikinci başlık satırı ayrı satır olarak korunur.

**Ortak başlıklar ve dar sayı sütunları.** Örneğin iki deneyin her birinde “Alt” ve “Üst” ölçümleri varsa, her deney adı kendi iki sütununun üstünde kalır. Bu düzeni belirlemek için en az iki tam veri satırı ve her birinde en az iki sayı olan en az iki ölçüm sütunu gerekir. Dönüştürücü, sayıları ancak PDF'teki harf aralıkları ve diğer satırların konumları sütun ayrımını doğrularsa ayırır. Üç satıra kadar başlık ve yatay çizginin hemen altındaki grup adları desteklenir. Ortak başlığın kapsamı belirsizse tablo düz metin kalabilir.

Ortak başlık Markdown içinde HTML `colspan` ile yazılır. Excel'de başlık hücreleri birleştirilir. CSV'de başlık ilk hücreye yazılır, kapsadığı diğer hücreler boş kalır. Hesap yaparken başlık ve grup satırlarını veri aralığından çıkarın.

En az iki veri satırı ve en az bir sayısal sütun gerekir. Boş hücreler ve eksik değer yerine yazılmış kısa çizgiler korunur. Çizgi metni kesiyorsa, sütunlar çakışıyorsa veya sayfada döndürülmüş metin varsa bu yöntem uygulanmaz. Bu tablolar sayfa sınırında birleştirilmez. Taramalar için mevcut OCR kuralları geçerlidir.

**Tarama düzeltme.** Sayfa görüntüsünü bellekte 5 dereceye kadar çevirir ve soluk yazının kontrastını artırır. PDF dosyasını değiştirmez. Bulanık yazıyı, kıvrılmış sayfayı ve yan duran taramayı düzeltmez.

**Sütun sırası.** Sayfanın tamamına yayılan başlıklar ve tablolar yerinde kalır. Aralarındaki sütunlar soldan sağa okunur. Tek sütuna sığan çizgili tablo o sütunun metniyle birlikte yazılır. Dört veya daha çok sütunlu, çok kısa veya belirsiz bölümler özgün sırada kalır. Bir sütunda küçük etiketlerin hemen altında numaralı bir şekil açıklaması, diğerinde yeterince uzun bir paragraf varsa etiketler ve açıklama kendi sütununda okunur. Araç Türkçe ve İngilizce açıklamaları (örneğin “Şekil 2” veya “Fig. 3”) arar.

Çizim alanında aynı harfe bitişik en az üç alt indis varsa araç bunları harfleriyle birlikte yazabilir. Örneğin iki ayrı satıra dağılmış etiketler `E0 E1 E2` olarak okunabilir. Bu işlem şeklin anlamını veya formülün yapısını çözmez. Şekil açıklamalarını, alt indisleri ve dipnotları PDF ile karşılaştırın. `--columns` tek başına çizgili bir tablonun sınırlarını gözetir. Hücreleri çıkarmak için `--tables` seçeneğini de kullanın veya `--advanced` seçin.

**Grafik etiketleri.** `--columns` ve `--advanced`, numaralı açıklamanın üstünde çizim sınırları ve düzenli aralıklarla dizilmiş sayılar arar. Yatay eksende en az dört, dikey eksende en az üç değer, ayrıca yatay eksen başlığı ve seri yazısı gerekir. Önce yatay eksen soldan sağa, sonra dikey eksen aşağıdan yukarıya okunur. Eksen başlığı ve seri adları ayrı paragraflarda kalır. Üst üste grafikler ayrı işlenebilir. Yan yana iki veya üç akış şemasında başlıklar ortalanmışsa, başlangıç etiketi aynıysa ve kısa adımlar tekrarlanıyorsa her akış yukarıdan aşağıya okunur. Araç eğrilerden veri noktası hesaplamaz. Döndürülmüş eksen adları atlanabilir.

**Ayrı aksanlar.** Bu depodaki motor, yatay metinde aynı yazı tipi ve boyutuyla tek bir sesli harfin ortasına ayrıca basılan `¨` veya `´` işaretini harfle birleştirebilir. Örneğin `Muller` ve ayrı basılan iki nokta `Müller` olur. Bu işlem sözcük tahmini yapmaz. Birden fazla aday varsa işaret ayrı kalır. Noktasız `ı` korunur.

**Excel ve CSV.** Her tablo `belge-tablo-001.csv` gibi ayrı bir dosyaya, Excel'de `belge.xlsx` içinde ayrı bir sayfaya yazılır. Hücreler metin biçimindedir. Böylece `0012` veya `1.250,00` gibi değerler değişmez, ancak Excel'de toplama yapmak için sayıya çevirmeniz gerekir. Birleşik hücreler Excel'de korunur, CSV'de değer sol üst hücrededir. `--ocr-check-numbers` veya `--ocr-fix-numbers` açıksa iki okuması farklı olan, okunamayan veya atlanan sayı hücreleri Excel'de sarı görünür ve not içerir. CSV'de formül gibi başlayan metnin önüne `'` konur. `-125` gibi sayılara dokunulmaz.

| Rapordaki alan | Anlamı |
|---|---|
| `column_order` | Sütun sırası değişen sayfalar ve sütun sayıları |
| `chart_pages` | Eksenleri veya yan yana akışları ayrılan sayfalar. Değerleri, seri adlarını ve akış sırasını PDF ile karşılaştırın |
| `scan_enhancements` | OCR ile okunan sayfalara uygulanan dönüş açısı ve kontrast işlemi |
| `borderless_table_pages` | Çizgisiz tablo bulunan sayfalar |
| `horizontal_table_pages` | Yatay çizgilerden tablo çıkarılan sayfalar. Tablo bulunmadığında bu alan yazılmaz |
| `ocr_number_checks[].corrected` | Düzeltilen sayı. `first` ve `second` özgün okumaları gösterir. `support`, düzeltmeyi hangi okumanın desteklediğini belirtir |
| `table_exports`, `export_sha256` | Dışa aktarılan tabloların kaynak sayfaları, boyutları, dosyaları ve içerik özetleri |

`verify` CSV ve Excel dosyalarının dönüştürmeden sonra değişip değişmediğini de denetler. Dosyaları düzenleyecekseniz önce kopyalarını başka bir klasöre alın.

### Taranmış sayfalar ve çizgili tablolar

Türkçe bir belgede taranmış veya metin katmanlı tabloları şu komutlarla dönüştürüp denetleyebilirsiniz.

```bash
uv run scripts/pdf2md.py convert belge.pdf belge-md --ocr --tables --page-markers
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

**Taramalar.** `--ocr` yalnız seçilen aralıktaki tarama adaylarını okur. Normal metni ve mevcut OCR katmanını korur. Tek tük görünmez harf içeren taramaları yeniden okuyabilir. Yeni metni `<!-- OCR s. 2 -->` ve `<!-- /OCR -->` arasında satır satır yazar. Sayfadaki damga gibi kısa metinleri de korur. Birebir aynı satırı iki kez yazmaz, farklı okunan bir damga tekrarlanabilir. Boş sonuçları sayfa numarasıyla bildirir. Tesseract veya dil paketi eksikse ya da sayfanın ilk okuması hata verirse çıktı yazmaz.

`verify` rapordaki sayfa ve içerik özetiyle OCR bloklarının değişip değişmediğini kontrol eder. Harflerin doğru tanındığını bu şekilde doğrulayamaz. Karma belgede yalnız PDF'in kendi metin katmanını karşılaştırır ve OCR kullanılan çıktıya `TAM EŞLEŞME` vermez. Karşılaştırılabilir metin kalmadıysa `GÖRSEL KONTROL GEREKLİ` yazar ve 1 koduyla çıkar. Rapordaki `ocr_pages` mevcut görünmez katmanı, `ocr_blocks` ise dönüştürme sırasında okunan OCR bloklarını belirtir. Bir blok birden fazla sayfayı kapsayabilir.

**Tablolar.** `--tables` en az iki satır ve iki sütundan oluşan çizgili tabloları işler. İlk satırı başlık yapar, boş hücreleri korur ve bir hücrenin içindeki satırları boşlukla birleştirir. Normal Markdown tablolarında hücre içindeki `|` işaretini `\|` olarak yazar. Birleşik hücre içeren tablo için HTML kullanır.

**Seçilebilir metinli tablolar.** Çizgiler PDF'te yatay ve dikey çizim nesneleriyse aşağıdaki komutlar yeterlidir. Aynı sayfadaki tablolar yukarıdan aşağıya aktarılır. Üst kenarları en fazla 3 punto farklı olan tablolar aynı hizada kabul edilir ve soldan sağa okunur. Soldaki tablonun tüm satırları biter, ardından sağdaki tablo başlar.

```bash
uv run scripts/pdf2md.py convert belge.pdf belge-md --tables
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

Aynı kenarın bitişik parçaları tek çizgi sayılır. Kesik veya yarım kalan çizgiler, açık çerçeveler, iç içe tablolar ve hücre sınırını aşan yazılar belirsizlik yaratır. Bu durumda ilgili tablo düz metne dönebilir. Bir çizgi yarım kaldığında yanındaki sağlam tablo yine aktarılabilir. Tek bir yazı parçası iki tabloyu birden kesiyorsa her ikisi de düz metinde kalır. Her tablo için birleşimlerden önce en fazla 10.000 hücre işlenir.

Yan yana tablolarda `--drop` ve `--keep` her tablonun kendi satırlarına uygulanır. Örneğin `--drop 'Kira'` solda eşleşen satırı kaldırır. Sağda aynı yükseklikte duran satırda bu sözcük yoksa o satır ve sağ tablonun biçimi korunur. Tablonun yanındaki bir sayı sayfa numarası gibi görünse de otomatik olarak silinmez.

**Birkaç sayfaya yayılan tablolar.** Aynı liste birden fazla sayfada devam ediyorsa `--join-tables` kullanın. Başlık bir kez yazılır. Aynı veriyi taşıyan satırlar ve boş hücreler korunur. Yalnız `--tables` kullanırsanız her sayfanın tablosu ayrı kalır.

```bash
uv run scripts/pdf2md.py convert belge.pdf belge-md --join-tables --page-markers
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

Birleştirme yalnız seçtiğiniz aralıktaki ardışık sayfalarda uygulanır. Her sayfada tek bir çizgili tablo bulunmalıdır. Seçilebilir metin ile taramadan okunan hücreler aynı tabloda birleştirilmez.

- İlk tablo sayfanın alt %15'inde bitmeli, sonraki tablo sayfanın üst %15'inde başlamalıdır. Arada bir bölüm başlığı veya başka metin kalırsa tablolar ayrılır.
- İlk satırın metni ve hücrelerin kapsadığı sütunlar aynı olmalı. Seçilebilir metinde yazı biçimi de eşleşmeli. En az iki ayrı başlık hücresinde harf bulunmalı. Başlıktan veri satırına uzanan bir hücre varsa tablolar ayrı kalır.
- Sayfa boyutları ve her sütun sınırının yatay konumu ilk sayfaya göre en fazla 2 punto değişebilir. Veri satırlarındaki birleşimler sayfadan sayfaya farklı olabilir.
- Başlık satırını `--keep` ile korursanız her sayfada kalır. Son satırı kapsayan bir hücrede tek başına “Toplam”, “Genel toplam”, “Total” veya “Grand total” yazıyorsa bu tablonun sonuna yeni sayfa eklenmez.

Örneğin üç sayfalık bir listede yalnız ikinci sayfada bir depo adı dört satırı kapsıyorsa, üç sayfa tek HTML tablosu olarak yazılır. Depo adı dört satırlık yerini korur. HTML tablosunda başlık dahil satır sayısı ile sütun sayısının çarpımı 10.000'i aşacaksa sonraki sayfa yeni bir tablo başlatır. Hiçbir sayfada birleşik hücre yoksa normal Markdown tablosu kullanılır.

`--page-markers` ile devam sayfasının işareti ilk veri satırının ilk hücresine girer. Örneğin `<!-- s. 2 -->` Markdown kaynağında görünür ve tabloyu bölmez. `verify` her sayfayı karşılaştırırken ortak başlığı geçici olarak o sayfanın satırlarına ekler ve sayfadaki tablonun içerik özetini kontrol eder.

**Taranmış bir listeyi birleştirmek için** `--ocr` ekleyin. Aşağıdaki komut rakamları ikinci kez okur ve sayfa geçişlerini işaretler.

```bash
uv run scripts/pdf2md.py convert tarama.pdf tarama-md --ocr --join-tables --page-markers --ocr-check-numbers
uv run scripts/pdf2md.py verify tarama-md/tarama.md tarama.pdf
```

- Taranmış sayfada tablo dışında metin veya ikinci bir tablo varsa o sayfa ayrı kalır. Bu kontrol, satır filtreleri uygulanmadan önceki metni de dikkate alır.
- Başlıktaki bir sözcüğün OCR güven puanı 80'in altındaysa tablolar ayrı kalır. Sayı kontrolü açıksa başlıktaki rakamlı hücreler iki okumada da eşleşmelidir. Veri satırlarındaki okuma farkları rapora yazılır ve ilk okuma korunur.
- Örneğin `<!-- OCR s. 2–4 -->` ile başlayan blok üç sayfayı kapsar. Üçüncü sayfada bir hücre için verilen “satır 2” uyarısı, PDF'in üçüncü sayfasındaki başlığın hemen altını gösterir. `verify` her parçanın bütünlüğünü kontrol eder. Yalnız görüntü içeren PDF'lerde yine `GÖRSEL KONTROL GEREKLİ` sonucunu verir.

**Sayfa geçişlerini PDF'ten denetleyin.** Başlıkları ve sütunları aynı olan iki bağımsız liste de bu koşulları sağlayabilir. Listeleri ayrı tutmak için seçilebilir metinde `--tables`, taramalarda `--ocr --tables` kullanın.

**Taranmış tablolar.** `--ocr --tables` bir sayfadaki ayrı tabloları yukarıdan aşağıya, aynı hizadakileri soldan sağa aktarır. Her tabloyu ayrı bir blok olarak yazar. Aradaki açıklamaları ve başlıkları korur. Yatay ve dikey çizgilerin koyu ve kesintisiz olması gerekir.

**Birleşik hücreler.** Hem seçilebilir metinde hem taramalarda, bir hücre birden çok satırı veya sütunu kaplıyorsa dönüştürücü o tabloyu Markdown dosyasına HTML olarak yazar. `rowspan` satır sayısını, `colspan` sütun sayısını belirtir. Örneğin üç sütuna yayılan başlık `<th colspan="3">Ofis malzemeleri</th>` olarak bir kez yazılır. Birleşimleri görmek için HTML gösterebilen bir Markdown okuyucu kullanın. Diğer tablolar normal Markdown biçiminde kalır.

**Sınırlar.** Birleşimler dikdörtgen olmalı. Tamamen silinmiş bir çizgi birleşim gibi görünebilir. Dikey birleşimin metni sol üst hücreye taşındığı için `verify` bazen `SIRA FARKI` bildirir. Orijinal sayfadaki sırayı denetleyin. `--drop` gibi bir filtre tablodan satır çıkarırsa yalnız o tablo düz metne döner. Eğik, silik, çizgisiz veya çok küçük tablolar algılanmayabilir. Bunlar için `--enhance-scans` ve `--borderless-tables` seçeneklerini deneyin.

Taramalarda bir sözcük çizgiyi keserse, boş görünen hücrede belirgin iz varsa veya sınırlar belirsizse betik sayfayı düz OCR metnine çevirir ve uyarır. Her tarama sayfasında en fazla 64 tablo ve birleşimlerden önce toplam 10.000 hücre işlenir.

**Sayıları ikinci kez okutmak için** dönüştürme komutuna `--ocr-check-numbers` ekleyin.

```bash
uv run scripts/pdf2md.py convert belge.pdf belge-md --ocr --tables --ocr-check-numbers
```

Betik ilk okumada en az bir rakam bulunan hücrelerin görüntüsünü yerel Tesseract ile yeniden okur. Birim ve noktalama işaretleri dahil tüm hücre metnini karşılaştırır. Art arda gelen boşlukları tek boşluk sayar. Örneğin ilk okuma `3900`, ikinci okuma `3500` ise Markdown'da `3900` kalır. `--ocr-fix-numbers` da bu farkı kendiliğinden düzeltmez. İki değer de rapora girer. Hangisinin doğru olduğunu PDF görüntüsünden kontrol edin.

Ek işlem bütün tablolardaki düşük güvenli hücrelere öncelik verir. Birleşik hücreyi tek parça olarak okur. Aynı sayfadaki tablolar için toplam 64 hücre ve 10 saniye sınırı vardır. Tek hücreye en fazla 3 saniye ayırır. İlk okumada hiç rakam bulunmayan hücreler ve düz metne dönen tablolar kontrol edilmez. `verify` rapordaki uyarıları tekrar gösterir. Yeni bir OCR okuması yapmaz.

**Neleri kontrol etmeli?** Özellikle boş hücreleri, tarihleri ve tutarları sayfa görüntüsüyle karşılaştırın. `verify` metin katmanındaki tabloyu PDF ile karşılaştırır. Hücreler sonradan kaydırılırsa içerik aynı kalsa bile `BAŞARISIZ` sonucu verebilir. Taranmış tablo OCR bloğunun parçasıdır. Değiştirilen blok doğrulamayı durdurur. İlk tanıma sırasındaki bir rakam hatasını bu kontrol yakalayamaz.

| Rapordaki alan | Anlamı |
|---|---|
| `counts.tables` | Çıktıdaki toplam tablo sayısı. Birkaç sayfadan birleştirilen her tablo bir kez sayılır |
| `counts.joined_tables` | `--join-tables` kullanıldığında birden fazla sayfadan oluşturulan tablo sayısı |
| `tables[].parts` ve `ocr_blocks[].parts` | Birleştirilen tabloların kaynak sayfaları. Her parçada sayfa numarası (`page`), başlık hariç satır sayısı (`data_rows`) ve başlık dahil, sayfa işareti olmadan hesaplanan içerik özeti (`sha256`) bulunur. Çıktı HTML ise her parçanın özeti de HTML biçiminden alınır. OCR bloğunu çevreleyen yorumlar parça özetine dahil edilmez |
| `tables` | PDF'in metin katmanından gelen tabloların sayfaları ve içerik özetleri. Birleşik hücreli tablolarda ayrıca `rows`, `columns` ve `merged_cells` bulunur. Konumlar çıktıdaki tablonun başlığından itibaren 1'den sayılır. Devam sayfasında satır numarası sıfırlanmaz |
| `ocr_blocks` | Çıktıdaki her OCR bloğunun ilk sayfası ve içerik özeti. Birleştirilen HTML tablolarında `rows`, `columns` ve `merged_cells` çıktıdaki tek tablonun boyutlarını ve konumlarını verir |
| `ocr_table_pages` | Devam sayfaları dahil taranmış görüntüden tablo çıkarılan bütün sayfalar |
| `ocr_tables` | Birleştirmeden önce her kaynak tablonun sayfası, sayfadaki sıra numarası (`table`), boyutları (`rows`, `columns`) ve birleşik hücreleri (`merged_cells`). Birleşimde sol üst hücrenin konumu, `rowspan` ve `colspan` verilir |
| `ocr_low_confidence_cells` | En az bir sözcük için Tesseract güven puanı 80'in altında olan hücreler. Sayfa, satır ve sütun 1'den başlar. Başlık ilk satırdır. Yüksek puan da doğruluk garantisi vermez |
| `ocr_number_checks` | Yalnızca `--ocr-check-numbers` ile yazılır. Her kayıtta sayfa, satır, sütun ve `status` bulunur. `different` iki okumanın farklı olduğunu gösterir ve her iki metni de içerir (`first`, `second`). `match` iki okumanın aynı olduğunu, `unreadable` ikinci okumanın başarısız olduğunu, `skipped` sınıra ulaşıldığını belirtir. İki okuma da aynı hatayı yapabilir |
| `table_fallback_pages` | En az bir tablo adayının düz metin olarak işlendiği sayfalar |

Bir sayfada birden fazla tablo aktarılmışsa `ocr_low_confidence_cells` ve `ocr_number_checks` kayıtlarında `table` da bulunur. Numaralar her sayfada 1'den başlar ve çıktıdaki tablo sırasını izler. Birleşik hücre için sol üst köşenin satır ve sütununa bakın. Tabloları birleştirdiğinizde bile OCR uyarılarında ve sayı kontrollerinde satırlar her kaynak sayfanın başlığından itibaren sayılır.

`--raw-text` ile `--tables`, `--join-tables` veya `--ocr` birlikte kullanılamaz.

## Nasıl çalışır

```mermaid
flowchart TD
    PDF[PDF] --> M["pdfmotor (PDFium)"]
    PDF --> P["pdftotext (Poppler)"]
    M --> C["convert: başlık, paragraf, üstbilgi"]
    M --> T["--tables ile çizgili tablolar"]
    T --> C
    PDF --> O["--ocr ile yerel Tesseract"]
    O --> T
    O --> C
    C --> MD[Markdown]
    MD --> V["verify: karakter karakter karşılaştırma"]
    P --> V
    V --> R[Sayfa bazlı fark raporu]
```

**Dönüştürme.** Yazı tipi boyutundan ve kalınlığından başlık düzeyi çıkarır; düzeyi yer imleriyle, ondalık numaralarla (`2.1.3`) ve kanun düzeniyle (kitap, kısım, bölüm) düzeltir. Kırılmış satırları paragrafa toplar; yinelenen üst ve altbilgileri, sayfa numaralarını ve içindekiler satırlarını atar.

**Motor.** `pdfmotor.py`, PDFium'un üstünde harfleri satır parçalarına toplar, puntoyu, kalını ve italiği belirler. PDFium'un bıraktığı eksikleri giderir: gömülü olmayan yazı tiplerinde sessizce kaybolan `İ`, `ş`, `ğ` harfleri, satır sonu tiresi ile yumuşak tire ayrımı, satır sonu boşluğu. Doldurulmuş form alanlarını ve sayfaya yazılmış notları da okur.

**Hız.** 1104 sayfalık bir karar derlemesini 4 çekirdekli makinede yaklaşık 6 saniyede dönüştürür, 10 saniyede doğrular.

## Bilinen sınırlar

**Dönüştürmede**

- OCR özel olarak açılır. Metinli sayfalardaki tek tek resimleri okumaz. Düşük çözünürlük, eğik sayfa ve el yazısı hatalara yol açabilir. `--enhance-scans` yalnız hafif eğimi ve zayıf kontrastı düzeltir.
- Başlıkları, düzeylerini ve paragraf sınırlarını yazı tipinden ve konumdan tahmin eder; yanılabilir. Başlıkları gövdeyle aynı yazı stilinde olan belgede hiç başlık çıkmayabilir; o zaman `convert` `Başlıklar    : yok` yazar. Uzun bir başlığın hemen altındaki numarasız ikinci başlık ona yapışabilir.
- Tablo seçeneklerinden biri kullanılmadıkça tablolar düz metne dönüşür. Görseller aktarılmaz.
- Formül ağırlıklı tablolar ve hangi sütunları kapsadığı belirsiz başlıklar düz metin kalabilir. `--columns` ile sütunlar ayrılsa da şekil ve tablo yazıları metnin arasına girebilir.
- Yan yazılmış metin aktarılmaz. `probe` sayfasıyla bildirir; `verify` atılan satırlar arasında gösterir, ancak uzunsa ayrıca uyarır.
- Arapça ve İbranice alıntıların harfleri ters ya da karışık sırada çıkabilir; bunları PDF'ten denetleyin.
- Dipnotlar sayfadaki yerlerinde kalır. Sayfa sonunda bölünen cümlenin iki yarısı arasına dipnot girebilir. Dipnot işaretleri `<sup>` olur. Yalnızca yazı konumuyla oluşturulan üst ve alt simgeler düz metne katılabilir. Metinde ayrı karakter olarak bulunan `²` veya `₂` gibi rakamları `verify` ayırt eder ve örneğin `10²` yerine `102` yazıldığında uyarır.
- Bölüm başındaki birkaç satır boyundaki ilk harf yanlış satıra düşebilir.
- PDF'te kapatılmış, ekranda görünmeyen katmanlardaki metin (taslak notu gibi) de aktarılır. `verify` onu `FAZLA` diye gösterir; `--drop` ile atabilirsiniz.

**Doğrulamada**

- Düzenlenmemiş çıktıda grafiklerin sırası farklıysa `verify` Poppler sözcük kutularıyla tekrar dener. Bu denemede tüm belge eksiksiz eşleşmelidir. Çok sütunlu sayfanın başındaki şekil için ayrıca `pdftotext -layout` sırasını sınayabilir. Numaralı açıklamaya kadar iki okumanın sözcükleri ve tekrar sayıları aynı olmalı, sayfanın tamamı yeni sırayla eşleşmelidir. Kullanılan şekil sırası uyarıda belirtilir. Bu kontroller grafiklerin anlamını doğrulamaz.
- Özgün Markdown dosyasında yalnız tablo sayfalarının okuma sırası farklıysa ve sayılar uyuşuyorsa `verify` sayfa düzenini de `pdftotext -layout` ile denetler. Bu yöntem yan yana tabloları tek satır gibi okuyabilir. O durumda `verify`, Poppler'ın verdiği sözcük konumlarını (`-raw -bbox`) PDF'ten yeniden çıkardığı tablo sınırlarıyla karşılaştırır. Ek kontrol için sözcükler ham okumayla aynı olmalı, her sayfanın karakterleri korunmalı ve son metin Markdown ile aynı sırada eksiksiz eşleşmelidir. Markdown değiştiyse ek kontrol yapılmaz.
- Başlıkların, paragrafların ve bilerek atılan satırların doğru seçilip seçilmediğini ölçmez; görsellerin içindeki yazıyı görmez.
- OCR katmanlı taramalarda OCR hatasını göremez.
- `verify` iki rakam arasındaki `∙` ve `•` işaretlerini korur. Örneğin `12∙500` ile `12500` farklıdır. Markdown'ı elle düzenlerken çarpma yıldızını `\*` yazın. Aynı satırdaki iki yıldız italik biçimlendirme olarak okunabilir.
- Kısa formlarda doğru çıktıya `BAŞARISIZ` diyebilir: `pdftotext`, alanın yazı tipinde bulunmayan `İ`, `ğ`, `ı` harflerini atlar.

## Geliştirme

- `scripts/pdf2md.py`: `probe`, `convert` ve `verify` komutları
- `scripts/pdfmotor.py`: metin çıkarma motoru; `pyproject.toml` onu `pdfmotor` adıyla paketler
- `scripts/karsilastir.py`: `verify`ın karşılaştırması
- `scripts/yerel_ocr.py` sayfaları bellekte Tesseract'a iletir
- `scripts/tarama_izgara.py` taranmış sayfadaki tablo çizgilerini bulur
- `scripts/tarama_duzelt.py` taramanın eğimini ve kontrastını düzeltir
- `scripts/sayi_ocr.py` adet sütunundaki OCR hatalarını ek okumalarla düzeltir
- `scripts/cizgisiz.py` hizalı değerlerden çizgisiz veya yatay çizgili tablo çıkarır
- `scripts/sutunlar.py` metin sütunlarını sıralar
- `scripts/tablo_disa_aktar.py` Excel ve CSV dosyalarını hazırlar
- `SKILL.md`: Claude Code'un izlediği adımlar
- `tests/`: örnek PDF'lerini kendisi üreten testler

```bash
uv run tests/test_pdf2md.py
```

```bash
uv run tests/test_motor.py
```

GitHub'da dönüştürücü eski ve yeni Poppler'la Ubuntu'da, motor paketi Linux, macOS ve Windows'ta sınanır. Gerçek OCR testleri için Tesseract ve `tur` gerekir. Eksikse bu testler atlanır. Testler örnek PDF'leri PyMuPDF (AGPL-3.0) ile çizer. Araç çalışırken onu kurmaz ve kullanmaz.

Yanlış çıkan bir belgeyi [sorun kaydı](https://github.com/hasanimer/pdfmotor-md/issues) açarak bildirebilirsiniz. Kayıtlar herkese açıktır: gizli ya da kişisel veri içeren belgeyi eklemeyin, `verify` çıktısında belgeden parçalar bulunduğunu da unutmayın.

## Lisans

[MIT](LICENSE). [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) ve içindeki [PDFium](https://pdfium.googlesource.com/pdfium/) BSD-3-Clause / Apache-2.0, [Pillow](https://github.com/python-pillow/Pillow) MIT-CMU, [XlsxWriter](https://github.com/jmcnamara/XlsxWriter) BSD-2-Clause lisanslıdır. Hepsi ticari ve kapalı kaynak kullanıma açıktır. Poppler (GPL) ayrı bir program olarak çağrılır, bu depoda dağıtılmaz.

---

## English

**PDFMotor-MD converts PDF files to Markdown and lets you verify the result.** `convert` turns the text of a PDF into Markdown, inferring headings and paragraphs from fonts and positions. A separate command, `verify`, compares that text with the source PDF character by character and lists the differences with their page numbers.

- **Converts with PDFium.** Its own engine, built on the PDF library used by Chrome, reads the text.
- **Verifies independently with Poppler.** A second engine that plays no part in the conversion reads the same PDF again, and the two texts are compared.
- **Reports differences page by page.** Missing, extra and moved text is listed, and so are the headers, footers and page numbers that were dropped on purpose.

It was developed for long Turkish texts such as legislation, court decisions, theses and reports. Messages and the detailed documentation are in Turkish. The tool runs on your own machine and sends documents nowhere ([use with Claude Code](#claude-code-optional) is the exception).

Single-column documents work best. Use `convert --ocr` for scanned pages and `--tables` for ruled tables, including rectangular merged cells. Try [`--advanced`](#advanced-options) for multi-column pages, borderless tables and faint or slightly skewed scans. Check the recognised text, cell positions and heading levels against the page images.

### Quick start

You need git and two more things:

- [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python and the three required packages (`pypdfium2`, `Pillow` and `XlsxWriter`) for you.
- Poppler, which provides `pdftotext`. Without it, `verify` compares against the conversion engine itself; that is not an independent check, so the verdict is `KABUL EDİLEBİLİR` at best.

On macOS: `brew install uv poppler`. On Debian/Ubuntu: `sudo apt install git poppler-utils`, plus uv. On Windows with Scoop: `scoop install git uv poppler`. Then:

```bash
git clone https://github.com/hasanimer/pdfmotor-md
```

```bash
cd pdfmotor-md
```

```bash
uv run scripts/pdf2md.py probe document.pdf
```

```bash
uv run scripts/pdf2md.py convert document.pdf output
```

```bash
uv run scripts/pdf2md.py verify output/document.md document.pdf
```

`probe` assesses suitability for the default conversion. For scans, install Tesseract and the relevant language data. Run `tesseract --list-langs` to check availability. The default is Turkish (`tur`). For English, add `--ocr --ocr-lang eng` to the conversion command. Only pages detected as scans are sent to local Tesseract.

Use `--tables` for ruled tables with selectable text, including merged cells. No OCR is needed. Stacked and side-by-side tables are processed separately. When their top edges are within 3 points, the converter finishes the left table before starting the next one. The `--drop` and `--keep` filters apply to rows within each table. An incomplete rule can leave one table as plain text while the adjacent table keeps its columns. Text spanning two tables can cause both to fall back to plain text. Use `--ocr --tables` for scans with dark, continuous horizontal and vertical rules. Separate tables appear from top to bottom and, when aligned, from left to right. The first row becomes the header. Empty cells retain their positions. Both vector and scanned tables with rectangular merged cells use HTML `rowspan` and `colspan` inside the Markdown file. Other tables use standard pipe syntax. Ambiguous boundaries can cause the page to fall back to plain OCR text. Neither option can be combined with `--raw-text`.

For a list that continues across pages, use `--join-tables`. It enables `--tables` and keeps a single header when consecutive pages have one ruled text table each, matching headers and aligned columns near the page break. The first row must have at least two cells containing letters. Header text and column spans must match, as must formatting for selectable text. A cell spanning the header and body prevents joining.

Use `--ocr --join-tables` for consecutive scans. Each page must contain a single ruled table without other text. Scanned and selectable tables stay separate. The first table must end in the bottom 15% of the page and the next must start in the top 15%. Page dimensions and column boundaries must match the first page within 2 points. A header word with confidence below 80 prevents joining. With `--ocr-check-numbers`, both readings must agree for every header cell containing digits.

Each joined scan produces a single OCR block. For example, `<!-- OCR s. 2–4 -->` covers three pages. See `ocr_blocks[].parts` for the source pages and row counts. The output layout of a joined HTML table is recorded in `ocr_blocks`. The entries in `ocr_tables`, cell warnings and number checks retain the original page and row numbers. Verification checks each part against the saved output. Review the OCR text against the page images.

If any page contains merged cells, the joined table uses HTML. Body cells may span different rows or columns on each page. A new table starts before adding a page would take the HTML table above 10,000 grid positions, including the header. With `--page-markers`, the first data cell on each continuation page contains the page number as an HTML comment. Check `counts.joined_tables`, the source pages and row counts in `parts`, and the final positions in `merged_cells`. Independent lists can have identical headers and layouts. Check the page breaks against the PDF. To keep lists separate, use `--tables` for selectable text or `--ocr --tables` for scans.

When only reading order differs on table pages, `verify` can recheck the original, unedited output against `pdftotext -layout`. If that still interleaves adjacent tables, the verifier can compare Poppler word positions (`-raw -bbox`) with table boundaries read from the PDF. The words must match the raw extraction. Both checks require consistent numbers, the same characters on each source page and an exact text match in the resulting order.

Review `tables` for the text layer and `ocr_tables` for scans. Both include the dimensions and `merged_cells` for tables with merged cells. Check `ocr_low_confidence_cells` for words with a confidence score below 80. On pages with multiple scanned tables, cell warnings and number checks include a `table` index in output order. All positions start at 1, including the header row. Merged cells use their top-left position. Check amounts and boundaries against the image even when confidence is high.

Add `--ocr-check-numbers` to `--ocr --tables` or `--ocr --join-tables` to reread scanned cells containing digits. Markdown keeps the first reading. Review `ocr_number_checks` for differences (`different`, with both readings), failed attempts (`unreadable`) and cells beyond the time or count limit (`skipped`). Low-confidence cells take priority. Each page gets up to 64 attempts and 10 seconds, with a 3-second limit per cell. Both readings can make the same mistake even when the status is `match`.

`verify` reports the following verdicts.

| Verdict | Meaning | Exit code |
|---|---|---|
| `TAM EŞLEŞME` | No differences in the text, no warnings | 0 |
| `KABUL EDİLEBİLİR` | A few differences, or a warning. Read every one: a single wrong digit still lands here | 0 |
| `SIRA FARKI` | More than 2% of the text is in a different order, usually a multi-column page. Check the order by eye and read the missing and extra text too | 1 |
| `BAŞARISIZ` | Too many differences, a long difference, or a table changed after conversion | 1 |
| `GÖRSEL KONTROL GEREKLİ` | Only OCR text is available. Compare with the page images | 1 |

In the report ([sample](#fark-raporu)), `EKSİK` marks text missing from the Markdown, `FAZLA` extra text, `YERİ FARKLI` text in a different place, `UYARI` a warning, and `s. 17` is the page. Only the 8 largest differences of each kind are listed, so a one-digit change can be left out; add `--show 200` to see more.

Keep `document.rapor.json` next to the Markdown. Without it, headers dropped on purpose count as missing text. Verification checks the PDF's SHA-256 digest before using the report. If the PDF has changed or the report is invalid or lacks a digest, convert again in a new folder.

Use separate output folders for different PDFs with the same filename. Before replacing the main Markdown, index or sections, `convert` checks for edits against the previous report. If an older report lacks a digest for the main file or index, the converter must be able to reproduce that file exactly. Use an empty folder if a conflict is reported.

If a file move fails, the converter tries to restore the previous output. If restoration also fails, check the backup paths in the error message.

### Advanced options

`--advanced` enables all five options below, joins continued tables and adds page markers. Scanned pages require Tesseract. Without these options, the default output is unchanged.

```bash
uv run scripts/pdf2md.py convert document.pdf output --advanced
```

- `--ocr-fix-numbers` corrects a 7 misread as a slash in quantity columns, such as `13/2` to `1372`. Extra readings must agree, the number must have 4 to 12 digits, and the column needs at least three reliable numbers of the same length. Dates, amounts and codes are left alone. The report keeps the original readings.
- `--borderless-tables` finds aligned tables with a header, at least two data rows and a numeric column. For selectable text, it also checks tables with matching top, header and bottom rules, even inside one text column. A second aligned header line stays in its own row. For compact measurements and grouped headings, the converter needs two complete rows and at least two aligned numeric columns with two numbers each. It supports up to three heading rows. Check merged headings in HTML and Excel. CSV stores each merged label in its first cell. Exclude heading and group rows from calculations. This method skips rotated text pages and ambiguous boundaries, and keeps tables on different pages separate. Fully borderless tables still need a single header row and a clear page layout.
- `--enhance-scans` corrects skew up to 5 degrees and faint contrast in memory. It does not fix blur, curved pages or sideways scans.
- `--columns` reads two or three text columns from left to right. Numbered English or Turkish figure captions can keep small labels together beside a paragraph. Repeated subscripts inside a drawing may appear next to their letters, as in `E0 E1 E2`. For a numbered plot with regular ticks, the converter groups x-axis values from left to right and y-axis values from bottom to top. It separates series names and may read aligned flow diagrams one at a time. It does not infer values from plotted curves. Check labels, formulas and footnotes against the PDF. Use `--tables` with `--columns` or select `--advanced` to extract table cells.
- `--export-tables csv|xlsx|both` writes one CSV per table or one Excel workbook with a sheet per table. Cells are stored as text, so convert them to numbers before calculating in Excel.

`verify` also detects changes to the exported files. Edit copies in another folder. See the report fields `column_order`, `chart_pages`, `scan_enhancements`, `borderless_table_pages`, `horizontal_table_pages`, `ocr_number_checks` and `table_exports`.

### Engine only: `pdfmotor`

```bash
pip install pdfmotor
```

**The `pdfmotor` package contains only the text extraction engine**, for use in your own Python code. The Markdown converter, the verification and the command-line tool are not in it. See [PAKET.md](PAKET.md#english).

### Claude Code (optional)

The repository is also a Claude Code skill. Clone it into `~/.claude/skills/pdfmotor-md` and ask Claude to convert a PDF. The parts of the document that Claude reads are then sent to Anthropic; run the commands yourself if the document must stay on your machine.

### Limits

- OCR is optional. Verification checks the integrity of locally recognised blocks and compares the original text layer separately. It cannot assess recognition accuracy. Check numbers and dates against page images.
- Verification does not check heading levels, paragraph boundaries, spacing between words, or whether the lines dropped on purpose were chosen correctly. It cannot see text inside images. Check those by eye.
- Verification distinguishes `12∙500` and `12•500` from `12500`. When editing Markdown, write a literal multiplication asterisk as `\*`. Two unescaped asterisks on a line can mark italic text.
- Headings are inferred and can be wrong. If they are set in the same style as the body text, none may be found.
- Dashed or incomplete borders, unruled grids and complex layouts can cause plain-text fallback. A fully missing border can look like a merge. Vertical merges can change the order of the extracted text. Check table placement and column order manually. Images and rotated text are left out.
- Letters of Arabic and Hebrew quotations can come out reversed or in the wrong order. Check them against the PDF.
- In short fill-in forms, correct output can be marked `BAŞARISIZ`, because `pdftotext` skips letters such as `İ`, `ğ` and `ı` that the field's font lacks.

MIT licensed. pypdfium2 and PDFium are BSD-3-Clause / Apache-2.0, Pillow is MIT-CMU and XlsxWriter is BSD-2-Clause.
