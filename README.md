# pdf-md

Claude Code skill'i: metin katmanlı, tek sütunlu PDF'leri başlık hiyerarşili Markdown'a çevirir ve çıktıyı kaynak metinle karakter karakter doğrular.

- `SKILL.md` — ajanın izlediği adımlar (yokla → yolu seç → dönüştür → doğrula → gözle denetle → teslim et)
- `scripts/pdf2md.py` — `probe`, `convert`, `verify` alt komutları; `uv run` ile çalışır, bağımlılığı (PyMuPDF) kendisi kurar. Doğrulama için `pdftotext` (poppler) önerilir.

## Kurulum

```bash
git clone https://github.com/hasanimer/pdf-md-skill ~/.claude/skills/pdf-md
```

## Elle kullanım

```bash
uv run scripts/pdf2md.py probe belge.pdf
uv run scripts/pdf2md.py convert belge.pdf belge-md --split-level 2
uv run scripts/pdf2md.py verify belge-md/belge.md belge.pdf
```

## Kapsam

Yazı tipi boyutu ve kalınlığından başlık düzeyi çıkarır (yer imleri varsa onlarla kalibre eder), satır sonlarında kırılmış metni paragrafa toplar, yinelenen üstbilgi/altbilgiyi atar. 6103 sayfalık bir karar derlemesini 45 saniyede dönüştürür.

Taranmış, çok sütunlu ve tablo yoğun belgeler kapsam dışıdır; `probe` bunları bildirir ve `SKILL.md` Marker ya da pymupdf4llm yoluna yönlendirir.

## Bilinen sınırlar

- Paragraf sınırları ve başlık düzeyleri sezgiseldir; `verify` yalnız metnin eksiksizliğini ölçer.
- Tablolar düz metne dönüşür, görseller aktarılmaz.
- Üst simge (dipnot işareti) içeren bazı Chrome üretimi PDF'lerde `verify` fark bildiriyor; inceleniyor.
