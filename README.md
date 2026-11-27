# pdf-md

Claude Code skill'i: metin katmanlı, tek sütunlu PDF'leri başlık hiyerarşili Markdown'a çevirir ve çıktıyı kaynak metinle karakter karakter doğrular.

*A Claude Code skill that converts text-layer, single-column PDFs into Markdown with a heading hierarchy, then verifies the output character by character against an independent text extraction. The documentation and the tool's messages are in Turkish.*

- `SKILL.md` — ajanın izlediği adımlar (yokla → yolu seç → dönüştür → doğrula → gözle denetle → teslim et)
- `scripts/pdf2md.py` — `probe`, `convert`, `verify` alt komutları; tek dosya, `uv run` ile çalışır
- `tests/test_pdf2md.py` — örnek PDF'lerini kendisi üreten uçtan uca testler

## Gereksinimler

- [uv](https://docs.astral.sh/uv/) — betiği çalıştırır, Python'u (3.10+) ve tek bağımlılığı (PyMuPDF) kendisi kurar.
- `pdftotext` (poppler) — önerilir. `verify` çıktıyı onunla, yani dönüştürmede kullanılmayan ikinci bir motorla karşılaştırır. Yoksa PyMuPDF'e düşer ve bunu çıktıda belirtir.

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
uv run scripts/pdf2md.py convert belge.pdf belge-md --split-level 2
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

- `probe` belgenin yapısını raporlar: başlık adayları ve önerilen düzeyleri, atılacak üst/altbilgiler, uyarılar ve `UYGUN` / `UYGUN DEĞİL` sonucu.
- `convert` klasöre `belge.md` ile `belge.rapor.json` yazar; `--split-level` verilirse `00-icindekiler.md` ve `bolumler/` altında bölüm dosyaları da üretir.
- `verify` Markdown'ı PDF'ten bağımsız çıkarılmış metinle karşılaştırır: `TAM EŞLEŞME`, `KABUL EDİLEBİLİR`, `SIRA FARKI` ya da `BAŞARISIZ`. Çıkış kodu ilk ikisinde 0, ötekilerde 1'dir.

Tüm seçenekler: `probe --help`, `convert --help`, `verify --help`.

## Kapsam

Yazı tipi boyutu ve kalınlığından başlık düzeyi çıkarır (yer imleri varsa onlarla kalibre eder), satır sonlarında kırılmış metni paragrafa toplar, yinelenen üstbilgi/altbilgiyi ve içindekiler satırlarını atar. 6103 sayfalık bir karar derlemesini 45 saniyede dönüştürür.

Taranmış, çok sütunlu ve tablo yoğun belgeler kapsam dışıdır; `probe` bunları bildirir ve `SKILL.md` Marker ya da pymupdf4llm yoluna yönlendirir.

## Bilinen sınırlar

- Paragraf sınırları ve başlık düzeyleri sezgiseldir; `verify` yalnız metnin eksiksizliğini ölçer.
- Tablolar düz metne dönüşür, görseller aktarılmaz.
- Üst ve alt simgeler (dipnot işaretleri, `x²`) düz metin olarak satıra katılır: `karar¹` → `karar1`.

## Testler

```bash
uv run tests/test_pdf2md.py
```

## Lisans

[MIT](LICENSE). Betik çalışırken [PyMuPDF](https://pymupdf.readthedocs.io/)'i kurar ve kullanır; PyMuPDF AGPL-3.0 ile lisanslıdır ve bu depoda dağıtılmaz. Betiği kendi ürününüze gömecekseniz PyMuPDF'in lisans koşullarına bakın.
