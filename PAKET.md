# pdfmotor

PDF'ten konumlu ve stilli metin çıkaran, ücretsiz ve serbest lisanslı (MIT) motor. Dosyayı Google'ın PDFium'u çözer; `pdfmotor` harfleri satır parçalarına toplar, puntoyu, kalını ve italiği belirler, PDFium'un sessizce atladığı harfleri geri getirir. Türkçe hukuk metinleriyle geliştirildi ve sınandı.

**Bu paket yalnız metin çıkarma motorudur.** Markdown üretmez, çıktıyı doğrulamaz, komut satırı aracı içermez. PDF'i Markdown'a çeviren ve sonucu ikinci bir motorla doğrulayan araç [pdf-md deposundadır](https://github.com/hasanimer/pdf-md-skill); bu motoru içinde taşır, paketin kurulmasını gerektirmez.

*[English below](#english)*

```bash
pip install pdfmotor
```

Python 3.10 ya da üstü gerekir. Tek bağımlılığı [pypdfium2](https://github.com/pypdfium2-team/pypdfium2)'dir (BSD-3-Clause / Apache-2.0).

```python
from pdfmotor import Document

with Document("belge.pdf") as doc:
    for page in doc.pages():
        for piece in page.pieces:
            print(page.number, piece["size"], "".join(span["text"] for span in piece["spans"]))
```

## Neyi farklı yapar

- Gömülü olmayan yazı tiplerinde kaybolan `İ`, `ş`, `ğ` harflerini geri getirir.
- 0.5.0 sürümü, yatay metinde sesli harfin ortasına ayrı bir nesne olarak basılmış iki nokta (`¨`) ve akut aksanı (`´`) aynı yazı tipi ve puntoda tek bir eşleşme varsa birleştirir. Noktasız `ı` için işareti birleşen Unicode karakteriyle taşır.
- Satır sonu tiresini yumuşak tireden (`\xad`) ayırır, satır sonu boşluğunu korur.
- Doldurulmuş form alanlarını ve sayfaya yazılmış notları sayfanın metni olarak okur.
- Görünmez OCR katmanını, döndürülmüş metni, görselleri ve çizgili tabloları bildirir.

## Başvuru

`Document(yol)` — belgeyi açar. PDF olarak açılamayan dosyada `PdfError` yükseltir; `reason` değeri `"password"` ya da `"broken"` olur. Dosya yoksa `FileNotFoundError` yükselir. Kullanım bitince `close()` ile ya da `with` bloğuyla kapatılır.

| | |
|---|---|
| `len(doc)` | sayfa sayısı |
| `doc.page(number, grids=False, *, table_gaps=False)` | Sayfa numarası 1’den başlar. `grids=True` çizgili tabloları da sayar. Olmayan sayfada `IndexError` yükselir |
| `doc.pages(first=1, last=None, grids=False, *, table_gaps=False)` | sayfalar, sırayla |
| `doc.toc()` | yer imleri: `[(düzey, başlık, sayfa)]` |
| `doc.metadata` | belge bilgileri (`title`, `author`, `producer` …) |
| `doc.truncated` | son kaydın bitiş işareti (`%%EOF`) eksik mi? Önceki kaydın işareti yeterli sayılmaz |
| `doc.is_blank(n, margin=0.12)` | sayfanın üstteki ve alttaki %12'lik kuşağı dışında görünen bir şey yok mu; gövdenin ilk satırları da bu kuşağa düşebilir |
| `doc.save_visible(yol)` | Görünen alanla sınırlı bir kopya yazar. Kaynak dosyayı gösteren hedefler (bağlantılar dahil) `ValueError` verir. Kesilmiş sayfa yoksa yazmaz, `False` döner. Açılış parolası istemeyen şifreli belgenin kopyası şifresiz yazılır |

`Page` alanları:

| | |
|---|---|
| `number`, `width`, `height` | sayfa numarası ve punto cinsinden boyutu |
| `pieces` | aynı taban çizgisinde kesintisiz duran metin parçaları |
| `pieces[i]["gaps"]` | 0.5.0 ile eklendi. `grids=True, table_gaps=True` kullanıldığında en az üç yatay çizgisi olan sayfalarda sözcükler arasında geniş boşluk bulunan parçalara eklenir. Her kayıt sıfırdan başlayan biçim parçası (span) indeksini, o parçadaki kesim konumunu ve iki sözcüğün aralığa bakan x koordinatlarını verir. Metni değiştirmez. |
| `rotated` | yatay olmayan metinler |
| `images` | `[(görselin sayfada kapladığı oran, kimlik)]`. Kimlik, piksel boyutları ve ham görsel verisinin SHA-256 özetinden oluşur. Veri okunamıyorsa veya 32 MiB'ı aşıyorsa kimlik `None` olur. İki `None` değeri görsellerin aynı olduğunu kanıtlamaz |
| `hidden` | görünmez basılmış harflerin oranı (taranmış sayfanın OCR katmanı) |
| `grids` | çizgili tablo adayı sayısı. `grids=True` istenmediyse 0 |
| `horizontal_rules` | 0.5.0 ile eklendi. `grids=True` ile görünen, kesintisiz yatay çizgiler `[(y, x0, x1), ...]`. Tek başına tablo anlamına gelmez. |
| `column_barriers` | 0.5.0 ile eklendi. `grids=True` ile metni sütunlara ayırırken korunacak alanlar `[(x0, y0, x1, y1), ...]`. Sayfa kenarını aşan görünmez çerçevelerde `grid_bounds` ile farklı olabilir. |
| `grid_bounds` | adayların dış sınırları `[(x0, y0, x1, y1), ...]`. Birleşik hücreli tabloları da kapsayabilir |
| `grid_boxes` | birleşimsiz tam ızgaralar için `[(xs, ys), ...]`. `xs` sütun sınırlarını, `ys` satır sınırlarını artan sırada verir |
| `merged_grids` | dikdörtgen birleşimleri olan tablolar için `[(xs, ys, spans), ...]`. `spans` sözlüğü sol üst hücrenin `(satır, sütun)` konumunu kapladığı `(satır sayısı, sütun sayısı)` ile eşler. Konumlar sıfırdan başlar |
| `broken` | sayfa bozuk olduğu için okunamadı; metin ve görsel alanları boştur, boyutu A4 varsayılır |

Her parça `x0`, `y0`, `x1`, `y1`, `base` (taban çizgisi), `size` ve `spans` taşır; her span `text`, `size`, `font`, `bold` ve `ital`. Koordinatlar punto cinsindendir, başlangıç noktası sayfanın göründüğü yöndeki sol üst köşesidir. Parçalar dosyadaki çizim sırasındadır.

`merged_grids` alanı 0.4.0 ile eklendi. `grids=True` verilmediyse tablo ve çizgi listeleri boştur. Örneğin `{(0, 0): (1, 3), (1, 0): (2, 1)}` ilk satırda üç sütunluk başlık ve ikinci satırdan itibaren ilk sütunda iki satırlık birleşim anlamına gelir.

```python
from pdfmotor import Document

with Document("belge.pdf") as doc:
    for page in doc.pages(grids=True):
        for xs, ys, spans in page.merged_grids:
            print(page.number, len(ys) - 1, len(xs) - 1, spans)
```

### Yatay çizgiler ve sözcük aralıkları

0.5.0 sürümünde, dikey çizgisi olmayan bir tablonun sütunlarını araştırırken aşağıdaki konumları kullanabilirsiniz. Yatay çizgiler ve geniş aralıklar normal metinlerde de görülebilir.

```python
from pdfmotor import Document

with Document("belge.pdf") as doc:
    for page in doc.pages(grids=True, table_gaps=True):
        for y, x0, x1 in page.horizontal_rules:
            print(page.number, y, x0, x1)
        for piece in page.pieces:
            for span, offset, left, right in piece.get("gaps", []):
                print(page.number, piece["base"], span, offset, left, right)
```

## Sınırlar

- OCR yapmaz: metin katmanı olmayan taramadan metin çıkmaz.
- Hücre metnini, okuma sırasını ve paragrafları konumlardan siz kurarsınız. Kesik çizgili, kırpılmış, iç içe veya 10.000 hücreden büyük tabloların sınırları çıkarılamayabilir. Büsbütün kaybolmuş bir kenar birleşim gibi görünebilir.
- Arapça ve İbranice gibi sağdan sola yazıların harflerini okuma sırasına koymaz; parçalar soldan sağa, sayfada göründüğü gibi gelebilir.
- Parolalı belgeyi açmaz.
- ActualText etiketinde (metnin PDF'e yazılmış asıl yazımı) başka harflerle birlikte duran U+FFFF üstü harfi (`𝑥`, emoji) atlar.
- PDFium aynı anda tek iş parçacığında çalışır. Motor iş parçacıklarını sıraya sokar; hızlanmak için işi süreçlere bölün. Aynı süreçte `pypdfium2`'yi doğrudan da kullanıyorsanız bu sıra onu kapsamaz.
- Sürüm 1.0'a kadar arayüz değişebilir.

## English

Free, MIT-licensed engine that extracts positioned, styled text from PDFs. PDFium parses the file; `pdfmotor` groups characters into line pieces with font size, bold and italic, and restores characters PDFium silently drops, such as Turkish `İ`, `ş` and `ğ` in fonts that are not embedded. It also reads filled form fields and on-page notes, tells line-end hyphens from soft hyphens, and reports invisible OCR layers, rotated text, images and ruled tables.

**This package contains the text extraction engine only.** It does not produce Markdown, does not verify anything and has no command-line tool. The PDF → Markdown converter that verifies its output against a second engine lives in the [pdf-md repository](https://github.com/hasanimer/pdf-md-skill), which bundles this engine.

- `Document(path)` opens a file; `doc.page(n)` and `doc.pages(first, last)` return pages, numbered from 1. `PdfError.reason` is `"password"` or `"broken"`; a missing file raises `FileNotFoundError`.
- `page.pieces` holds dictionaries with `x0`, `y0`, `x1`, `y1`, `base`, `size` and `spans`; each span has `text`, `size`, `font`, `bold` and `ital`. Units are points, origin at the top left of the page as displayed.
- Since 0.5.0, `grids=True, table_gaps=True` records wide gaps within pieces on pages with at least three horizontal rules. Each optional `gaps` entry holds a zero-based span index, a split offset within that span and the two x coordinates around the gap. The original text stays intact.
- Pass `grids=True` to count candidate ruled tables in `page.grids` and get their bounding rectangles in `page.grid_bounds`. For complete grids, `page.grid_boxes` gives pairs of ascending column and row boundary lists `(xs, ys)`. For grids with merged cells, `page.merged_grids` (added in 0.4.0) gives `(xs, ys, spans)` triples. Each entry in `spans` maps a zero-based top-left `(row, column)` to `(rowspan, colspan)`. Version 0.5.0 adds visible, solid horizontal strokes in `page.horizontal_rules` as `(y, x0, x1)` triples. It provides `page.column_barriers` as rectangles to protect when separating text columns. These may differ from `grid_bounds` for invisible frames extending beyond the page. All lists default to empty. Assign text to the cells separately. A completely missing edge may be indistinguishable from a merge.
- Version 0.5.0 joins a separately printed diaeresis (`¨`) or acute accent (`´`) to a vowel in horizontal text when the position, font and size identify a single match. Dotless `ı` retains the accent as a combining character.
- `page.broken` is true when a page could not be read. Asking for a page that does not exist raises `IndexError`.
- `doc.truncated` checks for the final record's `%%EOF` marker. `doc.save_visible(path)` raises `ValueError` if the destination points to the source PDF, including through a link.
- `page.images` contains pairs of page coverage and image identity. The identity uses pixel dimensions and a SHA-256 digest of the raw image data. Treat `None` as unknown when the data is unavailable or exceeds 32 MiB.
- The engine does not perform OCR, reconstruct reading order or paragraphs, assign text to cells, or open password-protected files. Right-to-left text (Arabic, Hebrew) is not put into reading order. Characters above U+FFFF are skipped when an ActualText tag mixes them with other text.
- PDFium is not thread-safe. Calls through `pdfmotor` are serialised; use processes for speed.

Docstrings and error messages are in Turkish. The interface may change before 1.0.

## Lisans

[MIT](https://github.com/hasanimer/pdf-md-skill/blob/main/LICENSE). pypdfium2 ve içindeki PDFium BSD-3-Clause / Apache-2.0 lisanslıdır; kapalı kaynak ürünlerde de kullanılabilir.
