# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24"]
# ///
"""pdf2md.py için uçtan uca testler. Örnek PDF'leri kendisi üretir.

Çalıştırma: uv run tests/test_pdf2md.py
pdftotext (poppler) kuruluysa onunla, değilse PyMuPDF yedeğiyle doğrular; yedek her durumda ayrıca sınanır.
"""
import json, os, shutil, subprocess, sys, tempfile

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
    """pdftotext yokken PyMuPDF yedeği de kısa sayfa aralığında doğru sonuç verir."""
    pdf = story_pdf(os.path.join(tmp, "yedek.pdf"), basic_html(), "KARAR DERGISI", "Sayfa {i} / {n}")
    out = os.path.join(tmp, "yedek-md")
    run("convert", pdf, out, "--start-page", "2", "--end-page", "3")
    env = dict(os.environ, PATH=os.path.join(tmp, "bos-yol"))
    res = run("verify", os.path.join(out, "yedek.md"), pdf, env=env)
    assert "pymupdf (pdftotext yok" in res and "TAM EŞLEŞME" in res, res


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


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    print("Doğrulama motoru: " + ("pdftotext" if shutil.which("pdftotext") else "PyMuPDF yedeği (pdftotext yok)"))
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for test in tests:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                test(tmp)
                print(f"GEÇTİ  {test.__name__}")
            except AssertionError as exc:
                failed += 1
                print(f"KALDI  {test.__name__}\n{exc}")
    sys.exit(1 if failed else 0)
