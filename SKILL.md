---
name: pdf-md
description: Bir PDF'in tamamını başlık hiyerarşili Markdown dosyasına çevirir ve çıktıyı kaynak metinle karakter karakter doğrular; binlerce sayfalık dosyalarda da çalışır. Kullanıcı bir PDF'i (karar derlemesi, kitap, tez, mevzuat, rapor, sözleşme) Markdown'a, md'ye ya da düz metin dosyasına çevirmek; Obsidian, bilgi tabanı, RAG ya da bir LLM projesine yüklemek üzere hazırlamak; ya da uzun bir PDF'i başlıklarına göre Markdown bölüm dosyalarına ayırmak istediğinde kullan. Çıktısı yine PDF olan işler (sayfa bölme, birleştirme, form doldurma, imzalama) ve PDF'ten tek bir bilginin okunması genel pdf skill'inin işidir.
---

# PDF → Markdown

Tek betik, üç alt komut (`probe`, `convert`, `verify`). `<skill>` bu SKILL.md'nin bulunduğu klasördür:

```bash
uv run <skill>/scripts/pdf2md.py probe girdi.pdf
```

Betik yazı tipi boyutu ve kalınlığından başlık düzeyi çıkarır, satır sonlarında kırılmış metni paragrafa toplar, yinelenen üstbilgi/altbilgiyi atar. Yalnız **tek sütunlu, metin katmanlı** belgede doğru sonuç verir; uygunluğu `probe` söyler. Tüm seçenekler: `probe --help`, `convert --help`, `verify --help`.

## 1. Yokla

`probe` çıktısında şu satırlar karar verdirir:

- **Sonuç** ve **Uyarılar** — Sonuç `UYGUN` değilse Uyarılar satırındaki büyük harfli sözcük 2. adımdaki yolu seçer.
- **Başlık adayları** — her stilin (`16b` = 16 punto kalın) önerilen düzeyi ve ilk örnek satırı. Örnek gerçekten o düzeyde bir başlık mı? Kapak yazısı, imza bloğu ya da vurgu amaçlı kalın satır başlık sanılmışsa `--headings` ile düzelt (`22b=0` stili başlıktan çıkarır). `[yer imi]` işaretli düzeyler PDF'in kendi yer imlerinden gelir; onlara güven.
- **Yer imi** — ilk yer iminin sayfası gövdenin başladığı yerdir; öncesi kapaksa `--start-page` ile atla. Kapak atılınca önerilen düzeyler kayar: `probe`u aynı `--start-page` ile yeniden çalıştır.
- **Üst/altbilgi (atılacak)** — listede gövde ya da başlık satırı varsa `--keep '<regex>'` ile koru. **(şüpheli, ATILMADI)** listesinde gerçek bir üstbilgi varsa ya da hiç yakalanmamış bir altbilgi görüyorsan `--drop '<regex>'` ekle. `--drop` yalnız regex'in eşleştiği satırları atar.
- **İçindekiler** — noktalı içindekiler satırları atılır; yanlışsa (dizin, noktalı form) `--keep-toc`.

`probe` de `--start-page`, `--end-page`, `--headings`, `--drop`, `--keep` alır; verdiğin kararları onunla dene. Bu adım üç karar yazıldığında biter: her başlık stilinin düzeyi, sayfa aralığı, üst/altbilgi listesindeki her kalemin doğruluğu.

## 2. Yolu seç

| Uyarılar satırında | Yol |
|---|---|
| (Sonuç `UYGUN`) | 3. adım. Küçük harfli uyarılar (birkaç sayfada yan yana blok, görsel, döndürülmüş metin) kayıp bildirir: o sayfaları 5. adımda gözle denetle ve teslimde söyle. |
| `TARANMIŞ`, `KISMEN TARANMIŞ` | Marker ile dönüştür: `uvx --python 3.12 --from marker-pdf marker_single girdi.pdf --output_dir cikti`. İlk çalıştırmada birkaç GB model indirir; kullanıcıdan onay al. OCR'li çıktı `verify` ile denetlenemez (karşılaştırılacak metin katmanı yok): birkaç sayfayı PDF görüntüsüyle gözle karşılaştır ve kullanıcıya OCR hatası olabileceğini söyle. |
| `ÇOK SÜTUN`, `TABLO`, `SAĞDAN SOLA YAZI` | `uv run --no-project --with pymupdf4llm python -c "import pymupdf4llm,sys; open(sys.argv[2],'w',encoding='utf-8').write(pymupdf4llm.to_markdown(sys.argv[1]))" girdi.pdf cikti.md`, sonra `verify cikti.md girdi.pdf`. Bu yolda rapor dosyası olmadığından çıktı PDF'in tamamıyla karşılaştırılır; aracın attığı ya da yeniden biçimlediği kısımlar (üst/altbilgi, tablo çizgileri) fark olarak görünebilir, zararsızdır. |
| `BOŞ` | Belgede metin de görsel de yok; kullanıcıya bildir. |

## 3. Dönüştür

```bash
uv run <skill>/scripts/pdf2md.py convert girdi.pdf <pdf-klasörü>/<pdf-adı>-md [seçenekler]
```

Klasöre `<ad>.md`, `<ad>.rapor.json` ve `--split-level` verildiyse `00-icindekiler.md` + `bolumler/` yazılır; aynı adlı dosyaların üzerine yazar. 1. adımda `probe`a verdiğin seçenekleri aynen ver.

| Seçenek | Ne zaman |
|---|---|
| `--split-level N` | Tek dosya 2 MB'ı aşıyorsa ya da kullanıcı bölüm bölüm çalışacaksa. N, dosya sayısını onlarla sınırlı tutan en derin düzeydir |
| `--strip-colon` | Başlıklar `:` ile bitiyorsa (karar künyeleri) |
| `--page-markers` | Kullanıcı sayfa numarasına atıf yapacaksa (`<!-- s. N -->` ekler) |
| `--dehyphenate` | Belge satır sonunda heceden bölüyorsa (`dava-` / `lının`). Varsayılan tireyi korur, çünkü `tehir-i` gibi gerçek tireler de satır sonuna düşer |
| `--para-mode space\|margin\|gap` | Paragraflar yanlış birleşiyor ya da bölünüyorsa (5. adım) |
| `--raw-text` | Çıktı yalnız makineye gidecekse: kaçış işareti ve `**kalın**` üretmez |
| `--title "…"` | `probe`da `Başlık: -` ise |

Bu adım iki denetim tuttuğunda biter: "Başlık eşlemi" satırı 1. adımdaki kararlarınla aynı; yer imi varsa, yer imli düzeylerin başlık sayıları toplamı "aralıktaki yer imi" sayısına eşit ya da farkı açıklayabiliyorsun.

## 4. Doğrula

```bash
uv run <skill>/scripts/pdf2md.py verify <çıktı>/<ad>.md girdi.pdf
```

Ana `<ad>.md` dosyasını `pdftotext` ile çıkarılmış metinle, boşluklar atılarak karakter karakter karşılaştırır. Bu adım `TAM EŞLEŞME` ile ya da `KABUL EDİLEBİLİR` sonucunda `--show`u fark sayısına çıkarıp listelenen **her** farkı açıkladığında biter.

- "Bilerek atılan, karşılaştırma dışı" satırını oku: orada sayılan üst/altbilgi ve `--drop` kalemleri gerçekten atılması gereken satırlar mı? Atılan satırlar fark olarak görünmez; bu satır tek denetim noktasıdır.
- Zararsız fark: yumuşak tirenin `-` olarak görünmesi, madde imi karakterleri.
- `(yer değiştirmiş)` işaretli fark: aynı metin iki tarafta da var, yeri farklı. Birkaç karakterlikse (başka yazı tipiyle basılmış `₺`, Romen rakamı) zararsızdır: Markdown görsel sırayı izler, başvuru metni simgeyi satır sonuna atar. Bir yerini Markdown'da okuyup doğrula.
- `SIRA FARKI` ya da iç içe geçmiş bloklar: belge çok sütunludur; 2. adımdaki `ÇOK SÜTUN` yoluna geç.
- `BAŞARISIZ`: nedeni bulunmadan teslim edilmez.

## 5. Gözle denetle

Paragraf sınırları, başlık düzeyleri ve sözcük arası boşluklar sezgiseldir; `verify` bunları ölçmez, sen ölçersin. Markdown'dan üç kesit oku: baş taraf, bir bölüm geçişi, ortalardan rastgele bir yer; `probe`un uyardığı sayfalar varsa onları da.

- Cümle ortasında biten ya da küçük harfle başlayan paragraf (fazla bölünme): kip `margin` ya da `space` ise `gap`, `gap` ise `margin` dene.
- Birkaç paragrafın tek blokta birleşmesi: öbür kipleri dene.
- Başlık olmuş gövde satırı ya da gövdede kalmış başlık: `--headings`.
- Yapışık sözcükler ya da tek sözcüklük paragraflar: betik hatasıdır, kullanıcıya bildir.

Seçenek değiştirdiysen 3–4. adımları yinele.

## 6. Teslim et

Kullanıcıya söyle: üretilen dosyalar, başlık ve paragraf sayıları, `verify` sonucu ve açıkladığın farklar, paragraf sınırlarının sezgisel olduğu, aktarılmayan içerik (tablo, görsel, döndürülmüş metin, yalnız görsel sayfalar). Çıktı klasörünü açılabilir bağlantıyla ver.
