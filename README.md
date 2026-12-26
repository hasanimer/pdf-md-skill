# pdf-md

Claude Code skill'i: metin katmanlı, tek sütunlu PDF'leri başlık hiyerarşili Markdown'a çevirir ve çıktıyı kaynak metinle karakter karakter doğrular. Metin çıkarma motoru ücretsiz, serbest lisanslıdır ve skill'den bağımsız da kullanılabilir.

*A Claude Code skill that converts text-layer, single-column PDFs into Markdown with a heading hierarchy, then verifies the output character by character against an independent text extraction. It ships its own permissively licensed text extraction engine, built on PDFium. The documentation and the tool's messages are in Turkish.*

- `SKILL.md` — ajanın izlediği adımlar (yokla → yolu seç → dönüştür → doğrula → gözle denetle → teslim et)
- `scripts/pdf2md.py` — `probe`, `convert`, `verify` alt komutları; `uv run` ile çalışır
- `scripts/pdfmotor.py` — metin çıkarma motoru: PDF sayfası → konumlu, punto ve kalınlık bilgili satır parçaları; `pyproject.toml` onu `pdfmotor` adıyla paketler
- `scripts/karsilastir.py` — `verify`ın karşılaştırması: eksik, fazla ve yeri değişmiş metni sayfasıyla bulur
- `tests/` — örnek PDF'lerini kendisi üreten testler

## Gereksinimler

- [uv](https://docs.astral.sh/uv/) — betiği çalıştırır; Python'u (3.10+) ve tek bağımlılığı (`pypdfium2`, yaklaşık 9 MB) kendisi kurar.
- `pdftotext` (poppler) — önerilir. `verify` çıktıyı onunla, yani dönüştürmede kullanılmayan ikinci bir motorla karşılaştırır. Yoksa yerleşik motora düşer; bu bağımsız bir denetim olmadığından sonuç en çok `KABUL EDİLEBİLİR` olur.

```bash
brew install uv poppler
```

Debian/Ubuntu'da `poppler-utils` paketi; uv için [kurulum sayfası](https://docs.astral.sh/uv/getting-started/installation/).

## Kurulum

```bash
git clone https://github.com/hasanimer/pdf-md-skill ~/.claude/skills/pdf-md
```

Claude Code'da "şu PDF'i Markdown'a çevir" demek yeterlidir; skill kendiliğinden devreye girer.

## Elle kullanım

```bash
uv run scripts/pdf2md.py probe belge.pdf
```

```bash
uv run scripts/pdf2md.py convert belge.pdf belge-md --split-level 2
```

```bash
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

- `probe` belgenin yapısını raporlar: başlık adayları ve önerilen düzeyleri, atılacak üst/altbilgiler, uyarılar ve `UYGUN` / `UYGUN DEĞİL` sonucu.
- `convert` klasöre `belge.md` ile `belge.rapor.json` yazar; `--split-level` verilirse `00-icindekiler.md` ve `bolumler/` altında bölüm dosyaları da üretir. Yeniden koşuda yalnız kendi yazdığı eski bölüm dosyalarını siler.
- `verify` Markdown'ı PDF'ten bağımsız çıkarılmış metinle karşılaştırır: `TAM EŞLEŞME`, `KABUL EDİLEBİLİR`, `SIRA FARKI` ya da `BAŞARISIZ`. Çıkış kodu ilk ikisinde 0, ötekilerde 1'dir. Her farkı sayfası ve çevresiyle gösterir.

Tüm seçenekler: `probe --help`, `convert --help`, `verify --help`.

## Motor

Dosya biçimini (sıkıştırma, şifreleme, yazı tipleri, bozuk dosyanın onarımı) Google'ın PDFium'u çözer. `pdfmotor.py` onun üstünde şunları yapar:

- harfleri taban çizgisine ve boşluklara göre satır parçalarına toplar; punto, kalın ve italik bilgisini harf düzeyinde verir,
- PDFium'un bıraktığı eksikleri giderir: gömülü olmayan yazı tiplerinde sessizce kaybolan `İ`, `ş`, `ğ` harfleri, satır sonu tiresi ve yumuşak tire ayrımı, satır sonu boşluğu, iki yarım kod olarak gelen matematik harfleri,
- doldurulmuş form alanlarını ve sayfaya yazılmış notları da sayfanın metni olarak okur,
- görünmez OCR katmanını, döndürülmüş metni, görselleri ve çizgili tabloları bildirir.

Başka bir projede yalnız motoru kullanmak için:

```bash
pip install git+https://github.com/hasanimer/pdf-md-skill
```

```python
from pdfmotor import Document

with Document("belge.pdf") as doc:
    for page in doc.pages():
        for piece in page.pieces:
            print(page.number, piece["size"], "".join(span["text"] for span in piece["spans"]))
```

Bütün işlevleri ve sınırları: [PAKET.md](PAKET.md).

## Kapsam

Yazı tipi boyutu ve kalınlığından başlık düzeyi çıkarır; düzeyi yer imlerinden, ondalık numaralardan (`2.1.3`) ve kanun düzeninden (kitap, kısım, bölüm) satır satır düzeltir. Satır sonlarında kırılmış metni paragrafa toplar, yinelenen üstbilgi/altbilgiyi, sayfa numaralarını ve içindekiler satırlarını atar. 1104 sayfalık bir karar derlemesini 4 çekirdekli makinede 9 saniyede dönüştürür, 18 saniyede doğrular.

Taranmış, çok sütunlu ve tablo yoğun belgeler kapsam dışıdır; `probe` bunları bildirir ve `SKILL.md` başka bir araca yönlendirir.

## Bilinen sınırlar

- Paragraf sınırları ve başlık düzeyleri sezgiseldir; `verify` yalnız metnin eksiksizliğini ölçer.
- Tablolar düz metne dönüşür, görseller aktarılmaz.
- Dipnotlar sayfadaki yerlerinde kalır: sayfa sonunda bölünen cümlenin iki yarısı arasına dipnot girebilir.
- Bölüm başındaki birkaç satır boyundaki ilk harf, satırlarının başına değil taban çizgisinin satırına düşer.
- PDF'te kapatılmış katmanlardaki (taslak notu gibi) metin de aktarılır; `verify` onu `FAZLA` diye gösterir.
- Dipnot işaretleri `<sup>` olur (`karar<sup>1</sup>`); öteki üst ve alt simgeler düz metin olarak satıra katılır (`H₂O` → `H2O`).
- Yan yazılmış metin aktarılmaz; `probe` ve `verify` sayfasıyla bildirir.
- OCR katmanlı taramalarda `verify` aktarımı ölçer, OCR'ın harfleri doğru okuyup okumadığını ölçmez.

## Testler

```bash
uv run tests/test_pdf2md.py
```

```bash
uv run tests/test_motor.py
```

Testler örnek PDF'leri PyMuPDF (AGPL-3.0) ile çizer. Bu yalnız test bağımlılığıdır; skill çalışırken kurulmaz ve kullanılmaz.

## Lisans

[MIT](LICENSE). Çalışma zamanındaki tek bağımlılık olan [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) (BSD-3-Clause / Apache-2.0) ve içindeki [PDFium](https://pdfium.googlesource.com/pdfium/) (BSD-3-Clause / Apache-2.0) ticari ve kapalı kaynak kullanıma da açıktır.
