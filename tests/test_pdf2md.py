# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24.3,<2", "pypdfium2>=5,<6"]
# ///
"""pdf2md.py için uçtan uca testler. Örnek PDF'leri kendisi üretir.

Çalıştırma: uv run tests/test_pdf2md.py
PyMuPDF yalnız örnek PDF'leri çizmek içindir; betik onu kullanmaz. pdftotext (poppler) kuruluysa çıktı onunla
doğrulanır.
"""
import concurrent.futures, json, os, shutil, subprocess, sys, tempfile, traceback

import pymupdf

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "pdf2md.py")
PARA = ("Mahkemece yapılan yargılama sonunda, davacının talebinin kısmen kabulüne karar verilmiş; hüküm, "
        "taraf vekillerince süresi içinde temyiz edilmiştir. Dosyadaki yazılara, kararın dayandığı delillerle "
        "kanuni gerektirici sebeplere göre yerinde görülmeyen temyiz itirazlarının reddi gerekmiştir. ")


def run(*args, ok=True, env=None):
    res = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, encoding="utf-8", env=env)
    out = res.stdout + res.stderr
    assert (res.returncode == 0) == ok, f"{args}: çıkış kodu {res.returncode}\n{out}"
    return out


def story_pdf(path, html, header=None, footer=None, bookmarks=True):
    """HTML'i A4 sayfalara döker; isteğe bağlı üstbilgi/altbilgi ve yer imleri ekler."""
    raw = path + ".tmp"
    story, writer = pymupdf.Story(html), pymupdf.DocumentWriter(raw)
    more = 1
    while more:
        dev = writer.begin_page(pymupdf.Rect(0, 0, 595, 842))
        more, _ = story.place(pymupdf.Rect(72, 90, 523, 750))
        story.draw(dev)
        writer.end_page()
    writer.close()
    doc, toc = pymupdf.open(raw), []
    for i, page in enumerate(doc, 1):
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                size = line["spans"][0]["size"]
                if size > 13:
                    toc.append([1 if size > 17 else 2, "".join(s["text"] for s in line["spans"]).strip(), i])
        if header:
            page.insert_text((72, 50), header, fontsize=9)
        if footer:
            page.insert_text((280, 800), footer.format(i=i, n=len(doc)), fontsize=9)
    if bookmarks:
        doc.set_toc(toc)
    doc.save(path)
    doc.close()
    os.remove(raw)
    return path


def basic_html(sections=6):
    html = ("<style>body{font-family:serif;font-size:11pt;text-align:justify} h1{font-size:18pt} "
            "h2{font-size:14pt} p{margin:0 0 8pt 0}</style><h1>BİRİNCİ BÖLÜM: Genel Hükümler</h1>")
    for i in range(1, sections + 1):
        html += (f"<h2>Karar {i}: Tazminat *özel* [not] a_b #</h2><p>{PARA * 3}</p>"
                 f"<p>1. Rakamla başlar; <b>kalın</b> ve <i>italik</i> içerir; 5 &lt; 7, a*b = c_d, `kod`. {PARA}</p>"
                 f"<p># Diyez ile başlar. {PARA}</p><p>- Tire ile başlar. {PARA * 2}</p>"
                 "<ul><li>Birinci madde kısa.</li><li>İkinci madde biraz daha uzun bir metindir.</li></ul>"
                 f"<p>&gt; Büyüktür ile başlar. {PARA * 4}</p>")
    return html


def test_roundtrip(tmp):
    """Başlık, liste, kaçış gerektiren karakterler, üst/altbilgi: çıktı kaynakla birebir eşleşir."""
    pdf = story_pdf(os.path.join(tmp, "temel.pdf"), basic_html(), "KARAR DERGISI", "Sayfa {i} / {n}")
    out = run("probe", pdf)
    assert "UYGUN" in out and "DEĞİL" not in out, out
    assert "18b → 1 [yer imi]" in out and "14b → 2 [yer imi]" in out, out
    out = run("convert", pdf, os.path.join(tmp, "temel-md"))
    assert "h1: 1, h2: 6" in out and "liste maddesi: 12" in out, out
    md = open(os.path.join(tmp, "temel-md", "temel.md"), encoding="utf-8").read()
    assert "# BİRİNCİ BÖLÜM: Genel Hükümler" in md
    assert r"## Karar 1: Tazminat \*özel\* \[not] a_b \#" in md
    assert "\n1\\. Rakamla başlar; **kalın** ve *italik* içerir" in md and "\n\\# Diyez" in md and "\n\\- Tire" in md
    assert "KARAR DERGISI" not in md and "Sayfa 1 / " not in md
    assert "TAM EŞLEŞME" in run("verify", os.path.join(tmp, "temel-md", "temel.md"), pdf)


def test_options(tmp):
    """--raw-text, --split-level, --page-markers, sayfa aralığı."""
    pdf = story_pdf(os.path.join(tmp, "secenek.pdf"), basic_html(), "KARAR DERGISI", "Sayfa {i} / {n}")
    raw = os.path.join(tmp, "ham")
    run("convert", pdf, raw, "--raw-text")
    md = open(os.path.join(raw, "secenek.md"), encoding="utf-8").read()
    assert "\\" not in md and "**" not in md
    assert "TAM EŞLEŞME" in run("verify", os.path.join(raw, "secenek.md"), pdf)   # "# " ile başlayan gövde dahil
    split = os.path.join(tmp, "bolunmus")
    assert "Bölünmüş     : 6 dosya" in run("convert", pdf, split, "--split-level", "2", "--page-markers",
                                           "--strip-colon")
    index = open(os.path.join(split, "00-icindekiler.md"), encoding="utf-8").read()
    assert "\n- BİRİNCİ BÖLÜM: Genel Hükümler\n  - [Karar 1" in index, index
    parts = sorted(os.listdir(os.path.join(split, "bolumler")))
    assert len(parts) == 6 and parts[0].startswith("01-01-karar-1"), parts
    assert "<!-- s. 1 -->" in open(os.path.join(split, "secenek.md"), encoding="utf-8").read()
    assert "TAM EŞLEŞME" in run("verify", os.path.join(split, "secenek.md"), pdf)
    run("convert", pdf, split, "--split-level", "1")          # eski bölüm dosyaları temizlenir
    assert len(os.listdir(os.path.join(split, "bolumler"))) == 1
    part = os.path.join(tmp, "aralik")
    run("convert", pdf, part, "--start-page", "2", "--end-page", "3")
    assert "sayfa 2–3" in run("verify", os.path.join(part, "secenek.md"), pdf)
    report = json.load(open(os.path.join(part, "secenek.rapor.json"), encoding="utf-8"))
    assert report["first_page"] == 2 and report["last_page"] == 3


def test_browser_print(tmp):
    """Tarayıcı çıktısı: gövdeye yapışık üstbilgi ve altbilginin üstüne binen artık dipnot işareti.

    Chrome, sayfa sonunda kesilen satırın üst simgesini önceki sayfanın dibine de çizer. Bu işaret
    altbilgi satırına katılırsa altbilgi sayfadan sayfaya değişir ve atılamaz.
    """
    doc = pymupdf.open()
    for pno in range(1, 7):
        page = doc.new_page(width=595, height=842)
        page.insert_text((24, 22.5), "27.11.2026 13:07", fontsize=8)
        for row in range(42):
            page.insert_text((34, 39.8 + 17.25 * row), f"Sayfa {pno} gövde satırı {row}: " + PARA[:70], fontsize=11)
        page.insert_text((237, 770), str(40 + pno), fontsize=10)          # artık üst simge
        page.insert_text((24, 774.8), "https://ornek.example/kararlar/derleme?kaynak=deneme&sayfa=uzun-bir-adres"
                         "-ve-daha-da-uzun-bir-devam-ve-sonuna-kadar-uzayan-bir-sorgu-parametresi-daha",
                         fontsize=6)                                       # 120 karakterden uzun altbilgi
        page.insert_text((560, 774.8), f"{pno}/6", fontsize=6)
    pdf = os.path.join(tmp, "tarayici.pdf")
    doc.save(pdf)
    out = run("convert", pdf, os.path.join(tmp, "tarayici-md"))
    assert "üst/altbilgi 18," in out and "ornek.example" in out, out    # üstbilgi, altbilgi, artık işaret ×6
    md = open(os.path.join(tmp, "tarayici-md", "tarayici.md"), encoding="utf-8").read()
    assert "27.11.2026" not in md and "ornek.example" not in md, md[-400:]
    assert "TAM EŞLEŞME" in run("verify", os.path.join(tmp, "tarayici-md", "tarayici.md"), pdf)


def test_heading_after_page_break(tmp):
    """Sayfa başındaki başlık, önceki sayfanın sağ kenara dayanan son satırına eklenmez."""
    doc, line = pymupdf.open(), "Dava konusu olayda mahkemece verilen karar usul ve yasaya uygundur"
    for pno in range(3):
        page = doc.new_page(width=595, height=842)
        y = 120
        if pno:
            page.insert_text((72, y), f"{pno}. YENI BOLUM", fontsize=14, fontname="hebo")
            y += 30
        for row in range(40):
            page.insert_text((72, y + 14 * row), line + ("." if row == 39 else ","), fontsize=11)
    pdf = os.path.join(tmp, "sayfa-basi.pdf")
    doc.save(pdf)
    out = run("convert", pdf, os.path.join(tmp, "sayfa-basi-md"))
    assert "h1: 2" in out and "paragraf kipi: margin" in out, out
    md = open(os.path.join(tmp, "sayfa-basi-md", "sayfa-basi.md"), encoding="utf-8").read()
    assert "\n\n# 1. YENI BOLUM\n\n" in md and "\n\n# 2. YENI BOLUM\n\n" in md, md[:300]


def body_pages(tmp, name, pages=6, top=150, rows=40, footer=True, extra=None):
    """Düz gövdeli sayfalar; extra(page, pno) her sayfaya ek çizim yapar."""
    doc = pymupdf.open()
    for pno in range(1, pages + 1):
        page = doc.new_page(width=595, height=842)
        for row in range(rows):
            page.insert_text((72, top + 14 * row), "Dava konusu olayda mahkemece verilen karar usul ve yasaya "
                             "uygundur" + ("." if row == rows - 1 and pno == pages else ","), fontsize=11)
        if footer:
            page.insert_text((290, 800), str(pno), fontsize=9)
        if extra:
            extra(page, pno)
    path = os.path.join(tmp, name + ".pdf")
    doc.save(path)
    return path, os.path.join(tmp, name + "-md"), os.path.join(tmp, name + "-md", name + ".md")


def test_chapter_number_is_not_page_number(tmp):
    """Başlığının üstündeki iri bölüm numarası, altbilgideki sayfa numaralarıyla birlikte atılmaz."""
    def chapter(page, pno):
        if pno in (1, 4):
            page.insert_text((72, 90), str(1 + pno // 4), fontsize=28, fontname="hebo")
            page.insert_text((72, 118), "Giris" if pno == 1 else "Yontem ve Veri", fontsize=16, fontname="hebo")
    pdf, out, md = body_pages(tmp, "bolum-no", extra=chapter)
    assert "üst/altbilgi 6," in run("convert", pdf, out)
    text = open(md, encoding="utf-8").read()
    assert "# 1\n\n## Giris" in text and "# 2\n\n## Yontem ve Veri" in text, text[:200]


def test_two_size_header(tmp):
    """Puntoları farklı iki satırlık üstbilgi bütün olarak atılır."""
    def header(page, pno):
        page.insert_text((72, 40), "ACME HOLDING A.S.", fontsize=10, fontname="hebo")
        page.insert_text((72, 51), "Belge No: 2024/17 - Gizli", fontsize=8)
    pdf, out, md = body_pages(tmp, "iki-satir", top=110, rows=30, extra=header)
    res = run("convert", pdf, out)
    assert "üst/altbilgi 18," in res and "paragraf: 1 " in res, res
    assert "Belge No" not in open(md, encoding="utf-8").read()


def test_larger_line_inside_paragraph(tmp):
    """Paragraf ortasındaki bir punto büyük satır başlık olmaz, paragrafı bölmez."""
    doc = pymupdf.open()
    for pno in range(3):
        page = doc.new_page(width=595, height=842)
        for row in range(30):
            text, size = "Dava konusu olayda mahkemece verilen karar usul ve yasaya uygundur,", 11
            if row == 10:
                text, size = "QUOD ERAT DEMONSTRANDUM IPSO FACTO LOREM IPSUM DOLOR SIT AMET CONS", 12
            page.insert_text((72, 110 + 14 * row), text, fontsize=size)
    pdf = os.path.join(tmp, "buyuk-satir.pdf")
    doc.save(pdf)
    res = run("convert", pdf, os.path.join(tmp, "buyuk-satir-md"))
    assert "Başlıklar    : yok" in res and "paragraf: 1 " in res, res


def test_superscript_over_whole_line(tmp):
    """Tek parça çizilmiş satırın boşluğuna sonradan basılan dipnot işareti satırı parçalamaz."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    width = pymupdf.get_text_length("Mahkeme bu gorusu benimsemistir", fontsize=11)
    for i in range(8):
        y = 100 + 15 * i
        page.insert_text((72, y), f"Mahkeme bu gorusu benimsemistir   ve karar bu yonde kurulmustur efendim {i}",
                         fontsize=11)
        page.insert_text((72 + width + 0.5, y - 4), str(i + 1), fontsize=7)
    pdf = os.path.join(tmp, "ust-simge.pdf")
    doc.save(pdf)
    res = run("convert", pdf, os.path.join(tmp, "ust-simge-md"))
    assert "paragraf: 1 " in res and "üst/altbilgi 0," in res, res


def test_offset_columns_detected(tmp):
    """Taban çizgileri hizalanmayan iki sütun da çok sütun olarak bildirilir; tek sütun bildirilmez."""
    doc = pymupdf.open()
    for pno in range(3):
        page = doc.new_page(width=595, height=842)
        for row in range(40):
            page.insert_text((72, 100 + 14 * row), "Sol sutunda duran bir satir metni", fontsize=10)
            page.insert_text((320, 107 + 14 * row), "Sag sutunda duran baska bir metin", fontsize=10)
    pdf = os.path.join(tmp, "sutun.pdf")
    doc.save(pdf)
    out = run("probe", pdf)
    assert "ÇOK SÜTUN" in out and "UYGUN DEĞİL" in out, out
    single, _, _ = body_pages(tmp, "tek-sutun")
    assert "ÇOK SÜTUN" not in run("probe", single)


def test_foreign_markdown(tmp):
    """Başka aracın Markdown'u: etiketler soyulur; '<i' içeren düz metin ve yalın '*' korunur."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    lines = ["Kosul 0 <i ve i <n ise dongu surer.", "Carpim 5 * 3 = 15 eder ve karar1 budur.", "Sonuc x > 0 olur."]
    for i, line in enumerate(lines):
        page.insert_text((72, 100 + 30 * i), line, fontsize=11)
    pdf = os.path.join(tmp, "yabanci.pdf")
    doc.save(pdf)
    md = os.path.join(tmp, "yabanci.md")
    open(md, "w", encoding="utf-8").write("Kosul 0 <i ve i <n ise dongu surer.\n\nCarpim 5 * 3 = 15 eder ve "
                                          "**karar**<sup>1</sup> budur.<br>\n\nSonuc x > 0 olur.\n")
    assert "TAM EŞLEŞME" in run("verify", md, pdf)


def test_verify_without_pdftotext(tmp):
    """pdftotext yokken yerleşik motorla karşılaştırılır, ama "TAM EŞLEŞME" denmez."""
    pdf = story_pdf(os.path.join(tmp, "yedek.pdf"), basic_html(), "KARAR DERGISI", "Sayfa {i} / {n}")
    out = os.path.join(tmp, "yedek-md")
    run("convert", pdf, out, "--start-page", "2", "--end-page", "3")
    env = dict(os.environ, PATH=os.path.join(tmp, "bos-yol"))
    res = run("verify", os.path.join(out, "yedek.md"), pdf, env=env)
    assert "bağımsız denetim değil" in res and "0 parça, 0 karakter" in res, res
    assert "KABUL EDİLEBİLİR" in res and "fark oranı %0.0000" in res, res      # bağımsız değil: TAM denmez


def test_unsuitable_and_errors(tmp):
    """Boş, taranmış, parolalı, bozuk girdiler ve geçersiz seçenekler anlaşılır hata verir."""
    empty = os.path.join(tmp, "bos.pdf")
    doc = pymupdf.open()
    doc.new_page()
    doc.save(empty)
    assert "BOŞ" in run("probe", empty)
    assert "metin bulunamadı" in run("convert", empty, os.path.join(tmp, "x"), ok=False)
    scan = os.path.join(tmp, "taranmis.pdf")
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100))
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(scan)
    assert "TARANMIŞ" in run("probe", scan)
    locked = os.path.join(tmp, "parolali.pdf")
    doc.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
    assert "parola korumalı" in run("probe", locked, ok=False)
    broken = os.path.join(tmp, "bozuk.pdf")
    open(broken, "wb").write(b"pdf degil")
    assert "PDF açılamadı" in run("probe", broken, ok=False)
    assert "dosya bulunamadı" in run("probe", os.path.join(tmp, "yok.pdf"), ok=False)
    pdf = story_pdf(os.path.join(tmp, "kisa.pdf"), basic_html(1))
    assert "sayfa aralığı geçersiz" in run("probe", pdf, "--start-page", "9", ok=False)
    assert "--drop deseni geçersiz" in run("probe", pdf, "--drop", "(", ok=False)
    assert "--headings ögesi" in run("probe", pdf, "--headings", "14b=7", ok=False)
    md = os.path.join(tmp, "eksik.md")
    open(md, "w", encoding="utf-8").write("# BİRİNCİ BÖLÜM: Genel Hükümler\n\nYalnız bu kadar.\n")
    assert "BAŞARISIZ" in run("verify", md, pdf, ok=False)      # eksik çıktı yakalanır, çıkış kodu 1


# ---- Türkçe harfli, gömülü yazı tipli çizim -----------------------------------------------------------------

DOLU = "Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun görülmüş,"      # 11 puntoda tam satır
FONTS = {}


def put(page, x, y, text, size=11, font="helv", hidden=False):
    if font not in FONTS:
        FONTS[font] = pymupdf.Font(font)
    writer = pymupdf.TextWriter(page.rect)
    writer.append((x, y), text, font=FONTS[font], fontsize=size)
    writer.write_text(page, render_mode=3 if hidden else 0)


def width_of(text, size=11, font="helv"):
    return pymupdf.Font(font).text_length(text, fontsize=size)


def draw_pdf(tmp, name, pages, draw, toc=None, finish=None):
    """draw(page, sayfa no) ile çizilen belge. Dönen: (pdf, çıktı klasörü, Markdown yolu)."""
    doc = pymupdf.open()
    for pno in range(1, pages + 1):
        draw(doc.new_page(width=595, height=842), pno)
    if toc:
        doc.set_toc(toc)
    if finish:
        finish(doc)
    path = os.path.join(tmp, name + ".pdf")
    doc.save(path)
    return path, os.path.join(tmp, name + "-md"), os.path.join(tmp, name + "-md", name + ".md")


def body(page, top=100, rows=40, step=14, last="uygun bulunmuştur."):
    for row in range(rows):
        put(page, 72, top + step * row, last if row == rows - 1 else DOLU)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def converted(files, *options):
    pdf, out, md = files
    res = run("convert", pdf, out, *options)
    return res, read(md)


def exact(files, verdict="TAM EŞLEŞME"):
    res = run("verify", files[2], files[0])
    assert verdict in res, res
    return res


# ---- üstbilgi, altbilgi, içindekiler ------------------------------------------------------------------------

def test_case_number_at_page_top_is_kept(tmp):
    """Sayfa başına düşen karar künyesi üstbilgi değildir; atılmaz, şüpheli diye bildirilir."""
    cases = ["E. 2019/7 K. 2020/9", "E. 2018/412 K. 2019/88", "E. 2020/3 K. 2021/140", "E. 2017/951 K. 2018/2",
             "E. 2021/66 K. 2022/31", "E. 2016/80 K. 2017/402"]

    def page(p, pno):
        put(p, 72, 60, cases[pno - 1])
        body(p)
        put(p, 290, 805, str(pno), 9)
    files = draw_pdf(tmp, "kunye", 6, page)
    assert "ATILMADI" in run("probe", files[0])
    res, md = converted(files)
    assert all(case in md for case in cases) and "üst/altbilgi 6," in res, res
    exact(files)


def test_signature_line_is_kept(tmp):
    """Her kararın sonunda yinelenen imza satırı altbilgi değildir."""
    def page(p, pno):
        body(p, rows=38)
        put(p, 72, 690, "Başkan          Üye          Üye")
        put(p, 290, 805, str(pno), 9)
    res, md = converted(draw_pdf(tmp, "imza", 6, page))
    assert md.count("Başkan Üye Üye") == 6 and "üst/altbilgi 6," in res, res


def test_page_numbers_away_from_edge(tmp):
    """Geniş kenar boşluklu dergide sayfa numarası da, dipnota yapışık duran numara da, "iv" de atılır."""
    def journal(p, pno):
        body(p, top=150, rows=36)
        put(p, 290, 690, str(100 + pno), 9)
    files = draw_pdf(tmp, "dergi", 6, journal)
    assert "üst/altbilgi 6," in converted(files)[0]
    exact(files)

    def thesis(p, pno):
        body(p, rows=44)
        put(p, 72, 730, f"Dipnot metni sayfa {'abcdefgh'[pno - 1]} için yazılmış uzunca bir kaynak gösterimidir.", 9)
        put(p, 290, 741, ["i", "ii", "iii", "iv", "1", "2", "3", "4"][pno - 1], 11)
    files = draw_pdf(tmp, "tez", 8, thesis)
    res, md = converted(files)
    assert "üst/altbilgi 8," in res and "\niv\n" not in md and "\n4\n" not in md, res
    exact(files)


def test_reordered_header_fields(tmp):
    """Üstbilginin alanlarını pdftotext başka sırada yazsa da atılan satır karşılaştırmadan düşülür."""
    def page(p, pno):
        put(p, 480, 50, f"Yıl {2020 + pno}", 9)
        put(p, 72, 50.6, "YILMAZ", 9)
        put(p, 250, 50.3, "AÜHFD", 9)
        body(p)
    files = draw_pdf(tmp, "alanlar", 6, page)
    assert "üst/altbilgi 6," in converted(files)[0]
    exact(files)


def test_contents_and_fee_schedule(tmp):
    """İçindekiler atılır; noktalı ücret tarifesi içindekiler sanılmaz. Gövdede geçmeyen satır verify'da uyarıdır."""
    titles = ["Genel Hükümler", "Tanımlar", "Yetki", "Usul", "Başvuru", "Son Hükümler"]
    fees = [("Sözlü danışma", 1500), ("Yazılı danışma", 900), ("Dilekçe yazımı", 2500), ("İhtarname", 700),
            ("Sözleşme", 4000), ("Tüzük", 1200), ("Vekâletname", 300)]

    def page(p, pno):
        if pno == 1:
            for i, t in enumerate(titles):
                put(p, 72, 120 + 16 * i, f"{t} {'.' * 60} {i + 2}")
        elif pno == 8:
            for i, (t, n) in enumerate(fees):
                put(p, 72, 120 + 16 * i, f"{t} {'.' * 60} {n}")
        else:
            put(p, 72, 90, titles[pno - 2], 14, "hebo")
            body(p, top=120, rows=30)
    files = draw_pdf(tmp, "tarife", 8, page)
    res, md = converted(files)
    assert "içindekiler 6," in res and all(t in md for t, _ in fees), res
    exact(files)

    def only_list(p, pno):
        for i in range(8):
            if pno == 1:
                put(p, 72, 120 + 16 * i, f"Ek belge {'abcdefgh'[i]} {'.' * 60} {1 + i // 3}")
        if pno > 1:
            body(p)
    files = draw_pdf(tmp, "liste", 3, only_list)
    converted(files)
    assert "--keep-toc?" in exact(files, "KABUL EDİLEBİLİR")


# ---- başlık düzeyleri ---------------------------------------------------------------------------------------

def test_bookmarks_set_level_per_line(tmp):
    """Aynı stildeki iki başlığa yer imi farklı düzey veriyorsa düzey satırdan alınır; sarılmış başlık tek kalır."""
    toc, heads = [], ["Giriş", "Uygulanacak hukukun belirlenmesinde esas alınan bağlama kuralları ve",
                      "Yetki", "Tenfiz", "Tanıma", "Sonuç"]

    def page(p, pno):
        put(p, 72, 90, heads[pno - 1], 13, "hebo")
        if pno == 2:
            put(p, 72, 106, "bunların istisnaları", 13, "hebo")
        body(p, top=140, rows=30)
        toc.append([1 if pno in (1, 3, 6) else 2, heads[pno - 1] + (" bunların istisnaları" if pno == 2 else ""), pno])
    files = draw_pdf(tmp, "yerimi", 6, page, toc)
    _, md = converted(files)
    assert "\n# Yetki\n" in md and "\n## Tenfiz\n" in md and "\n# Sonuç\n" in md, md[:600]
    assert "\n## " + heads[1] + " bunların istisnaları\n" in md, md[:1500]
    exact(files)


def test_decimal_numbers_set_level(tmp):
    """Hepsi aynı stilde yazılmış numaralı başlıklarda düzeyi numaranın derinliği verir."""
    heads = ["1. Kavram", "1.1. Tanım", "1.1.1. Dar anlam", "1.1.2. Geniş anlam", "1.2. Tarihçe", "2. Uygulama"]

    def page(p, pno):
        put(p, 72, 90, heads[pno - 1], 11, "hebo")
        body(p, top=120, rows=30)
    files = draw_pdf(tmp, "numara", 6, page)
    _, md = converted(files)
    assert "\n## 1.1. Tanım\n" in md or "\n# 1.1. Tanım\n" in md, md[:300]
    depth = {h: next(len(ln.split(" ")[0]) for ln in md.split("\n") if ln.lstrip("# ") == h) for h in heads[1:5]}
    assert depth[heads[1]] == depth[heads[4]] == depth[heads[2]] - 1 == depth[heads[3]] - 1, depth
    exact(files)


def test_statute_units(tmp):
    """Kanunda ortalı kısım/bölüm satırları gövdeyle aynı puntoda da olsa başlıktır, madde adı altlarında kalır."""
    units = {1: ("BİRİNCİ KISIM", "Genel Hükümler"), 3: ("İKİNCİ KISIM", "Kişiler"), 5: ("ÜÇÜNCÜ KISIM", "Son Hükümler")}

    def page(p, pno):
        y = 90
        for text in units.get(pno, ()):
            put(p, 72 + (width_of(DOLU) - width_of(text)) / 2, y, text)
            y += 16
        for i in range(3):
            put(p, 72, y + 14, f"Konu {'abcdef'[pno - 1]}{i}", 11, "hebo")
            put(p, 72, y + 28, f"MADDE {3 * (pno - 1) + i + 1} - Bu Kanunun amacı kişilerin temel hak ve özgürlüklerini korumaktır ve")
            for row in range(8):
                put(p, 72, y + 42 + 14 * row, "yürürlükten kalkar." if row == 7 else DOLU)
            y += 170
    files = draw_pdf(tmp, "kanun", 6, page)
    _, md = converted(files)
    levels = {ln.lstrip("# "): len(ln.split(" ")[0]) for ln in md.split("\n") if ln.startswith("#")}
    assert "BİRİNCİ KISIM Genel Hükümler" in levels and "ÜÇÜNCÜ KISIM Son Hükümler" in levels, levels
    assert levels["Konu a0"] > levels["BİRİNCİ KISIM Genel Hükümler"], levels
    exact(files)


# ---- paragraflar --------------------------------------------------------------------------------------------

def test_word_trailing_spaces(tmp):
    """Word her satırı, paragraf sonunu da boşlukla bitirebilir; paragraflar yine ayrılır."""
    def page(p, pno):
        y = 80
        for i in range(1, 7):
            put(p, 72, y, f"MADDE {i} - (1) Dava konusu olayda verilen karar usul ve yasaya uygun olup ")
            put(p, 72, y + 14, DOLU + " ")
            put(p, 72, y + 28, "kabul edilmiştir. ")
            y += 42
    res, md = converted(draw_pdf(tmp, "word", 2, page))
    assert "paragraf: 12 " in res and md.count("\nMADDE") == 12, res


def test_paragraph_across_pages(tmp):
    """Üstbilgideki boş satır, sayfa sınırını aşan paragrafı bölmez."""
    def page(p, pno):
        put(p, 520, 45, str(pno), 9)
        put(p, 72, 60, " ")
        body(p, top=80, last="uygun bulunmuştur." if pno == 5 else DOLU)
    res, _ = converted(draw_pdf(tmp, "bos-satir", 5, page))
    assert "paragraf: 1 " in res, res


def test_wide_spacing_page(tmp):
    """Satır aralığı çift olan sayfalarda her satır ayrı paragraf sayılmaz."""
    def page(p, pno):
        step = 21 if pno >= 5 else 14
        for row in range(28):
            put(p, 72, 80 + step * row, "sona ermiştir." if row % 7 == 6 else DOLU)
    res, _ = converted(draw_pdf(tmp, "aralik", 6, page))
    assert "paragraf: 24 " in res, res


def test_footnotes_are_separate(tmp):
    """Dipnotlar gövdeye ve birbirine yapışmaz; dipnot işareti <sup> olur, önündeki sayıyla birleşmez."""
    def page(p, pno):
        body(p, rows=30, last="Bu konuda bkz. madde 5")
        put(p, 72 + width_of("Bu konuda bkz. madde 5"), 100 + 14 * 29 - 4, str(2 * pno - 1), 6.5)
        for i in range(2):
            put(p, 72, 700 + 11 * i, f"{2 * pno - 1 + i} Yazar, Eser, s. {40 + i}.", 8.5)
    files = draw_pdf(tmp, "dipnot", 4, page)
    res, md = converted(files)
    assert "madde 5<sup>1</sup>\n" in md and "\n\n1 Yazar, Eser, s. 40.\n\n2 Yazar, Eser, s. 41.\n" in md, md[-700:]
    exact(files)


# ---- satır kurma --------------------------------------------------------------------------------------------

def test_nested_subscript_is_not_lost(tmp):
    """Simgenin simgesi (d_model) satırına katılır; hiçbir harf düşmez."""
    def page(p, pno):
        body(p, rows=10)
        put(p, 72, 300, "Boyut şöyledir: R")
        x = 72 + width_of("Boyut şöyledir: R")
        put(p, x, 296, "d", 7.5)
        put(p, x + 4.5, 297, "model", 5)
        put(p, x + 20, 300, " olarak alınır.")
    files = draw_pdf(tmp, "simge", 1, page)
    _, md = converted(files)
    assert "model" in md and "R" in md, md
    exact(files)


def test_double_printed_text(tmp):
    """Kalın görünsün diye üst üste iki kez basılmış satır bir kez aktarılır, fark sayılmaz."""
    def page(p, pno):
        for dx in (0, 0.4):
            put(p, 72 + dx, 60, "HÜKÜM KISMI AŞAĞIDAKİ GİBİDİR")
        body(p, rows=20)
    files = draw_pdf(tmp, "cift", 2, page)
    _, md = converted(files)
    assert md.count("HÜKÜM") == 2, md[:300]
    exact(files)


# ---- uygun olmayan ya da hasarlı PDF ------------------------------------------------------------------------

def grey(page, rect):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80))
    pix.clear_with(210)
    page.insert_image(rect, pixmap=pix)


def test_ocr_layer_and_scans(tmp):
    """Görünmez OCR katmanı ve damgalı taranmış sayfa bildirilir; antetli kâğıt taranmış sayılmaz."""
    def ocr(p, pno):
        grey(p, p.rect)
        for row in range(30):
            put(p, 72, 100 + 14 * row, DOLU, hidden=True)
    files = draw_pdf(tmp, "ocr", 4, ocr)
    out = run("probe", files[0])
    assert "OCR KATMANI" in out and "UYGUN DEĞİL" in out, out
    converted(files)
    assert "OCR katmanından" in exact(files, "KABUL EDİLEBİLİR")

    def mixed(p, pno):
        if pno in (4, 9):
            grey(p, p.rect)
            put(p, 400, 780, "ASLI GİBİDİR", 9)
        else:
            body(p)
    files = draw_pdf(tmp, "damga", 12, mixed)
    out = run("probe", files[0])
    assert "KISMEN TARANMIŞ: s. 4, 9 " in out, out
    converted(files)
    assert "s. 4, 9 yalnız görsel" in exact(files, "KABUL EDİLEBİLİR")

    def letterhead(doc):
        for page in doc:
            page.insert_image(page.rect, stream=png, overlay=False)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80))
    pix.clear_with(250)
    png = pix.tobytes("png")
    files = draw_pdf(tmp, "antet", 5, lambda p, pno: body(p, rows=1 if pno == 5 else 40), finish=letterhead)
    assert "TARANMIŞ" not in run("probe", files[0])


def test_damaged_and_miscoded(tmp):
    """Yarım inmiş dosya ve Türkçe harfleri yanlış kodlanmış metin probe'da engellenir."""
    pdf, _, _ = draw_pdf(tmp, "tam", 3, lambda p, pno: body(p))
    half = os.path.join(tmp, "yarim.pdf")
    with open(pdf, "rb") as f, open(half, "wb") as g:
        g.write(f.read()[:-600])
    res = subprocess.run([sys.executable, SCRIPT, "probe", half], capture_output=True, text=True, encoding="utf-8")
    assert "HASARLI" in res.stdout + res.stderr or "PDF açılamadı" in res.stdout + res.stderr, res

    def wrong(p, pno):
        for row in range(20):
            put(p, 72, 100 + 14 * row, "Bu kararýn gerekçesi þu þekilde açýklanmýþ ve deðerlendirilmiþtir,")
    out = run("probe", draw_pdf(tmp, "kod", 2, wrong)[0])
    assert "YANLIŞ KODLAMA" in out and "UYGUN DEĞİL" in out, out


def test_cropped_pages(tmp):
    """Kesim alanının dışındaki yazı (baskı künyesi) ne aktarılır ne de eksik sayılır; döndürülmüş sayfada da."""
    def page(p, pno):
        put(p, 72, 20, "baskı işareti kesilecek alan", 8)
        body(p)

    def crop(doc):
        for page in doc:
            if page.number % 2 == 0:
                page.set_cropbox(pymupdf.Rect(30, 40, 565, 802))
        doc[2].set_rotation(90)
    files = draw_pdf(tmp, "kesik", 4, page, finish=crop)
    _, md = converted(files)
    assert md.count("baskı işareti") == 2, md[:300]
    exact(files)


# ---- bölme --------------------------------------------------------------------------------------------------

def test_split_rerun(tmp):
    """Yeniden koşu yalnız kendi eski dosyalarını siler; başka belgenin dizinine yazmaz; 100+ bölüm sıralı kalır."""
    def page(p, pno):
        for i in range(4):
            put(p, 72, 90 + 90 * i, f"Karar [{4 * (pno - 1) + i + 1}] özeti", 14, "hebo")
            for row in range(4):
                put(p, 72, 112 + 90 * i + 14 * row, "uygun bulunmuştur." if row == 3 else DOLU)
    files = draw_pdf(tmp, "bol", 27, page)
    pdf, out, _ = files
    run("convert", pdf, out, "--split-level", "1")
    parts = sorted(os.listdir(os.path.join(out, "bolumler")))
    assert len(parts) == 108 and parts[0].startswith("001-") and parts[99].startswith("100-"), parts[:3]
    index = read(os.path.join(out, "00-icindekiler.md"))
    assert r"- [Karar \[1\] özeti](bolumler/001-karar-1-ozeti.md)" in index, index[:200]
    note = os.path.join(out, "bolumler", "notum.md")
    with open(note, "w", encoding="utf-8") as f:
        f.write("benim notum")
    run("convert", pdf, out, "--split-level", "1", "--end-page", "1")
    assert sorted(os.listdir(os.path.join(out, "bolumler"))) == [f"0{i}-karar-{i}-ozeti.md" for i in range(1, 5)] + ["notum.md"]
    with open(os.path.join(out, "00-icindekiler.md"), "w", encoding="utf-8") as f:
        f.write("# Elle yazılmış dizin\n")
    assert "başka bir klasör ver" in run("convert", pdf, out, "--split-level", "1", ok=False)
    assert read(os.path.join(out, "00-icindekiler.md")) == "# Elle yazılmış dizin\n"
    assert "bir klasör değil" in run("convert", pdf, note, ok=False)


def test_split_without_that_level(tmp):
    """Bölünecek düzeyde başlık yoksa da çökmez."""
    files = draw_pdf(tmp, "basliksiz", 1, lambda p, pno: body(p))
    assert "Bölünmüş     : 1 dosya" in run("convert", files[0], files[1], "--split-level", "3")


# ---- verify -------------------------------------------------------------------------------------------------

def test_verify_reports_differences(tmp):
    """Rakam değişimi, silinen cümle ve silinen uzun parça sayfasıyla gösterilir; hüküm farkın büyüklüğüne bağlıdır."""
    def page(p, pno):
        put(p, 72, 80, f"Karar tarihi: {pno + 10}.03.2024, esas {4100 + 7 * pno} sayılı dosya.")
        body(p, rows=42)
    files = draw_pdf(tmp, "fark", 12, page)
    _, md = converted(files)
    exact(files)

    def edited(old, new, ok, verdict):
        assert md.count(old) == 1, old
        with open(files[2], "w", encoding="utf-8") as f:
            f.write(md.replace(old, new))
        res = run("verify", files[2], files[0], ok=ok)
        assert verdict in res, res
        return res
    res = edited("esas 4121 sayılı", "esas 4127 sayılı", True, "KABUL EDİLEBİLİR")
    assert "s. 3:" in res and "EKSİK [1] 1 FAZLA [1] 7" in res, res
    res = edited("Karar tarihi: 15.03.2024, esas 4135 sayılı dosya.", "", False, "BAŞARISIZ")
    assert "s. 5:" in res and "1 yer, 43 karakter" in res, res
    start, end = md.index("Karar tarihi: 14.03"), md.index("Karar tarihi: 19.03")
    res = edited(md[start:end], "", False, "BAŞARISIZ")
    assert "MD'de olup PDF'te olmayan : 0 yer" in res, res
    with open(files[2][:-3] + ".rapor.json", "w") as f:
        f.write("{bozuk")
    assert "rapor bozuk" in run("verify", files[2], files[0], ok=False)


def test_verify_wrong_pdf(tmp):
    """Sayfa sayısı tutmayan PDF ile karşılaştırma başlamadan durur."""
    files = draw_pdf(tmp, "bir", 3, lambda p, pno: body(p))
    other = draw_pdf(tmp, "iki", 4, lambda p, pno: body(p))
    converted(files)
    assert "3 sayfalık bir PDF'ten üretilmiş" in run("verify", files[2], other[0], ok=False)


def run_test(name):
    with tempfile.TemporaryDirectory() as tmp:
        try:
            globals()[name](tmp)
        except Exception:
            return name, traceback.format_exc()
    return name, None


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    print("Doğrulama motoru: " + ("pdftotext" if shutil.which("pdftotext") else "yerleşik (pdftotext yok)"))
    tests = [k for k in sorted(globals()) if k.startswith("test_") and any(a in k for a in sys.argv[1:] or [""])]
    with concurrent.futures.ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        results = list(pool.map(run_test, tests))
    for name, error in results:
        print(f"KALDI  {name}\n{error}" if error else f"GEÇTİ  {name}")
    sys.exit(1 if any(error for _, error in results) else 0)
