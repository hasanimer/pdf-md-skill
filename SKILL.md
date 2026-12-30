---
name: pdfmotor-md
description: Bir PDF'in tamamını başlık hiyerarşili Markdown dosyasına çevirir ve çıktıyı kaynak metinle karakter karakter doğrular; binlerce sayfalık dosyalarda da çalışır. Kullanıcı bir PDF'i (karar derlemesi, kitap, tez, mevzuat, rapor, sözleşme) Markdown'a, md'ye ya da düz metin dosyasına çevirmek; Obsidian, bilgi tabanı, RAG ya da bir LLM projesine yüklemek üzere hazırlamak; ya da uzun bir PDF'i başlıklarına göre Markdown bölüm dosyalarına ayırmak istediğinde kullan. Çıktısı yine PDF olan işler (sayfa bölme, birleştirme, form doldurma, imzalama) ve PDF'ten tek bir bilginin okunması genel pdf skill'inin işidir.
---

# PDFMotor-MD

Tek betik, üç alt komut (`probe`, `convert`, `verify`). `<skill>` bu SKILL.md'nin bulunduğu klasördür:

```bash
uv run <skill>/scripts/pdf2md.py probe girdi.pdf
```

Betik yazı tipi boyutu ve kalınlığından başlık düzeyi çıkarır, satır sonlarında kırılmış metni paragrafa toplar, yinelenen üstbilgi/altbilgiyi ve sayfa numaralarını atar. `probe` varsayılan dönüşüme uygunluğu bildirir. Taramalarda `--ocr`, çizgili tablolarda `--tables`, karmaşık belgelerde `--advanced` kullanılabilir. Seçenekler için `probe --help`, `convert --help` ve `verify --help` komutlarına bak.

## 1. Yokla

`probe` çıktısında şu satırlar karar verdirir:

- **Sonuç** ve **Uyarılar** — önce bunlara bak. Sonuç `UYGUN` değilse Uyarılar satırındaki büyük harfli sözcük 2. adımdaki yolu seçer; aşağıdaki kararlara ancak bu betikle devam edeceksen gerek var.
- **Başlık adayları** — her stilin (`16b` = 16 punto kalın) önerilen düzeyi ve ilk örnek satırı. Örnek gerçekten o düzeyde bir başlık mı? Kapak yazısı, imza bloğu ya da vurgu amaçlı kalın satır başlık sanılmışsa `--headings` ile düzelt (`22b=0` stili başlıktan çıkarır). `[yer imi]` işaretli düzeyler PDF'in kendi yer imlerinden gelir; onlara güven.
- **Satırdan bulunan düzeyler** — aynı stildeki başlıkların düzeyi yer iminden, ondalık numaradan (`2.1.3`) ya da kanun düzeninden (kısım, bölüm) ayrıca düzeltilir. `--headings` ile düzey verdiğin stilde bu düzeltme yapılmaz; stil listesi yalnız yanlış olan stilleri içersin.
- **Yer imi** — ilk yer iminin sayfası gövdenin başladığı yerdir; öncesi yalnız kapaksa `--start-page` ile atla. İçindekiler sayfasını atlama: betik onu kendisi atar, numaralı başlıkları da oradan tanır. Kapak atılınca önerilen düzeyler kayar: `probe`u aynı `--start-page` ile yeniden çalıştır.
- **Üst/altbilgi (atılacak)** — listede gövde ya da başlık satırı varsa `--keep '<regex>'` ile koru. Karar künyesi (`E. 2019/7 K. 2020/9`), imza satırı ya da numaralı başlık her sayfanın başına veya sonuna düştüğü için üstbilgiye benzer; bunlar **(şüpheli, ATILMADI)** listesine düşer ve metinde kalır. O listede gerçek bir üstbilgi varsa ya da hiç yakalanmamış bir altbilgi görüyorsan `--drop '<regex>'` ekle. `--drop` yalnız regex'in eşleştiği satırları atar.
- **İçindekiler** — noktalı içindekiler satırları atılır; yanlışsa (dizin, noktalı form) `--keep-toc`.

`probe` de `--start-page`, `--end-page`, `--headings`, `--drop`, `--keep` alır; verdiğin kararları onunla dene. Bu adım üç karar yazıldığında biter: her başlık stilinin düzeyi, sayfa aralığı, üst/altbilgi listesindeki her kalemin doğruluğu.

## 2. Yolu seç

Birden çok büyük harfli uyarı varsa sıra şudur: `HASARLI`, `BOZUK SAYFA`, `TARANMIŞ`, `OCR KATMANI`, sonra ötekiler. `KISMEN TARANMIŞ`, `TABLO` ya da `ÇOK SÜTUN` ile birlikte çıkarsa o satırın yolunu izle; yalnız görsel olan sayfaları ayrıca OCR'dan geçir ya da aktarılmadıklarını teslimde say.

| Uyarılar satırında | Yol |
|---|---|
| (Sonuç `UYGUN`) | 3. adım. Küçük harfli uyarılar (birkaç sayfada yan yana blok, görsel, döndürülmüş metin, az sayıda OCR'li ya da yalnız görsel sayfa) kayıp bildirir: o sayfaları 5. adımda gözle denetle ve teslimde söyle. |
| `TARANMIŞ`, `KISMEN TARANMIŞ` | `tesseract --list-langs` ile dil verisini kontrol et. Türkçe için `tur` varsa 3. adımda `--ocr` ekle. Taramada çizgili tablo varsa `--ocr --tables` kullan. Sayfa hafif eğik veya soluksa `--enhance-scans` ekle. Eksik dil için README'deki OCR kurulumuna bak. OCR ile okunan sayfaları ve ek metin alınamayanları teslimde belirt. |
| `TABLO` | Metin katmanlı, çizgili ve tek sütunlu sayfalar için `--tables` ekle. Tablonun ilk satırının başlık olduğunu, boş hücreleri ve tutarları PDF'ten kontrol et. Çizgisiz veya yalnız yatay çizgilerle ayrılmış hizalı tablolar için `--borderless-tables` kullan. Karmaşık sayfa düzeninde aşağıdaki `ÇOK SÜTUN` yolunu dene. |
| `OCR KATMANI` | Üç sayfayı PDF görüntüsüyle karşılaştır. Metin düzgünse 3. adıma geç. `--ocr` mevcut katmanı genellikle yeniden okumaz. Katman hatalıysa bunu bildir. `verify` tanıma hatalarını göremez. |
| `ÇOK SÜTUN`, `SAĞDAN SOLA YAZI` | Yan yana bloklar yalnız çizgili tabloysa önce `--tables` dene. İki veya üç metin sütunu varsa `--columns`, ayrıca tablo veya tarama varsa `--advanced` kullan. Sütun geçişlerini, numaralı şekil açıklamalarını ve alt indisleri PDF ile karşılaştır. Özellikle grafikteki eksen değerlerinin yan sütundaki cümlelere karışmadığını denetle. Sıra hâlâ yanlışsa veya yazı sağdan solaysa `uv run --no-project --python 3.12 --with "pymupdf>=2" python -c "import pymupdf4llm,sys; open(sys.argv[2],'w',encoding='utf-8').write(pymupdf4llm.to_markdown(sys.argv[1]))" girdi.pdf cikti.md`, sonra `verify cikti.md girdi.pdf --show 40` çalıştır. Farklı okuma sırası veya atılan üstbilgiler yüzünden `BAŞARISIZ` ya da `SIRA FARKI` görülebilir. Her `EKSİK` ve `FAZLA` parçayı denetle, yalnız görsel sayfaları ve kalan farkları teslimde bildir. |
| `YANLIŞ KODLAMA` | Metin katmanında `ı`, `ş`, `ğ` yerine `ý`, `þ`, `ð` var. 3. adımla dönüştür, `verify`ı çalıştır, **ondan sonra** Markdown'da bu altı harfi değiştir (`ý→ı þ→ş ð→ğ Ý→İ Þ→Ş Ð→Ğ`) ve teslimde söyle. |
| `HASARLI` ya da `HATA: PDF açılamadı` | Dosya eksik inmiş ya da bozuk. Kullanıcıdan yeniden indirmesini iste. |
| `BOZUK SAYFA` | O sayfalar dosyada okunamıyor. Kullanıcıdan sağlam bir kopya iste; yoksa kalanı dönüştür ve hangi sayfaların eksik olduğunu teslimde say. |
| `HATA: PDF parola korumalı` | Kullanıcıdan parolasız bir kopya iste. |
| `BOŞ` | Belgede metin de görsel de yok; kullanıcıya bildir. |

## 3. Dönüştür

```bash
uv run <skill>/scripts/pdf2md.py convert girdi.pdf <pdf-klasörü>/<pdf-adı>-md [seçenekler]
```

Klasöre `<ad>.md`, `<ad>.rapor.json` ve `--split-level` verildiyse `00-icindekiler.md` ile `bolumler/` yazılır. Aynı adlı farklı PDF'leri ayrı klasörlere dönüştür. Betik yeniden yazacağı ana dosyayı, içindekileri ve bölümleri kontrol eder. Çakışmada raporu ve düzenlenmiş dosyaları koru, boş bir klasör kullan. Geri yükleme hatası varsa mesajdaki yedek yollarını kullanıcıya bildir. 1. adımda `probe`a verdiğin seçenekleri aynen ver.

| Seçenek | Ne zaman |
|---|---|
| `--ocr` | Türkçe tarama adaylarını yerel Tesseract ile okumak için. Gerekirse `--ocr-lang eng` veya `--ocr-lang tur+eng` ekle |
| `--tables` | Alt alta veya yan yana duran çizgili tabloları ve dikdörtgen birleşik hücreleri aktarır. Taramalarda `--ocr` da ekle. Birleşimli tablolar Markdown içinde HTML olarak yazılır |
| `--join-tables` | Ardışık sayfalarda aynı başlık ve sütunlarla devam eden tek bir çizgili tablo varsa kullan. `--tables` kendiliğinden açılır. Taramalarda `--ocr --join-tables` kullan. Metin katmanı ile tarama birleştirilmez. Başlıktan veriye uzanan hücreli tablolar ayrı kalır |
| `--ocr-check-numbers` | Tutarları, tarihleri ve kodları yeniden okutmak için `--ocr --tables` veya `--ocr --join-tables` ile kullan. İlk okumada rakam görülen hücrelere uygulanır |
| `--advanced` | Belgede çok sütun, çizgisiz tablo veya sorunlu tarama birlikteyse ya da kullanıcı tüm özellikleri istiyorsa. Aşağıdaki beş seçeneği, `--join-tables` ve `--page-markers` ile açar |
| `--ocr-fix-numbers` | Adet sütununda 7 rakamı eğik çizgi gibi okunuyorsa (`13/2` → `1372`). `--ocr`, `--tables` ve `--ocr-check-numbers` kendiliğinden açılır. Tutar, tarih ve kodları düzeltmez |
| `--borderless-tables` | Başlığı, en az iki veri satırı ve bir sayı sütunu olan çizgisiz tablolar için. Metin katmanında üst, başlık altı ve alt çizgileri hizalı tabloları da bulur. `--tables` kendiliğinden açılır |
| `--enhance-scans` | Tarama en fazla 5 derece eğik veya soluksa. `--ocr` kendiliğinden açılır |
| `--columns` | İki veya üç metin sütunu, numaralı grafik ya da yan yana akış şemaları varsa |
| `--export-tables csv\|xlsx\|both` | Kullanıcı tabloları CSV veya Excel olarak istiyorsa. `--tables` kendiliğinden açılır |
| `--split-level N` | Tek dosya 2 MB'ı aşıyorsa ya da kullanıcı bölüm bölüm çalışacaksa. N, dosya sayısını onlarla sınırlı tutan en derin düzeydir |
| `--strip-colon` | Başlıklar `:` ile bitiyorsa (karar künyeleri) |
| `--page-markers` | Kullanıcı sayfa numarasına atıf yapacaksa (sayfanın başladığı yere, paragrafın içinde de olsa `<!-- s. N -->` ekler) |
| `--dehyphenate` | Belge satır sonunda heceden bölüyorsa (`dava-` / `lının`). Varsayılan tireyi korur, çünkü `tehir-i` gibi gerçek tireler de satır sonuna düşer. Rakamdan sonraki tire (`142/2-h`, `1.250,00-`) bu seçenekle de kalır |
| `--para-mode space\|margin\|gap` | Paragraflar yanlış birleşiyor ya da bölünüyorsa (5. adım) |
| `--raw-text` | Kaçış işareti ve `**kalın**` üretmez. `--ocr`, `--tables` ve `--join-tables` ile kullanılamaz |
| `--title "…"` | `probe`da `Başlık: -` ise |

Bu adım iki denetim tuttuğunda biter: "Başlık eşlemi" satırı 1. adımdaki kararlarınla aynı; yer imi varsa, yer imli düzeylerin başlık sayıları toplamı "aralıktaki yer imi" sayısına eşit ya da farkı açıklayabiliyorsun.

## 4. Doğrula

```bash
uv run <skill>/scripts/pdf2md.py verify <çıktı>/<ad>.md girdi.pdf
```

Ana `<ad>.md` dosyasını `pdftotext` ile çıkarılmış metinle, boşluklar atılarak karakter karakter karşılaştırır. `KABUL EDİLEBİLİR` sonucunda `--show` değerini fark sayısına çıkarıp listelenen **her** farkı ve her `UYARI` satırını açıkla.

- `GÖRSEL KONTROL GEREKLİ` ve çıkış kodu 1, OCR yazısını doğrulayacak bağımsız metin bulunmadığını bildirir. Karma belgede karşılaştırma yalnız PDF'in kendi metnini kapsar. Yeni OCR bloklarında `verify` yalnız bütünlüğü kontrol eder. Özellikle sayıları, isimleri ve tarihleri görüntüden denetle, kontrol edemediklerini belirt.
- Seçilebilir metinde `tables`, taramalarda `ocr_tables` kayıtlarını denetle. Yan yana tabloların ayrı yazıldığını ve aynı hizadakilerin soldan sağa sıralandığını kontrol et. `--drop` kullandıysan komşu tablonun aynı yükseklikteki satırını da PDF ile karşılaştır. `ocr_table_pages` taramadan tablo çıkarılan sayfaları gösterir. Birleşimli tablolarda boyutları ve `merged_cells` içindeki birleşimleri PDF görüntüsüyle karşılaştır. HTML destekli bir okuyucuda `rowspan` ve `colspan` ile gösterilen hücrelere bak. Birleşik hücrenin konumu sol üst köşesidir. Dikey birleşimde metnin sırası değişebileceğinden `SIRA FARKI` sonucunda satırları PDF ile karşılaştır.
- `--join-tables` kullandıysan `counts.joined_tables` ile birleştirilen tablo sayısını kontrol et. Metin için `tables[].parts`, tarama için `ocr_blocks[].parts` içindeki sayfaları ve başlık hariç satır sayılarını (`data_rows`) PDF ile karşılaştır. Her geçişte ilk ve son veri satırına bak. `--page-markers` işareti devam sayfasının ilk veri hücresindedir. İki ayrı listenin başlığı aynı olabilir. Bağımsız listeler birleşmişse `--join-tables` yerine `--tables` ile yeniden dönüştür. Tarama için `--ocr` seçeneğini koru.
- Birleştirilecek taramalarda her sayfada tek tablo olmalı ve başka metin bulunmamalı. Başlıkta düşük güven veya ikinci sayı okumasında uyuşmazlık varsa tablolar ayrı kalır. `<!-- OCR s. 2–4 -->` gibi bir aralıkta her kaynak sayfayı kontrol et. `ocr_tables` ve hücre uyarıları kaynak sayfadaki satırı, `ocr_blocks[].merged_cells` birleşik HTML tablosundaki konumu gösterir.
- Birleştirilen sayfalardan birinde bile birleşik hücre varsa tablonun tamamı HTML olur. `merged_cells` konumlarını çıktıdaki tek başlıktan itibaren say. Başlık dahil satır ve sütun sayılarının çarpımı 10.000'i aşacaksa yeni sayfada ikinci bir tablo başlayabilir. Her iki tablonun sınırındaki satırları denetle.
- Önce `ocr_low_confidence_cells` içindeki hücreleri denetle. Birden fazla tablo aktarılmışsa `table` aynı sayfada çıktıdaki sırayı gösterir. Tablo, satır ve sütun 1'den başlar, başlık ilk satırdır. Liste boş olsa da tutarları ve boş hücrelerin yerini denetle.
- `ocr_number_checks` varsa `different` kayıtlarındaki iki okumayı (`first`, `second`) görüntüyle karşılaştır. `corrected` yoksa Markdown ilk okumayı korur. Varsa düzeltilen sayıyı ve iki özgün okumayı görüntüyle karşılaştır. İkinci okumayı otomatik olarak doğru sayma. `unreadable` ve `skipped` hücrelerini elle denetle. `match` iki okumanın aynı olduğunu gösterir, ikisi de yanılabilir.
- Ortak başlıkları ve grup satırlarını PDF görüntüsüyle karşılaştır. `tables[].merged_cells` alanındaki sütun aralıklarını HTML ve Excel ile denetle. CSV ilk hücrede başlığı taşır, kapsanan diğer hücreler boş kalır. Grup satırlarını toplamlara katma.
- `chart_pages` içindeki sayfalarda yatay ekseni soldan sağa, dikey ekseni aşağıdan yukarıya kontrol et. Seri adlarını ve her şemanın adımlarını ayrı ayrı karşılaştır. Eksen etiketlerini ölçülmüş veri noktaları olarak sunma. Döndürülmüş eksen başlıklarının atlanıp atlanmadığına bak.
- `column_order` sayfalarında sütun geçişlerini, dipnotları ve şekil yazılarını, `borderless_table_pages` sayfalarında sütun sınırlarını, `horizontal_table_pages` sayfalarında yan metni, ölçüm sütunlarını ve varsa çok satırlı başlıkları, `scan_enhancements` sayfalarında kenarların kesilmediğini denetle.
- `table_exports` içindeki tablo sayısını, kaynak sayfaları ve boyutları kontrol et. CSV veya Excel dosyası sonradan değişirse `verify` bunu bildirir. Kullanıcıya düzenleme için kopya kullanmasını söyle.
- Tablo sonradan değiştiyse fark oranı sıfır olsa bile hücreleri PDF'ten kontrol et. `TAM EŞLEŞME` de ilk dönüşümde hücrelerin doğru yerleştiğini kanıtlamaz. Düz metne dönen tablo adaylarını `table_fallback_pages` alanında bulabilirsin.

- Rapor eski, bozuk veya PDF'in içerik özetiyle uyumsuzsa kaynak dosyayı kontrol et. Doğru PDF'i yeni bir klasöre dönüştür ve yeni raporla doğrula.
- Üst veya alt simgeli rakam uyarısında ilgili ifadeyi PDF'ten denetle. `10²` ile `102` farklı değerlerdir.
- Rakamlar arasındaki `∙`, `•` veya `*` işareti değişmişse işlemi PDF'ten denetle. `12∙500` ile `12500` farklıdır. Markdown'da çarpma yıldızını `\*` olarak koru.
- "Bilerek atılan, karşılaştırma dışı" satırlarını oku: orada sayılan üst/altbilgi, `--drop` ve döndürülmüş metin kalemleri gerçekten atılması gereken satırlar mı? Atılan satırlar fark olarak görünmez; bu liste tek denetim noktasıdır. Rakamı değişen kalıbın yanında gerçek iki örnek ve sayfası yazar.
- `EKSİK` PDF'te olup Markdown'da olmayan, `FAZLA` Markdown'da olup PDF'te olmayan metindir; ikisi yan yanaysa biri ötekinin yerine geçmiştir. ▶ işaretinden önceki metin farkın yeridir. Rakam farkını (tarih, tutar, madde no) her zaman PDF'in o sayfasından denetle.
- `YERİ FARKLI`: aynı metin iki tarafta da var, sırası değişik. Tablo hücresi, formül ve satıra sonradan basılmış simgede olağandır. Birini Markdown'da okuyup doğrula. İki değer birbirinin yerine geçmişse bu listede değil, `EKSİK` ve `FAZLA` çiftleri olarak görünür.
- `UYARI: yeri farklı metinde sayılar tutmuyor`: tablo ya da formül sayfasında bir sayının rakamları değişmiş veya bölünmüş olabilir (`10` ile `6`, aslında 10⁶). Uyarıdaki sayıları PDF'in o sayfasından tek tek denetle.
- Satır başındaki liste imlerini, onay işaretlerini (`✓`) ve noktalama farklarını bağlamına göre değerlendir.
- `UYARI … içindekiler sanılıp atılan … satır gövdede geçmiyor`: atılan liste gerçekten içindekiler tablosuysa zararsız; ek listesi, tarife ya da dizinse `--keep-toc` ile yeniden dönüştür.
- `UYARI … döndürülmüş satır aktarılmadı`: yan yazılmış metin (dönük tablo, kenar notu) Markdown'da yoktur; içeriği önemliyse o sayfaları teslimde say.
- Form alanındaki `İ`, `ğ`, `ı` gibi harfler `FAZLA` görünüyorsa eksik olan `pdftotext`tir: alanın yazı tipinde bulunmayan harfi atlar. Belge kısaysa sonuç bu yüzden `BAŞARISIZ` olabilir; alanı PDF'ten denetle.
- `FAZLA` bir bölüm PDF'te görünmüyorsa kapatılmış bir katmandan (taslak notu, filigran) gelmiş olabilir; `--drop` ile at.
- `SIRA FARKI` ya da iç içe geçmiş bloklar: belge çok sütunludur; 2. adımdaki `ÇOK SÜTUN` yoluna geç.
- `BAŞARISIZ`: nedeni bulunmadan teslim edilmez.

## 5. Gözle denetle

Paragraf sınırları, başlık düzeyleri ve sözcük arası boşluklar sezgiseldir; `verify` bunları ölçmez, sen ölçersin. Markdown'dan üç kesit oku: baş taraf, bir bölüm geçişi, ortalardan rastgele bir yer; `probe`un uyardığı sayfalar varsa onları da.

- Cümle ortasında biten ya da küçük harfle başlayan paragraf (fazla bölünme): kip `margin` ya da `space` ise `gap`, `gap` ise `margin` dene.
- Birkaç paragrafın tek blokta birleşmesi: öbür kipleri dene.
- Cümle ortasına girmiş dipnot: beklenen davranıştır (dipnot sayfasındaki yerinde kalır), düzeltme gerekmez.
- Başlık olmuş gövde satırı ya da gövdede kalmış başlık: `--headings`.
- Arapça ya da İbranice alıntı: harfler ters ya da karışık sırada çıkabilir, `verify` bunu her zaman göstermez. PDF'in o sayfasından denetle, gerekirse elle düzelt ve teslimde söyle.
- Yapışık sözcükler ya da tek sözcüklük paragraflar: betik hatasıdır, kullanıcıya bildir.

Seçenek değiştirdiysen 3–4. adımları yinele.

## 6. Teslim et

Kullanıcıya söyle: üretilen dosyalar (varsa CSV ve Excel dahil), başlık ve paragraf sayıları, `verify` sonucu ve açıkladığın farklar, paragraf sınırlarının sezgisel olduğu, aktarılmayan içerik (tablo, görsel, döndürülmüş metin, yalnız görsel sayfalar). Çıktı klasörünü açılabilir bağlantıyla ver.
