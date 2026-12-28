# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "pymupdf>=1.24.3,<2", "pypdfium2>=5,!=5.5.0,<6",
#   "Pillow>=10.4,<13", "XlsxWriter>=3.2,<4", "openpyxl>=3.1,<4",
# ]
# ///
"""pdf2md.py için uçtan uca testler. Örnek PDF'leri kendisi üretir.

Çalıştırma: uv run tests/test_pdf2md.py
PyMuPDF yalnız örnek PDF'leri çizmek içindir; betik onu kullanmaz. pdftotext (poppler) kuruluysa çıktı onunla
doğrulanır.
"""
import concurrent.futures, io, json, os, re, shutil, subprocess, sys, tempfile, traceback
from pathlib import Path
from unittest.mock import patch

import pymupdf

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "pdf2md.py")
PARA = ("Mahkemece yapılan yargılama sonunda, davacının talebinin kısmen kabulüne karar verilmiş; hüküm, "
        "taraf vekillerince süresi içinde temyiz edilmiştir. Dosyadaki yazılara, kararın dayandığı delillerle "
        "kanuni gerektirici sebeplere göre yerinde görülmeyen temyiz itirazlarının reddi gerekmiştir. ")


# pdftotext yokken verify kendi motoruna düşer ve en çok "KABUL EDİLEBİLİR" der
EXACT = "TAM EŞLEŞME" if shutil.which("pdftotext") else "KABUL EDİLEBİLİR"


def run(*args, ok=True, env=None):
    res = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, encoding="utf-8", env=env)
    out = res.stdout + res.stderr
    assert (res.returncode == 0) == ok, f"{args}: çıkış kodu {res.returncode}\n{out}"
    return out


def story_pdf(path, html, header=None, footer=None, bookmarks=True):
    """HTML'i A4 sayfalara döker; isteğe bağlı üstbilgi/altbilgi ve yer imleri ekler."""
    raw = io.BytesIO()                          # Windows açık kalan geçici dosyayı sildirmez
    story, writer = pymupdf.Story(html), pymupdf.DocumentWriter(raw)
    more = 1
    while more:
        dev = writer.begin_page(pymupdf.Rect(0, 0, 595, 842))
        more, _ = story.place(pymupdf.Rect(72, 90, 523, 750))
        story.draw(dev)
        writer.end_page()
    writer.close()
    doc, toc = pymupdf.open(stream=raw.getvalue(), filetype="pdf"), []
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
    assert EXACT in run("verify", os.path.join(tmp, "temel-md", "temel.md"), pdf)


def test_output_options(tmp):
    """--raw-text, --split-level, --page-markers, sayfa aralığı."""
    pdf = story_pdf(os.path.join(tmp, "secenek.pdf"), basic_html(), "KARAR DERGISI", "Sayfa {i} / {n}")
    raw = os.path.join(tmp, "ham")
    run("convert", pdf, raw, "--raw-text")
    md = open(os.path.join(raw, "secenek.md"), encoding="utf-8").read()
    assert "\\" not in md and "**" not in md
    assert EXACT in run("verify", os.path.join(raw, "secenek.md"), pdf)   # "# " ile başlayan gövde dahil
    split = os.path.join(tmp, "bolunmus")
    assert "Bölünmüş     : 6 dosya" in run("convert", pdf, split, "--split-level", "2", "--page-markers",
                                           "--strip-colon")
    index = open(os.path.join(split, "00-icindekiler.md"), encoding="utf-8").read()
    assert "\n- BİRİNCİ BÖLÜM: Genel Hükümler\n  - [Karar 1" in index, index
    parts = sorted(os.listdir(os.path.join(split, "bolumler")))
    assert len(parts) == 6 and parts[0].startswith("01-01-karar-1"), parts
    assert "<!-- s. 1 -->" in open(os.path.join(split, "secenek.md"), encoding="utf-8").read()
    assert EXACT in run("verify", os.path.join(split, "secenek.md"), pdf)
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
    assert EXACT in run("verify", os.path.join(tmp, "tarayici-md", "tarayici.md"), pdf)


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
    assert EXACT in run("verify", md, pdf)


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


def exact(files, verdict=EXACT):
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

    def last(p, pno):                   # altında sayfa numarası yokken de kalır, probe sorar
        body(p, rows=38)
        put(p, 72, 690, "Başkan          Üye          Üye")
    files = draw_pdf(tmp, "imza2", 6, last)
    assert "ATILMADI" in run("probe", files[0])
    assert converted(files)[1].count("Başkan Üye Üye") == 6


def test_headings_in_the_top_margin(tmp):
    """Gövdeye yakın "Örnek Olay 3" ve arap rakamlı sayfada "II" sayfa numarası sanılmaz."""
    def page(p, pno):
        put(p, 72, 135, f"Örnek Olay {pno}")
        body(p, top=169, rows=30)
        put(p, 290, 805, str(pno), 9)
    files = draw_pdf(tmp, "olay", 8, page)
    assert converted(files)[1].count("Örnek Olay") == 8

    def roman(p, pno):
        if 1 < pno < 5:
            put(p, 72, 80, "I" * (pno - 1), 11, "hebo")
        body(p, top=110, rows=30)
        put(p, 290, 805, str(pno), 9)
    files = draw_pdf(tmp, "roma", 14, roman)
    lines = [ln.strip("#* ") for ln in converted(files)[1].split("\n")]
    assert all("I" * n in lines for n in (1, 2, 3)), lines[:12]
    exact(files)


def test_dropped_line_is_not_a_question(tmp):
    """--drop ile atılan satır "şüpheli" listesinde kalmaz."""
    def page(p, pno):
        put(p, 72, 60, f"Karar Numarası: {7 * pno + 40}")
        body(p, top=100)
    files = draw_pdf(tmp, "suphe", 6, page)
    assert "ATILMADI): 'Karar Numarası" in run("probe", files[0])
    assert "ATILMADI" not in run("probe", files[0], "--drop", "^Karar Numarası")
    assert "Karar Numarası" not in converted(files, "--drop", "^Karar Numarası")[1]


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


def test_contents_sharing_a_page_with_text(tmp):
    """İçindekilerle aynı sayfadaki belge adı ve gövde metni atılmaz; atılmış olsaydı verify söylerdi."""
    names = ["Taraflar", "Kiralanan", "Süre", "Kira bedeli", "Depozito", "Yan giderler", "Kullanım", "Devir", "Fesih"]
    deal = "Kira bedeli aylık 25.000 TL olup her yıl TÜFE oranında artırılır."

    def page(p, pno):
        if pno == 1:
            put(p, 200, 80, "KİRA SÖZLEŞMESİ", 14, "hebo")
            for i, name in enumerate(names):
                put(p, 72, 120 + 14 * i, f"{i + 1}. {name} {'.' * 70} {1 + i // 3}")
            put(p, 72, 280, "Kiraya veren ile kiracı aşağıdaki şartlarda anlaşmıştır.")
            put(p, 72, 294, deal)
            put(p, 72, 308, "Depozito 75.000 TL'dir ve sözleşme sonunda iade edilir.")
        else:
            for i in range(3):
                put(p, 72, 90 + 200 * i, f"{3 * (pno - 2) + i + 1}. {names[3 * (pno - 2) + i]}", 11, "hebo")
                body(p, top=112 + 200 * i, rows=11)
    files = draw_pdf(tmp, "sozlesme", 4, page)
    res, md = converted(files)
    assert "içindekiler 9," in res and deal in md and "KİRA SÖZLEŞMESİ" in md and "75.000" in md, (res, md[:500])
    exact(files)
    path = files[2][:-3] + ".rapor.json"
    report = json.loads(read(path))
    report["dropped"].append({"p": 1, "t": deal, "k": "icindekiler", "top": False})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)
    with open(files[2], "w", encoding="utf-8") as f:
        f.write(md.replace(deal, ""))
    assert "25.000 TL" in exact(files, "KABUL EDİLEBİLİR")


def test_broken_page(tmp):
    """Okunamayan sayfa "boş" diye geçiştirilmez: probe durdurur, convert ve verify sayfasını söyler."""
    pdf, out, md = files = draw_pdf(tmp, "bozuk", 4, body)
    with open(pdf, "rb") as f:
        data = f.read()
    with pymupdf.open(pdf) as doc:
        start = re.search(rb"(?<!\d)%d 0 obj\b" % doc[1].xref, data).end()
    end = data.index(b"endobj", start)
    with open(pdf, "wb") as f:
        f.write(data[:start] + b"\nnull".ljust(end - start - 1) + b"\n" + data[end:])
    res = run("probe", pdf)
    assert "BOZUK SAYFA: s. 2 " in res and "UYGUN DEĞİL" in res and "boş" not in res.split("Uyarılar")[1], res
    assert "s. 2 bozuk" in converted(files)[0]
    assert "s. 2 bozuk" in exact(files, "KABUL EDİLEBİLİR")
    shutil.copy(md, os.path.join(tmp, "baska.md"))                              # raporu olmayan Markdown
    res = run("verify", os.path.join(tmp, "baska.md"), pdf)
    assert "s. 2 yalnız görsel ya da bozuk" in res and "TAM EŞLEŞME" not in res, res
    for option, number, verdict in (("--end-page", "3", "KABUL EDİLEBİLİR"), ("--start-page", "2", "KABUL EDİLEBİLİR"),
                                    ("--start-page", "3", EXACT)):              # pdftotext'in sayfa sayısı kayar
        converted(files, option, number)
        exact(files, verdict)
    assert "s. 2 bozuk" in run("convert", pdf, out, "--start-page", "2", "--end-page", "2", ok=False)


def test_list_after_the_contents(tmp):
    """İçindekilerin hemen ardından gelen noktalı miktar listesi, başlığıyla birlikte metinde kalır. Miktarlar sayfa
    numarası gibi hep artıyorsa liste ayırt edilemez, atılır; verify o zaman uyarır."""
    goods = [("Masa", 12), ("Sandalye", 4), ("Dolap", 7), ("Bilgisayar", 3), ("Yazıcı", 2), ("Telefon", 9)]
    grouped = [("MOBİLYA", 0), ("Masa", 12), ("Sandalye", 30), ("ELEKTRONİK", 0), ("Bilgisayar", 8), ("Yazıcı", 10),
               ("KIRTASİYE", 0), ("Defter", 5), ("Kalem", 20), ("TEMİZLİK", 0), ("Süpürge", 4), ("Kova", 6)]
    rising = [("Masa", 6), ("Sandalye", 8), ("Dolap", 9), ("Bilgisayar", 12), ("Yazıcı", 14), ("Telefon", 17)]

    def page(p, pno, goods=goods):
        if pno in (2, 3):
            for i in range(24):
                put(p, 72, 100 + 16 * i, f"Hizmet konusu {'abcdefghijklmnopqrstuvwx'[i]}{pno} {'.' * 60} {5 + (24 * (pno - 2) + i) // 4}")
        elif pno == 4:
            put(p, 72, 90, "EK-1 ZİMMET LİSTESİ", 11, "hebo")
            for i, (name, count) in enumerate(goods):
                put(p, 72, 110 + 16 * i, f"{name} {'.' * 60} {count}" if count else name, 11, "helv" if count else "hebo")
        elif pno > 4 and pno < 17:      # içindekilerde adı geçen başlıklar
            for i in range(4 * (pno - 5), 4 * (pno - 4)):
                put(p, 72, 80 + 170 * (i % 4), f"Hizmet konusu {'abcdefghijklmnopqrstuvwx'[i % 24]}{2 + i // 24}", 11, "hebo")
                body(p, top=100 + 170 * (i % 4), rows=8)
        else:
            body(p)
    for name, items in (("zimmet", goods), ("gruplu", grouped)):
        res, md = converted(draw_pdf(tmp, name, 20, lambda p, pno: page(p, pno, items)))
        assert "içindekiler 48," in res and "EK-1 ZİMMET LİSTESİ" in md and all(t in md for t, _ in items), (res, md[-900:])
    files = draw_pdf(tmp, "artan", 20, lambda p, pno: page(p, pno, rising))
    md = converted(files)[1]
    res = run("verify", files[2], files[0])
    assert "Masa" in md or "TAM EŞLEŞME" not in res and "--keep-toc" in res and "Masa" in res, res


def test_short_lines_after_the_contents(tmp):
    """İçindekilerle aynı sayfada tek başına duran sayı ("4127") ve "I" başlığı, sayfa numarası sanılıp atılmaz."""
    def page(p, pno):
        put(p, 290, 800, str(pno), 9)
        if pno > 1:
            return body(p, rows=45)
        put(p, 72, 80, "İÇİNDEKİLER", 12, "hebo")
        for i in range(16):
            put(p, 72, 104 + 15 * i, f"{i + 1}. Konu başlığı {'abcdefghijklmnop'[i]} {'.' * 60} {1 + i // 3}")
        for y, text, font in ((380, "Dosya numarası", "hebo"), (396, "4127", "helv"), (420, "I", "hebo"),
                              (436, "GENEL AÇIKLAMALAR", "hebo")):
            put(p, 72, y, text, 11, font)
        body(p, top=470, rows=10)
    _, md = converted(draw_pdf(tmp, "sayisatiri", 6, page))
    assert "4127" in md and re.search(r"(?m)^\W*I\b", md) and "Konu başlığı" not in md, md[:500]


def test_lists_of_tables_after_the_contents(tmp):
    """İçindekilerin son sayfasındaki kısa tablo, şekil ve ek listeleri de içindekilerle atılır."""
    lists = ["Kaynakça|34", "TABLOLAR", "Tablo 1. Dava sayısı|12", "Tablo 2. Sonuçlar|25", "ŞEKİLLER",
             "Şekil 1. Yöntem|8", "Şekil 2. Dağılım|21", "EKLER", "EK 1. Anket formu|5"]

    def page(p, pno):
        if pno == 1:
            for i in range(30):
                put(p, 72, 104 + 20 * i, f"{i // 5 + 1}.{i % 5 + 1}. Konu başlığı {'.' * 60} {3 + i}")
        elif pno == 2:
            for i, (name, _, number) in enumerate(ln.partition("|") for ln in lists):
                put(p, 72, 90 + 22 * i, f"{name} {'.' * 60} {number}" if number else name, 11, "helv" if number else "hebo")
        else:
            body(p, rows=45)
    _, md = converted(draw_pdf(tmp, "listeler", 36, page))
    assert "Tablo 1" not in md and "EKLER" not in md, md[:500]


def test_page_number_of_a_contents_page(tmp):
    """Gövdeden iri yazılmış Romen sayfa numarası, içindekiler sayfasında da başlık olarak metne düşmez."""
    def page(p, pno):
        if pno < 5:
            for i in range(24):
                put(p, 72, 100 + 16 * i, f"Karar konusu {'abcdefghijklmnopqrstuvwx'[i]}{pno} {'.' * 60} {1 + (24 * (pno - 1) + i) // 12}")
            put(p, 290, 800, ["V", "VI", "VII", "VIII"][pno - 1], 12.5, "hebo")
        else:
            body(p)
    alone = r"(?m)^#* ?\W*[IVX ]+\W*$"
    _, md = converted(draw_pdf(tmp, "romen", 14, page))
    assert not re.search(alone, md), md[:300]

    def single(p, pno):                 # numarası ardışıklıktan anlaşılamayan tek içindekiler sayfası
        page(p, 1 if pno == 1 else 5)
    _, md = converted(draw_pdf(tmp, "romen1", 6, single))
    assert not re.search(alone, md), md[:300]

    def foreword(p, pno):               # içindekiler olmayan ön sayfalar
        body(p)
        if pno < 5:
            put(p, 290, 800, ["V", "VI", "VII", "VIII"][pno - 1], 12.5, "hebo")
    _, md = converted(draw_pdf(tmp, "romen2", 8, foreword))
    assert not re.search(alone, md), md[:300]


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
    heads[2] = "1.1.1.Dar anlam"        # noktadan sonra boşluk unutulmuş
    _, md = converted(draw_pdf(tmp, "numara2", 6, page))
    depth = {h: next(len(ln.split(" ")[0]) for ln in md.split("\n") if ln.lstrip("# ") == h) for h in heads[2:4]}
    assert depth[heads[2]] == depth[heads[3]], depth


def heading_levels(md):
    return {ln.lstrip("# "): len(ln.split(" ")[0]) for ln in md.split("\n") if ln.startswith("#")}


def test_numbered_headings_stay_below_their_section(tmp):
    """Çok başlık stili olan belgede "1.1." üstündeki bölümün, "1." de aynı stildeki numarasız başlığın üstüne çıkmaz."""
    def page(p, pno):
        if pno == 1:
            for i, size in enumerate((30, 26, 22, 18)):
                put(p, 72, 150 + 60 * i, ["DOKTORA TEZİ", "KİŞİSEL VERİLER", "Bir İnceleme", "Hazırlayan"][i], size, "hebo")
            return
        if pno % 2 == 0:
            put(p, 72, 80, f"{['BİRİNCİ', 'İKİNCİ', 'ÜÇÜNCÜ'][pno // 2 - 1]} BÖLÜM", 14, "hebo")
        put(p, 72, 110, f"{pno // 2}.{1 + pno % 2}. Genel bakış {'abcdef'[pno - 2]}", 12, "hebo")
        put(p, 72, 140, f"{pno // 2}.{1 + pno % 2}.1. Alt konu {'abcdef'[pno - 2]}", 12, "hebo")
        body(p, top=170, rows=30)
    levels = heading_levels(converted(draw_pdf(tmp, "doktora", 7, page))[1])
    assert levels["BİRİNCİ BÖLÜM"] < levels["1.1. Genel bakış a"] <= levels["1.1.1. Alt konu a"], levels


def test_sections_stay_below_their_chapter(tmp):
    """Bütün başlıklar aynı stildeyse "1.1." "BİRİNCİ BÖLÜM"ün altındadır; kapak stilleri "1." ile "1.1."i eşitlemez."""
    def thesis(p, pno):
        n = (pno - 1) // 2
        if pno % 2:
            centre(p, 90, f"{['BİRİNCİ', 'İKİNCİ', 'ÜÇÜNCÜ'][n]} BÖLÜM", 12)
            centre(p, 112, ["GİRİŞ", "YÖNTEM", "BULGULAR"][n], 12)
        put(p, 72, 150, f"{n + 1}.{2 - pno % 2}. Araştırmanın amacı {'abcdef'[pno - 1]}", 12, "hebo")
        body(p, top=175, rows=15)
        put(p, 72, 410, f"{n + 1}.{2 - pno % 2}.1. Alt amaç {'abcdef'[pno - 1]}", 12, "hebo")
        body(p, top=435, rows=20)
    levels = heading_levels(converted(draw_pdf(tmp, "tez", 6, thesis))[1])
    chapter = min(v for k, v in levels.items() if "BÖLÜM" in k)
    assert chapter < levels["1.1. Araştırmanın amacı a"] < levels["1.1.1. Alt amaç a"], levels

    def report(p, pno):
        if pno == 1:
            for i, size in enumerate((30, 26, 22, 18, 15)):
                centre(p, 150 + 60 * i, ["FAALİYET RAPORU", "Hukuk Müşavirliği", "2025 Yılı", "Ankara", "Ocak"][i], size)
            return
        put(p, 72, 90, f"{pno - 1}. {['GİRİŞ', 'YÖNTEM', 'BULGULAR', 'SONUÇ'][pno - 2]}", 12, "hebo")
        body(p, top=110, rows=20)
        put(p, 72, 420, f"{pno - 1}.1. Alt konu {'abcd'[pno - 2]}", 12, "hebo")
        body(p, top=440, rows=20)
    files = draw_pdf(tmp, "kapakli", 5, report)
    levels = heading_levels(converted(files)[1])
    assert levels["1. GİRİŞ"] == levels["4. SONUÇ"] == levels["1.1. Alt konu a"] - 1, levels
    levels = heading_levels(converted(files, "--headings", "12b=5")[1])         # elle verilen düzey değişmez
    assert levels["1. GİRİŞ"] == levels["1.1. Alt konu a"] == 5, levels
    levels = heading_levels(converted(files, "--headings", "15b=6")[1])
    assert levels["Ocak"] == 6 == levels["1. GİRİŞ"] + 1, levels


def test_roman_chapter_numbers_at_page_top(tmp):
    """Ardışık sayfaların başındaki iri "I", "II", "III" bölüm numarasıdır, sayfa numarası değil."""
    def page(p, pno):
        centre(p, 90, ["I", "II", "III", "IV"][pno - 1], 13)
        centre(p, 110, ["OLAY", "İDDİALAR", "DEĞERLENDİRME", "SONUÇ"][pno - 1], 13)
        body(p, top=140)
    _, md = converted(draw_pdf(tmp, "bilirkisi", 4, page))
    assert len(re.findall(r"(?m)^#+ (?:I|II|III|IV)\b", md)) == 4, md[:300]


def test_numbered_line_starts_its_own_heading(tmp):
    """Uzun başlığın hemen altındaki "A. Genel Olarak" ya da "MADDE 1" ona yapışmaz."""
    def page(p, pno):
        put(p, 72, 90, f"{pno}. KONU {'ABCD'[pno - 1]}", 12, "hebo")
        body(p, top=110, rows=8)
        put(p, 72, 250, f"{pno}.1. Zamanaşımı Süresinin Başlangıcı ve Hesaplanması {'abcd'[pno - 1]}", 12, "hebo")
        put(p, 72, 266, f"A. Genel Olarak {'abcd'[pno - 1]}", 12, "hebo")
        body(p, top=290, rows=20)
    levels = heading_levels(converted(draw_pdf(tmp, "ardisik", 4, page))[1])
    assert "A. Genel Olarak a" in levels and "1.1. Zamanaşımı Süresinin Başlangıcı ve Hesaplanması a" in levels, levels

    def statute(p, pno):
        centre(p, 90, f"{['BİRİNCİ', 'İKİNCİ', 'ÜÇÜNCÜ', 'DÖRDÜNCÜ'][pno - 1]} BÖLÜM")
        centre(p, 104, ["Amaç", "Üyelik", "Organlar", "Son Hükümler"][pno - 1])
        for i, title in enumerate(("Yönetim kurulunun görev, yetki ve sorumlulukları", "Üyelik başvurusunun değerlendirilmesi")):
            put(p, 72, 140 + 230 * i, title, 11, "hebo")
            put(p, 72, 154 + 230 * i, f"MADDE {2 * pno + i - 1}", 11, "hebo")
            body(p, top=170 + 230 * i, rows=12)
    levels = heading_levels(converted(draw_pdf(tmp, "maddeayri", 4, statute))[1])
    assert all(f"MADDE {n}" in levels for n in range(1, 9)), levels


def test_numbered_items_are_not_chapters(tmp):
    """Kalın "1. Görev itirazı", "3. Hukuk Dairesi" bölüm değildir; "65. maddesi" ile süren başlık ikiye bölünmez."""
    heads = {1: ["1. UYUŞMAZLIK", "1.1. Olay"], 2: ["1.2. İddia", "EK-1 TARİFE"], 3: ["2. DEĞERLENDİRME", "2.1. Usul"],
             4: ["1. Görev itirazı", "3. Hukuk Dairesinin Görüşü"], 5: ["2.2. Esas", "SONUÇ"]}

    def page(p, pno):
        for i, text in enumerate(heads[pno]):
            put(p, 72, 90 + 340 * i, text, 11, "hebo")
            body(p, top=115 + 340 * i, rows=20)
    files = draw_pdf(tmp, "rapor", 5, page)
    levels = heading_levels(converted(files)[1])
    chapter, sub = levels["2. DEĞERLENDİRME"], levels["2.1. Usul"]
    assert chapter == levels["1. UYUŞMAZLIK"] == levels["SONUÇ"] == levels["EK-1 TARİFE"] == sub - 1, levels
    exact(files)

    def torn(p, pno):
        put(p, 72, 90, f"{pno}. KONU {'ABCD'[pno - 1]}", 11, "hebo")
        put(p, 72, 120, f"{pno}.1. Tahkim duruşmasının mimarisi ve etki doktrini:", 11, "hebo")
        put(p, 72, 134, f"kapsam ve tetikleyiciler {'abcd'[pno - 1]}", 11, "hebo")
        body(p, top=160, rows=15)
        put(p, 72, 400, "KAMU GÖREVLİLERİ TOPLU SÖZLEŞMESİ İLE ANAYASANIN", 11, "hebo")
        put(p, 72, 414, f"{64 + pno}. MADDESİ ARASINDAKİ İLİŞKİ", 11, "hebo")
        body(p, top=440, rows=20)
    _, md = converted(draw_pdf(tmp, "sarili", 4, torn))
    assert "KAMU GÖREVLİLERİ TOPLU SÖZLEŞMESİ İLE ANAYASANIN 65. MADDESİ ARASINDAKİ İLİŞKİ" in heading_levels(md), md[:1500]
    assert "1.1. Tahkim duruşmasının mimarisi ve etki doktrini: kapsam ve tetikleyiciler a" in heading_levels(md), md[:500]


def centre(p, y, text, size=11, font="hebo"):
    put(p, 72 + (width_of(DOLU) - width_of(text, size, font)) / 2, y, text, size, font)


def test_wrapped_article_title(tmp):
    """İki satıra sarılmış ortalı madde başlığı tek başlıktır ve öteki madde başlıklarıyla aynı düzeydedir."""
    long = ["Yönetim kurulunun görev, yetki ve sorumlulukları ile", "başkanın temsil yetkisi"]

    def page(p, pno):
        y = 90
        if pno % 2:
            for text in (f"{['BİRİNCİ', 'İKİNCİ', 'ÜÇÜNCÜ'][pno // 2]} BÖLÜM", ["Amaç", "Üyelik", "Organlar"][pno // 2]):
                centre(p, y, text)
                y += 14
            y += 20
        for i in range(2):
            for text in ([f"Üyelik {'abcdef'[pno - 1]}"] if i == 0 else [long[0], long[1] + " " + "abcdef"[pno - 1]]):
                centre(p, y, text)
                y += 14
            put(p, 72, y + 6, f"MADDE {2 * pno + i - 1} - Bu Yönetmeliğin amacı üyelerin temel hak ve özgürlüklerini korumaktır ve")
            body(p, top=y + 20, rows=9)
            y += 180
    files = draw_pdf(tmp, "yonetmelik", 6, page)
    levels = heading_levels(converted(files)[1])
    titles = [levels[f"Üyelik {ch}"] for ch in "abcdef"] + [levels[f"{long[0]} {long[1]} {ch}"] for ch in "abcdef"]
    assert len(set(titles)) == 1 and titles[0] > levels["BİRİNCİ BÖLÜM Amaç"], levels
    exact(files)


def test_several_laws_in_one_file(tmp):
    """Birden çok kanun içeren derlemede kitap ve kısım, kanunun adının altında kalır."""
    def page(p, pno):
        if pno == 1:
            for i, size in enumerate((30, 26, 22, 19)):
                centre(p, 150 + 60 * i, ["MEVZUAT", "Temel Kanunlar", "Derleme", "Ankara"][i], size)
            return
        y = 90
        if pno in (2, 5):
            centre(p, y, "TÜRK CEZA KANUNU" if pno == 2 else "TÜRK MEDENİ KANUNU", 15)
            centre(p, y + 30, "BİRİNCİ KİTAP", 11)
            centre(p, y + 44, "Genel Hükümler", 11)
            y += 74
        centre(p, y, f"{['BİRİNCİ', 'İKİNCİ', 'ÜÇÜNCÜ'][(pno - 2) % 3]} KISIM", 11)
        centre(p, y + 14, f"Kısım adı {'abcdef'[pno - 2]}", 11)
        put(p, 72, y + 50, f"MADDE {pno} - Bu Kanunun amacı kişilerin temel hak ve özgürlüklerini korumaktır ve")
        body(p, top=y + 64, rows=30)
    levels = heading_levels(converted(draw_pdf(tmp, "derleme", 7, page))[1])
    law, book = levels["TÜRK MEDENİ KANUNU"], levels["BİRİNCİ KİTAP Genel Hükümler"]
    assert law == levels["TÜRK CEZA KANUNU"] < book <= levels["BİRİNCİ KISIM Kısım adı a"], levels


def test_heading_after_a_wide_unit_name(tmp):
    """Geniş bölüm adının hemen altındaki aynı stilde başlık, yükseltilmiş bölümün düzeyini almaz."""
    def page(p, pno):
        if pno == 4:                    # başlık düzeylerini dolduran iç kapak
            for i, size in enumerate((30, 26, 22, 19, 15)):
                centre(p, 150 + 60 * i, ["YÖNETMELİK", "Uygulama Rehberi", "Ekleriyle", "Ankara", "Ocak"][i], size)
            return
        centre(p, 90, f"{['BİRİNCİ', 'İKİNCİ', 'ÜÇÜNCÜ'][pno - 1]} BÖLÜM")
        centre(p, 104, f"Amaç, Kapsam, Dayanak ve Temel İlkeler ile Tanımlar {'abc'[pno - 1]}")
        put(p, 72, 128, f"Açıklama {'abc'[pno - 1]}", 11, "hebo")
        body(p, top=150, rows=8)
        for i in range(3):
            put(p, 72, 290 + 160 * i, f"Tanımlar {'abc'[pno - 1]}{i}", 11, "hebo")
            put(p, 72, 304 + 160 * i, f"MADDE {3 * pno + i - 2} - Bu Yönetmeliğin amacı üyelerin temel hak ve özgürlüklerini korumaktır ve")
            body(p, top=318 + 160 * i, rows=8)
    levels = heading_levels(converted(draw_pdf(tmp, "genisad", 4, page))[1])
    unit = levels["BİRİNCİ BÖLÜM Amaç, Kapsam, Dayanak ve Temel İlkeler ile Tanımlar a"]
    assert unit < levels["Açıklama a"] and unit < levels["Tanımlar a0"], levels


def test_annex_title_does_not_lower_the_chapters(tmp):
    """Ekteki iri ortalı örnek başlığı bölümleri madde başlıklarının düzeyine indirmez."""
    def page(p, pno):
        if pno == 1:
            for i, size in enumerate((30, 26, 22, 19)):
                centre(p, 150 + 60 * i, ["YÖNETMELİK", "Uygulama Rehberi", "Ekleriyle", "Ankara"][i], size)
            return
        if pno == 4:
            centre(p, 90, "BAŞVURU FORMU ÖRNEĞİ", 15)
            return body(p, top=120, rows=30)
        centre(p, 90, f"{['BİRİNCİ', 'İKİNCİ', '', 'ÜÇÜNCÜ'][pno - 2]} BÖLÜM", 13)
        centre(p, 106, f"Bölüm adı {'abcd'[pno - 2]}", 13)
        for i in range(2):
            put(p, 72, 140 + 230 * i, f"Tanımlar {'abcd'[pno - 2]}{i}", 11, "hebo")
            put(p, 72, 154 + 230 * i, f"MADDE {2 * pno + i} - Bu Yönetmeliğin amacı üyelerin temel hak ve özgürlüklerini korumaktır ve")
            body(p, top=168 + 230 * i, rows=12)
    levels = heading_levels(converted(draw_pdf(tmp, "ekli", 5, page))[1])
    assert levels["BİRİNCİ BÖLÜM Bölüm adı a"] < levels["Tanımlar a0"], levels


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


def test_article_title_is_not_part_of_the_unit_name(tmp):
    """Bölüm adının altındaki ortalı madde başlığı ayrı başlıktır; "BİRİNCİ AYRIM" da bölüm satırıdır."""
    units = [("BİRİNCİ AYRIM", "Genel Hükümler", "Derneğin Adı"), ("İKİNCİ AYRIM", "Üyelik", "Üye Olma Hakkı"),
             ("ÜÇÜNCÜ AYRIM", "Organlar", "Genel Kurul")]

    def page(p, pno):
        for text, y in zip(units[pno - 1], (90, 104, 138)):
            put(p, 72 + (width_of(DOLU) - width_of(text, font="hebo")) / 2, y, text, 11, "hebo")
        for i in range(2):
            put(p, 72, 158 + 180 * i, f"Madde {2 * pno + i - 1} - Bu tüzüğün amacı üyelerin temel hak ve özgürlüklerini korumaktır ve")
            body(p, top=172 + 180 * i, rows=9)
    files = draw_pdf(tmp, "tuzuk", 3, page)
    levels = {ln.lstrip("# "): len(ln.split(" ")[0]) for ln in converted(files)[1].split("\n") if ln.startswith("#")}
    for unit, name, title in units:
        assert levels[title] > levels[f"{unit} {name}"], levels
    exact(files)


def test_big_initial_and_chapter_number(tmp):
    """İki satır boyundaki ilk harf ve bölüm numarası, yanlarındaki satırların sırasını bozmaz."""
    def page(p, pno):
        put(p, 72, 128, "1", 40, "hebo")
        put(p, 110, 110, "Kamulaştırma Bedelinin", 16, "hebo")
        put(p, 110, 128, "Tespiti Davaları", 16, "hebo")
        put(p, 72, 227, "B", 44)
        for i, text in enumerate(("u çalışmada kamulaştırma bedelinin tespiti davalarında", "uygulanan faiz türü ve faizin başlangıcı",
                                  "incelenmiş, yargı kararları ışığında")):
            put(p, 106, 200 + 13.5 * i, text)
        put(p, 72, 240.5, "çözüm önerileri sunulmuştur.")
        body(p, top=290, rows=20)
    files = draw_pdf(tmp, "ilkharf", 1, page)
    _, md = converted(files)
    flat = " ".join(w for w in re.sub(r"[#*]", "", md).split() if w not in ("1", "B"))
    assert "Kamulaştırma Bedelinin Tespiti Davaları" in flat, flat[:300]
    assert "davalarında uygulanan faiz türü ve faizin başlangıcı incelenmiş, yargı" in flat, flat[:500]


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

def test_raised_blank_after_a_note_mark(tmp):
    """Dipnot işaretinin ardındaki kalkık, gövde puntosunda boşluk işareti satırından koparmaz."""
    def page(p, pno):
        body(p, rows=20, last=DOLU)
        text = "Dava konusu olayda mahkemece verilen karar"
        end = 72 + width_of(text)
        put(p, 72, 380, text)
        put(p, end, 376, "517", 7)
        put(p, end + 12, 374.5, " ")
        put(p, end + 16, 380, "usul ve yasaya uygundur.")
    files = draw_pdf(tmp, "kalkik", 2, page)
    _, md = converted(files)
    assert len(re.findall(r"verilen karar<sup>517</sup> usul ve", md)) == 2, md[-500:]
    exact(files)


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


def test_tables_with_markers(tmp):
    """Tablo metne karışmaz, boş hücrenin yeri ve asıl dik çizgiler korunur."""
    def page(p, n):
        if n == 1:
            put(p, 72, 130, "Önceki sayfa.")
            return
        put(p, 72, 130, "Hesap özeti.")
        for y in (160, 190, 220, 250):
            p.draw_line((72, y), (522, y))
        for x in (72, 222, 372, 522):
            p.draw_line((x, 160), (x, 250))
        for i, row in enumerate([("Kalem", "Kod", "Tutar"), ("Harç", "A|B", "125,40"), ("Gider", "", "38,60")]):
            for j, cell in enumerate(row):
                if cell:
                    put(p, 80 + 150 * j, 180 + 30 * i, cell)
        put(p, 72, 290, "Hesap kapandı.")
    files = draw_pdf(tmp, "hesap", 2, page)
    _, plain = converted(files)
    assert "| --- |" not in plain and "125,40" in plain, plain
    _, md = converted(files, "--tables", "--page-markers")
    table = "| Kalem | Kod | Tutar |\n| --- | --- | --- |\n| Harç | A\\|B | 125,40 |\n| Gider |  | 38,60 |"
    assert "\n\n" + table + "\n\n" in md, md
    assert md.index("Önceki sayfa.") < md.index("<!-- s. 2 -->") < md.index("Hesap özeti.") \
        < md.index(table) < md.index("Hesap kapandı."), md
    assert json.loads(read(files[2][:-3] + ".rapor.json"))["counts"]["tables"] == 1
    exact(files)
    out, _ = replaced(files, ("125,40", "129,40"))
    assert "TAM EŞLEŞME" not in out and "EKSİK [1] 5 FAZLA [1] 9" in out, out
    out, _ = replaced(files, (r"A\|B", "AB"))
    assert "TAM EŞLEŞME" not in out and "EKSİK [1] |" in out, out


def test_tables_fallback(tmp):
    """Çizgisiz sütunlar ve yarım çizgi birleşim sayılmaz, metin olduğu gibi kalır."""
    def page(p, n):
        if n == 2:
            for y in (160, 190, 220, 250):
                p.draw_line((72, y), (420, y))
            for x in (72, 420):
                p.draw_line((x, 160), (x, 250))
            p.draw_line((240, 176), (240, 250))
        put(p, 80, 180, f"Belge {n}")
        for y, label, value in [(210, "Yıl", "2025"), (240, "Adet", "607")]:
            put(p, 80, y, label)
            put(p, 250, y, value)
    files = draw_pdf(tmp, "sutun", 2, page)
    _, plain = converted(files)
    _, md = converted(files, "--tables")
    assert md == plain and md.count("607") == 2, md
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert report["counts"]["tables"] == 0 and report["table_fallback_pages"] == [2]
    exact(files)


def test_tables_dashed_column(tmp):
    """Kesik çizgiyle ayrılmış iki sütunun verileri aynı hücreye yığılmasın."""
    def page(p, n):
        for y in (125, 165, 205):
            p.draw_line((50, y), (500, y))
        for x in (50, 210, 500):
            p.draw_line((x, 125), (x, 205))
        if n == 1:
            p.draw_line((330, 125), (330, 205), dashes="[3 3] 0")
        else:
            for y in range(125, 205, 10):
                p.draw_line((330, y), (330, y + 5))
        for x, title, value in ((60, "Ürün", "Kitap"), (220, "Adet", "35"), (340, "Tutar", "700")):
            put(p, x, 150, title)
            put(p, x, 190, value)
    files = draw_pdf(tmp, "kesik-sutun", 2, page)
    _, plain = converted(files)
    result, md = converted(files, "--tables")
    assert md == plain and "ayrılamadı" in result and md.count("35") == md.count("700") == 2, (result, md)
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert not report["tables"] and report["table_fallback_pages"] == [1, 2]
    exact(files)


def test_tables_raw_conflict(tmp):
    """Ham metin seçeneğiyle tablo biçimi birlikte istenirse dosya yazılmaz."""
    pdf, outdir, md = draw_pdf(tmp, "hamtablo", 1, lambda p, n: body(p, rows=3))
    out = run("convert", pdf, outdir, "--raw-text", "--tables", ok=False)
    assert "--raw-text" in out and "--tables" in out and "Traceback" not in out and not os.path.exists(md), out


def test_tables_shifted_cell(tmp):
    """Rakamlar aynı sırada kalsa bile sütun değişikliği tam eşleşme değildir."""
    def page(p, n):
        for x in (72, 222, 372, 522):
            p.draw_line((x, 100), (x, 180))
        for y in (100, 140, 180):
            p.draw_line((72, y), (522, y))
        for y, row in ((125, ("Ad", "Kod", "Adet")), (165, ("Ali", "1", "23"))):
            for j, value in enumerate(row):
                put(p, 80 + 150 * j, y, value)
    files = draw_pdf(tmp, "kayma", 1, page)
    _, md = converted(files, "--tables", "--split-level", "1")
    assert md.endswith("| Ali | 1 | 23 |\n"), md
    assert "| Ali | 1 | 23 |" in read(next(Path(files[1], "bolumler").glob("*.md")))
    exact(files)
    out, code = replaced(files, ("| 1 | 23 |", "| 12 | 3 |"))
    assert code and "BAŞARISIZ" in out and "hücre düzeni" in out, out


def test_tables_repeated_header(tmp):
    """Sayfa başındaki tablo satırı kaybolmaz. Açık --drop isteği ve öncelikli --keep yine geçerli."""
    def page(p, n):
        for x in (72, 270, 520):
            p.draw_line((x, 25), (x, 110))
        for y in (25, 55, 110):
            p.draw_line((72, y), (520, y))
        put(p, 80, 45, "Birim")
        put(p, 280, 45, "Tutar")
        put(p, 80, 76, "Yazı")
        put(p, 80, 92, "işleri")
        put(p, 280, 76, f"{n}20 TL")
        body(p, top=180, rows=5)
    files = draw_pdf(tmp, "yinelenen", 3, page)
    _, md = converted(files, "--tables", "--drop", "Birim", "--keep", "Birim")
    assert md.count("| Birim | Tutar |") == 3 and md.count("| Yazı işleri |") == 3, md
    out, md = converted(files, "--tables", "--drop", "Birim")
    assert "Birim" not in md and "120 TL" in md and "0 Markdown tablosu" in out, out


def test_tables_uncertain_boundary(tmp):
    """Sınırı aşan metin hücreye zorlanmaz. Normal akışta kalan metin ve dik çizgi de denetlenir."""
    def page(p, n):
        for x in (72, 250, 490):
            p.draw_line((x, 150), (x, 250))
        for y in (150, 200, 250):
            p.draw_line((72, y), (490, y))
        put(p, 80, 180, "Mal")
        put(p, 270, 180, "Fiyat")
        put(p, 220, 230, "A | B Uzun Başlık")
        put(p, 360, 230, "313 TL")
    files = draw_pdf(tmp, "sınır", 1, page)
    out, md = converted(files, "--tables")
    assert "ayrılamadı" in out and "0 Markdown tablosu" in out and "A | B Uzun Başlık" in md, (out, md)
    assert json.loads(read(files[2][:-3] + ".rapor.json"))["table_fallback_pages"] == [1]
    assert "EKSİK [1] |" in replaced(files, ("A | B", "A B"))[0]


def test_tables_merged_near_top(tmp):
    """Hem birleşimli hem eksik çizgili tablolarda tekrarlanan tutar üstbilgi sanılmaz."""
    def page(p, n):
        for y in (30, 57, 84, 111):
            p.draw_line((50, y), (280, y))
        for x in (50, 165, 280):
            start = 44 if n == 5 else 57
            p.draw_line((x, start if x == 165 else 30), (x, 111))
        put(p, 58, 48, "Asgari ödenen")
        put(p, 58, 75, "Harç")
        put(p, 173, 75, str(n * 100))
        put(p, 58, 102, "Hesap")
        put(p, 173, 102, str(101 + n))
        put(p, 72, 300, "Hesap kapandı.")
    files = draw_pdf(tmp, "birlesik", 5, page)
    _, md = converted(files, "--tables")
    assert md.count("Asgari ödenen") == 5 and md.count('<th colspan="2">Asgari ödenen</th>') == 4, md
    assert all(f"<td>Hesap</td><td>{n}</td>" in md for n in range(102, 106)) and "Hesap 106" in md
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert not report["dropped"] and report["table_fallback_pages"] == [5]
    exact(files)


def vector_merge(p, top=110, title="Stok"):
    """Üç sütuna yayılan başlık, altında dikey birleşim."""
    for x in (50, 180, 310, 510):
        p.draw_line((x, top + (40 if x in (180, 310) else 0)), (x, top + 120))
    for offset in (0, 40, 80, 120):
        p.draw_line((180 if offset == 80 else 50, top + offset), (510, top + offset))
    put(p, 163, top + 24, title)
    put(p, 60, top + 64, "Ortak")
    put(p, 190, top + 64, "Kalem")
    put(p, 320, top + 64, "125,40")
    put(p, 190, top + 104, "Defter")


def test_vector_merge_structure(tmp):
    """Yatay, dikey ve boş hücreler. Aynı metin sayfa işaretli bölümde de kalmalı."""
    def page(p, n):
        put(p, 50, 90, "Sayım başladı.")
        vector_merge(p, title="Malzeme tablosu")
        put(p, 50, 270, "Sayım bitti.")
    files = draw_pdf(tmp, "sayim", 1, page)
    _, plain = converted(files)
    assert "<table>" not in plain
    result, md = converted(files, "--tables", "--page-markers", "--split-level", "1")
    table = ('<table>\n<tr><th colspan="3">Malzeme tablosu</th></tr>\n'
             '<tr><td rowspan="2">Ortak</td><td>Kalem</td><td>125,40</td></tr>\n'
             '<tr><td>Defter</td><td></td></tr>\n</table>')
    assert "2 birleşik hücre" in result and "Sayım başladı.\n\n" + table + "\n\nSayım bitti." in md, md
    assert any(table in read(f) for f in Path(files[1], "bolumler").glob("*.md"))
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    rec, = report["tables"]
    assert rec["page"] == 1 and rec["rows"] == 3 and rec["columns"] == 3
    assert rec["merged_cells"] == [{"row": 1, "column": 1, "rowspan": 1, "colspan": 3},
                                   {"row": 2, "column": 1, "rowspan": 2, "colspan": 1}]
    assert report["counts"]["tables"] == 1 and not report["table_fallback_pages"]
    exact(files)


def test_vector_merge_tampering(tmp):
    """Metin aynı kalsa da birleşim değişikliği, hücre kayması veya ek etiket kabul edilmez."""
    files = draw_pdf(tmp, "degisen", 1, lambda p, n: vector_merge(p))
    converted(files, "--tables")
    exact(files)
    for pair in [('rowspan="2"', 'rowspan="1"'), ('colspan="3"', 'colspan="2"'),
                 ("<td>Defter</td><td></td>", "<td></td><td>Defter</td>"),
                 ("Kalem", "<strong>Kalem</strong>"), ("125,40", "129,40")]:
        out, code = replaced(files, pair)
        assert code and "BAŞARISIZ" in out and "hücre düzeni" in out, out
    assert "EKSİK [1] 5 FAZLA [1] 9" in out, out


def test_vector_merge_escaping(tmp):
    """Gerçek HTML görünümlü yazı, yıldızlar ve eksi işareti bir kez kaçırılıp geri okunur."""
    def page(p, n):
        vector_merge(p, title="<sup>2</sup> &amp; A|B **x**")
        put(p, 320, 214, "- 38,50 < 42 & 10 > 5")
    files = draw_pdf(tmp, "ozel", 1, page)
    _, md = converted(files, "--tables")
    assert "&lt;sup&gt;2&lt;/sup&gt; &amp;amp; A|B **x**" in md, md
    assert "<td>- 38,50 &lt; 42 &amp; 10 &gt; 5</td>" in md
    exact(files)
    out, code = replaced(files, ("- 38,50", "38,50"))
    assert code and "EKSİK [1] -" in out, out


def test_vector_merge_styles(tmp):
    """Kalın, italik ve üst simge hücrede HTML biçimindedir. Asıl işaretler Markdown'a dönüşmez."""
    def page(p, n):
        vector_merge(p)
        put(p, 320, 214, "Alan", font="hebo")
        put(p, 360, 214, "birim", font="heit")
        put(p, 400, 214, "10")
        put(p, 413, 209, "2", size=7)
    files = draw_pdf(tmp, "vurgu", 1, page)
    _, md = converted(files, "--tables")
    assert "<strong>Alan" in md and "<em>birim" in md and "<sup>2</sup>" in md, md
    assert "EKSİK [1] 2" in replaced(files, ("<sup>2</sup>", ""))[0]


def test_vector_merge_rectangular(tmp):
    """Sanal satır ve sütun çizgilerini aşan metin 2x2 birleşimde bir kez yazılır."""
    def page(p, n):
        for x in (50, 180, 310, 510):
            p.draw_line((x, 110), (x, 150 if x == 180 else 230))
        for y in (110, 150, 190, 230):
            p.draw_line((310 if y == 190 else 50, y), (510, y))
        for x, val in [(60, "Pazartesi"), (190, "Salı"), (320, "Çarşamba")]:
            put(p, x, 134, val)
        put(p, 165, 192, "Bakım arası")
        put(p, 320, 174, "Kesim")
        put(p, 320, 214, "Teslim")
    files = draw_pdf(tmp, "dikdortgen", 1, page)
    _, md = converted(files, "--tables")
    assert '<td rowspan="2" colspan="2">Bakım arası</td><td>Kesim</td>' in md, md
    assert md.count("Bakım arası") == 1 and "<tr><td>Teslim</td></tr>" in md


def beside_grid(p, x, y, rows, divider=0):
    """İki sütun. İç çizgi 30 punto aşağıdan başlarsa başlık birleşik, 15 ise çizgi eksik."""
    for i in range(len(rows) + 1):
        p.draw_line((x, y + 30 * i), (x + 160, y + 30 * i))
    for dx in (0, 80, 160):
        p.draw_line((x + dx, y + (divider if dx == 80 else 0)), (x + dx, y + 30 * len(rows)))
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            if text:
                put(p, x + 8 + 80 * j, y + 20 + 30 * i, text)


def separate_tables(files, pages=(1, 2)):
    """Birleşim koşulları yoksa çıktı normal --tables ile birebir aynı kalmalı."""
    _, original = converted(files, "--tables")
    _, md = converted(files, "--join-tables")
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert md == original and md.count("153") == md.count("782") == 1, md
    assert report["counts"]["tables"] == len(pages) and tuple(t["page"] for t in report["tables"]) == pages
    return md


def test_join_tables_changed_header(tmp):
    """Yalnız bir sütunun adı değişse de yeni başlık korunur."""
    def page(p, n):
        header = ("Kalem", "Adet" if n == 1 else "Tutar")
        beside_grid(p, 60, 700 if n == 1 else 80, [header, ("Kutu", "153" if n == 1 else "782")])
    md = separate_tables(draw_pdf(tmp, "baslik", 2, page))
    assert "| Kalem | Adet |" in md and "| Kalem | Tutar |" in md, md


def test_join_tables_inner_border(tmp):
    """Dış çerçeve aynı, yalnız iç sınır üç punto kaymış."""
    def page(p, n):
        y, divider = (700, 140) if n == 1 else (80, 143)
        for x in (60, divider, 220):
            p.draw_line((x, y), (x, y + 60))
        for top in (y, y + 30, y + 60):
            p.draw_line((60, top), (220, top))
        for x, header, value in [(68, "Kalem", "Kutu"), (divider + 8, "Adet", "153" if n == 1 else "782")]:
            put(p, x, y + 20, header)
            put(p, x, y + 50, value)
    separate_tables(draw_pdf(tmp, "ic-kenar", 2, page))


def test_join_tables_intervening_title(tmp):
    """Devam tablosu gibi görünse de aradaki bölüm başlığı yerinde kalır."""
    def page(p, n):
        if n == 2:
            put(p, 60, 48, "Yeni dönem", size=16)
        beside_grid(p, 60, 700 if n == 1 else 80, [("Kalem", "Adet"), ("Kutu", "153" if n == 1 else "782")])
    md = separate_tables(draw_pdf(tmp, "ara-baslik", 2, page))
    assert md.index("153") < md.index("Yeni dönem") < md.index("782"), md


def test_join_tables_blank_page(tmp):
    """Çıktıda arka arkaya gelen tabloların arasında boş bir PDF sayfası var."""
    def page(p, n):
        if n != 2:
            beside_grid(p, 60, 700 if n == 1 else 80, [("Kalem", "Adet"), ("Kutu", "153" if n == 1 else "782")])
    separate_tables(draw_pdf(tmp, "bos-sayfa", 3, page), (1, 3))


def test_join_tables_away_from_edge(tmp):
    """Yalnız ilk veya yalnız ikinci tablo sayfa kenarından uzaktaysa birleşmez."""
    def page(p, n):
        beside_grid(p, 60, positions[n - 1], [("Kalem", "Adet"), ("Kutu", "153" if n == 1 else "782")])
    for positions in [(500, 80), (700, 260)]:
        separate_tables(draw_pdf(tmp, f"uzak-{positions[0]}", 2, page))


def test_join_tables_html(tmp):
    """Birleşik hücreli iki tablo aynı başlığı taşısa da ayrı HTML bloklarında kalır."""
    def page(p, n):
        beside_grid(p, 60, 700 if n == 1 else 80, [("Depo", ""), ("Kutu", "153" if n == 1 else "782")], divider=30)
    md = separate_tables(draw_pdf(tmp, "iki-html", 2, page))
    assert md.count("<table>") == md.count('<th colspan="2">Depo</th>') == 2, md


def test_join_tables_multiple_candidates(tmp):
    """İlk sayfada birden çok tablo varsa sonuncuya otomatik devam eklenmez."""
    def page(p, n):
        if n == 1:
            beside_grid(p, 60, 120, [("Depo", "Kod"), ("Doğu", "42")])
        beside_grid(p, 60, 700 if n == 1 else 80, [("Kalem", "Adet"), ("Kutu", "153" if n == 1 else "782")])
    md = separate_tables(draw_pdf(tmp, "uc-aday", 2, page), (1, 1, 2))
    assert "| Doğu | 42 |" in md and md.count("| Kalem | Adet |") == 2, md


def continued_page(p, n):
    """Üç sayfada tek tablo. Başlık dışında da yinelenen, boş ve kaçışlı hücreler var."""
    if n == 1:
        put(p, 60, 180, "Depo listesi:", size=18, font="hebo")
    rows = [("Kayıt", "Adet"), ("A|B" if n != 2 else "", f"{n}45"), ("Aynı", "12")]
    if n == 2:
        rows += [(f"Kutu {i}", str(300 + i)) for i in range(20)]
    beside_grid(p, 60 + n - 1, 670 if n == 1 else 60, rows)
    if n == 3:
        put(p, 60, 190, "Liste sonu.")


def test_join_tables_chain(tmp):
    """Tek başlık, üç sayfa, aynı sırada bütün veri satırları ve sayfa bazında özgün özetler."""
    files = draw_pdf(tmp, "zincir", 3, continued_page)
    _, plain = converted(files, "--tables")
    path = files[2][:-3] + ".rapor.json"
    original = json.loads(read(path))["tables"]
    assert plain.count("| Kayıt | Adet |") == 3 and all("parts" not in t for t in original)
    out, md = converted(files, "--join-tables")
    report = json.loads(read(path))
    assert "s. 1–3" in out and md.count("| Kayıt | Adet |") == md.count("| --- | --- |") == 1, md
    assert md.count("| Aynı | 12 |") == 3 and md.count(r"| A\|B |") == 2, md
    assert "|  | 245 |" in md and md.index("145") < md.index("245") < md.index("345") < md.index("Liste sonu.")
    assert report["counts"]["tables"] == report["counts"]["joined_tables"] == report["block_kinds"].count("t") == 1
    table, = report["tables"]
    assert table["parts"] == [dict(t, data_rows=k) for t, k in zip(original, (2, 22, 2))]
    assert "s. 1–3" in exact(files)
    _, separate = converted(files, "--tables")
    assert separate == plain


def test_join_tables_markers(tmp):
    """Sayfa işareti boş ilk hücreyi bozmadan eklenir. Bölümde de aynı yerde kalır."""
    files = draw_pdf(tmp, "isaret", 3, continued_page)
    _, md = converted(files, "--join-tables", "--tables", "--page-markers", "--strip-colon", "--split-level", "1")
    part, = Path(files[1], "bolumler").glob("*.md")
    for text in (md, read(part)):
        assert [int(x) for x in re.findall(r"<!-- s\. (\d+) -->", text)] == [1, 2, 3], text
        assert "| Aynı | 12 |\n| <!-- s. 2 -->  | 245 |" in text, text
        assert r"| <!-- s. 3 --> A\|B | 345 |" in text and text.count("| --- |") == 1
    exact(files)


def test_join_tables_range(tmp):
    """Yalnız seçilen sayfaları birleştir. Tek sayfada normal başlık yeterli."""
    files = draw_pdf(tmp, "aralik", 3, continued_page)
    _, md = converted(files, "--join-tables", "--start-page", "2", "--page-markers")
    assert "<!-- s. 1 -->" not in md and "|  | 245 |" in md and "145" not in md
    assert "s. 2–3" in exact(files)
    _, md = converted(files, "--join-tables", "--start-page", "2", "--end-page", "2")
    assert "245" in md and "345" not in md
    assert json.loads(read(files[2][:-3] + ".rapor.json"))["counts"]["joined_tables"] == 0
    exact(files)


def test_join_tables_two_groups(tmp):
    """Sayfa numaraları ayıklanır. İkinci tablo yeni bir sayfa aralığı başlatır."""
    def page(p, n):
        title = "Mal" if n < 3 else "Ürün"
        beside_grid(p, 60, 705 if n % 2 else 70, [(title, "Adet"), (f"Kutu {n}", str(n * 40))])
        put(p, 290, 815, str(n), size=9)
    files = draw_pdf(tmp, "gruplar", 4, page)
    _, md = converted(files, "--join-tables", "--page-markers")
    assert md.count("| --- | --- |") == 2 and md.count("<!-- s.") == 4
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert [[part["page"] for part in t["parts"]] for t in report["tables"]] == [[1, 2], [3, 4]]
    assert "s. 1–2, 3–4" in exact(files)


def test_join_tables_edits(tmp):
    """Rakam, başlık, hücre sınırı, satır veya sayfa işareti değişirse sonuç başarısız."""
    files = draw_pdf(tmp, "oynanmis", 3, continued_page)
    converted(files, "--join-tables", "--page-markers")
    for pair in [("245", "248"), ("Kayıt", "Birim"), ("| Kutu 1 | 301 |", "| Kutu 13 | 01 |"),
                 ("| Kutu 3 | 303 |\n", ""), ("<!-- s. 2 --> ", ""), ("<!-- s. 3 -->", "<!-- s. 4 -->")]:
        out, code = replaced(files, pair)
        assert code and "BAŞARISIZ" in out and "hücre düzeni" in out and "Traceback" not in out, out
        if pair[0] == "245":
            assert "EKSİK [1] 5 FAZLA [1] 8" in out and "olmayan : 1 yer, 1 karakter" in out, out


def test_join_tables_bad_report(tmp):
    """Özgün tabloda yanlış sayfa aralığı, satır sayısı, özet veya sayfa işareti kullanılamaz."""
    files = draw_pdf(tmp, "rapor", 3, continued_page)
    converted(files, "--join-tables")
    path = Path(files[2][:-3] + ".rapor.json")
    report = json.loads(read(path))
    table, = report["tables"]
    a, b, c = table["parts"]
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    assert pdf2md.valid_report(report)
    for invalid in (None, [], [a], [a, a], [a, c], [a, b, c, dict(c, page=4)], [a, dict(b, data_rows=True)],
                    [a, dict(b, data_rows=0)], [a, dict(b, data_rows=10**12)], [a, dict(b, sha256="X")],
                    [dict(a, page=True), b], [a, None], [dict(a, page=2), c]):
        assert not pdf2md.valid_report(dict(report, tables=[dict(table, parts=invalid)])), invalid
    for tables in ([table, a], [table, b], [a, table], [a]):
        assert not pdf2md.valid_report(dict(report, tables=tables, block_kinds="t" * len(tables)))
    assert not pdf2md.valid_report(dict(report, page_markers=0))
    assert not pdf2md.valid_report(dict(report, counts=dict(report["counts"], tables=2)))
    assert not pdf2md.valid_report(dict(report, ocr_pages=[2]))
    for parts in ([dict(a, data_rows=3), dict(b, data_rows=21), c], [a, dict(b, sha256="0" * 64), c]):
        path.write_text(json.dumps(dict(report, tables=[dict(table, parts=parts)])), encoding="utf-8")
        out = run("verify", files[2], files[0], ok=False)
        assert "BAŞARISIZ" in out and "Traceback" not in out, out
    path.write_text(json.dumps(dict(report, page_markers=True)), encoding="utf-8")
    assert "BAŞARISIZ" in run("verify", files[2], files[0], ok=False)


def test_join_tables_filters(tmp):
    """Açıkça korunan başlık her sayfada kalır. Ortadaki tablodan satır atılırsa zincir kesilir."""
    files = draw_pdf(tmp, "filtre", 3, continued_page)
    _, md = converted(files, "--join-tables", "--keep", "Kayıt")
    assert md.count("| Kayıt | Adet |") == 3
    _, md = converted(files, "--join-tables", "--drop", "Kutu 12")
    assert md.count("| Kayıt | Adet |") == 2 and "Kutu 12" not in md and "Kutu 13" in md
    _, md = converted(files, "--join-tables", "--drop", "Kutu 12", "--keep", "Kutu 12")
    assert md.count("| Kayıt | Adet |") == 1 and "Kutu 12" in md
    exact(files)


def test_join_tables_ambiguous(tmp):
    """Sayısal ilk satır veya tablonun bittiğini belirten toplam satırı otomatik birleşimi engeller."""
    def page(p, n):
        beside_grid(p, 60, 700 if n == 1 else 80, [header, (label if n == 1 else "Çay", "153" if n == 1 else "782")])
    for i, (header, label) in enumerate([(("12", "34"), "Kutu"), (("2²", "3³"), "Kutu"),
                                         (("Kalem", "Tutar"), "Toplam"),
                                         (("Kalem", "Tutar"), "Total")]):
        separate_tables(draw_pdf(tmp, f"belirsiz{i}", 2, page))


def test_join_tables_ocr(tmp):
    """Ek metin içeren taramalar ayrı kalır. Metinli sayfalarda birleşim OCR bloğunu etkilemez."""
    def page(p, n):
        if n <= 3:
            continued_page(p, n)
        else:
            grey(p, p.rect)
    files = draw_pdf(tmp, "karma", 5, page)
    text, report = scanned_conversion(files, "--join-tables", "--page-markers")
    assert report["counts"]["tables"] == 3 and report["counts"]["joined_tables"] == 1
    assert report["ocr_table_pages"] == [4, 5] and text.count("<!-- OCR s.") == 2
    assert "yalnız PDF metin katmanı" in exact(files, "KABUL EDİLEBİLİR")


def test_join_tables_mixed_page(tmp):
    """Tarama adayı sayfada ek bir metin tablosu varsa OCR açıkken de kapalıyken de ayrı kalır."""
    def page(p, n):
        if n == 1:
            grey(p, (0, 0, 595, 670))
        beside_grid(p, 60, 700 if n == 1 else 80, [("Kalem", "Adet"), ("Kutu", str(135 * n))])
    files = draw_pdf(tmp, "tarama", 2, page)
    text, report = scanned_conversion(files, "--join-tables", "--page-markers")
    assert text.count("| Kalem | Adet |") == 2 and report["ocr_table_pages"] == [1]
    assert report["counts"]["tables"] == 3 and report["counts"]["joined_tables"] == 0
    exact(files, "KABUL EDİLEBİLİR")
    _, text = converted(files, "--join-tables")
    assert text.count("| Kalem | Adet |") == 2
    assert "yalnız görsel" in exact(files, "KABUL EDİLEBİLİR")


def test_join_html_header_rowspan(tmp):
    """Başlıktan ilk veri satırına uzanan hücreyi ikinci sayfada silme."""
    def page(p, n):
        y = 670 if n == 1 else 80
        for x in (60, 160, 260, 360):
            p.draw_line((x, y), (x, y + 90))
        for dy in (0, 30, 60, 90):
            p.draw_line((160 if dy == 30 else 60, y + dy), (360, y + dy))
        for x, text in [(68, "Grup"), (168, "Kalem"), (268, "Adet")]:
            put(p, x, y + 20, text)
        put(p, 168, y + 50, "Kutu")
        put(p, 268, y + 50, "153" if n == 1 else "782")
        put(p, 68, y + 80, "Depo")
    md = separate_tables(draw_pdf(tmp, "dikey-baslik", 2, page))
    assert md.count('<th rowspan="2">Grup</th><th>Kalem</th><th>Adet</th>') == 2, md


def grouped_header(p, n, *, right=False, numeric=False, font="helv", total=None):
    """Üç sütundan ilk veya son ikisi ortak başlıklı."""
    y = 670 if n == 1 else 80
    divider = 160 if right else 260
    for x in (60, 160, 260, 360):
        p.draw_line((x, y if x in (60, divider, 360) else y + 30), (x, y + 90))
    for dy in (0, 30, 60, 90):
        p.draw_line((160 if dy == 60 and total == "vertical" else 60, y + dy), (360, y + dy))
    put(p, 68, y + 20, "12" if numeric else "Kalem", font=font)
    put(p, divider + 8, y + 20, "34" if numeric else "Adet", font="heit" if numeric else "helv")
    put(p, 68, y + 50, "Toplam" if total == "vertical" else "Stok")
    put(p, 168, y + 50, "Kutu")
    put(p, 268, y + 50, "153" if n == 1 else "782")
    if total == "bold":
        put(p, 68, y + 80, "Toplam", font="hebo")
    put(p, 268, y + 80, "42")


def test_join_html_header(tmp):
    """İki sayfanın ortak yatay başlığı yalnız bir kez sayılır. Boş hücreler ve özetler korunur."""
    files = draw_pdf(tmp, "ortak", 2, grouped_header)
    _, separate = converted(files, "--tables")
    path = files[2][:-3] + ".rapor.json"
    before = json.loads(read(path))["tables"]
    _, md = converted(files, "--join-tables")
    assert md.count('<th colspan="2">Kalem</th>') == md.count("<table>") == md.count("</table>") == 1
    assert md.count("<td></td><td></td><td>42</td>") == 2 and md.index("153") < md.index("782")
    table, = json.loads(read(path))["tables"]
    assert table["rows"] == 5 and table["columns"] == 3 and table["merged_cells"] == before[0]["merged_cells"]
    assert table["parts"] == [dict(page=t["page"], sha256=t["sha256"], data_rows=2) for t in before]
    exact(files)
    assert converted(files, "--tables")[1] == separate


def inventory_page(p, n, merged=True):
    """Aynı başlıkla devam eden üç sütun. Bazı sayfalarda ilk veri hücresi 2×2."""
    top = 650 if n == 1 else 60
    rows = 23 if n == 2 else 3
    for k in range(rows + 1):
        y = top + 30 * k
        p.draw_line((340 if merged and k == 2 else 60, y), (470, y))
    for x in (60, 200, 340, 470):
        if merged and x == 200:
            p.draw_line((x, top), (x, top + 30))
            if rows > 3:
                p.draw_line((x, top + 90), (x, top + 30 * rows))
        else:
            p.draw_line((x, top), (x, top + 30 * rows))
    for x, title in [(68, "Ürün"), (208, "Depo"), (348, "Adet")]:
        put(p, x, top + 20, title, font="hebo")
    for k in range(1, rows):
        y = top + 30 * k + 20
        if not merged or k > 2:
            put(p, 68, y, "A|B <x> & *" if k == 1 else f"Ürün {k}", font="heit")
            put(p, 208, y, "Raf")
        elif k == 1:
            put(p, 68, y, f"Grup {n}")
        put(p, 348, y, str(100 * n + k))


def test_join_html_chain(tmp):
    """İkinci ve üçüncü sayfada birleşimler önceki veri satırları kadar kayar."""
    files = draw_pdf(tmp, "zincir-html", 3, inventory_page)
    _, md = converted(files, "--join-tables", "--page-markers", "--split-level", "1")
    section, = Path(files[1], "bolumler").glob("*.md")
    for text in (md, read(section)):
        assert text.count("<table>") == text.count("</table>") == 1
        assert text.count("<tr>") == 27 and text.count("<th>") == 3
        for n in (2, 3):
            assert f'<td rowspan="2" colspan="2"><!-- s. {n} --> Grup {n}</td>' in text, text
            assert text.count(f"<!-- s. {n} -->") == 1
    table, = json.loads(read(files[2][:-3] + ".rapor.json"))["tables"]
    assert table["merged_cells"] == [dict(row=r, column=1, rowspan=2, colspan=2) for r in (2, 4, 26)]
    assert [p["data_rows"] for p in table["parts"]] == [2, 22, 2]
    exact(files)
    _, md = converted(files, "--join-tables", "--start-page", "2", "--page-markers")
    assert "Grup 1" not in md and md.count("<table>") == 1 and "<!-- s. 3 --> Grup 3" in md
    assert "s. 2–3" in exact(files)


def test_join_html_mixed_formats(tmp):
    """İlk, orta veya son sayfa birleşimli olabilir. Düz sayfalarda HTML kaçışları doğrudan kaynaktan gelir."""
    for merged in (1, 2, 3):
        files = draw_pdf(tmp, f"karma-{merged}", 3, lambda p, n: inventory_page(p, n, n == merged))
        _, md = converted(files, "--join-tables", "--page-markers")
        assert md.count("<table>") == md.count('rowspan="2"') == md.count("Grup") == 1, md
        assert md.count("<em>A|B &lt;x&gt; &amp; *</em>") == 2 and md.count("<tr>") == 27, md
        assert md.count("<!-- s.") == 3 and md.count("<strong>Ürün</strong>") == 1
        exact(files)
        _, plain = converted(files, "--tables")
        assert plain.splitlines().count("| --- | --- | --- |") == 2 and plain.count("<table>") == 1


def test_join_html_edits(tmp):
    """Değişen rakam, konum, biçim veya geçiş işareti geçerli bir tablo sayılmaz."""
    files = draw_pdf(tmp, "duzenleme", 3, inventory_page)
    converted(files, "--join-tables", "--page-markers")
    for pair in [("<!-- s. 2 --> ", ""), ("<!-- s. 3 --> ", "<!-- s. 2 --> "),
                 ('colspan="2"><!-- s. 2 -->', 'colspan="1"><!-- s. 2 -->'),
                 ("<strong>Ürün</strong>", "Ürün"), ("<td>202</td>", "<td>209</td>")]:
        out, code = replaced(files, pair)
        assert code and "BAŞARISIZ" in out and "hücre düzeni" in out and "Traceback" not in out, out
    assert "EKSİK [1] 2 FAZLA [1] 9" in out and "olmayan : 1 yer, 1 karakter" in out, out


def test_join_html_report(tmp):
    """Birleşim başlık veya sayfa sınırını aşamaz. Parça özeti ve satır sayıları da denetlenir."""
    files = draw_pdf(tmp, "sinir", 3, inventory_page)
    converted(files, "--join-tables", "--page-markers")
    path = Path(files[2][:-3] + ".rapor.json")
    report = json.loads(read(path))
    table, = report["tables"]
    a, b, c = table["parts"]
    spans = table["merged_cells"]
    for invalid in (dict(rows=28), dict(parts=[a, dict(b, data_rows=20), c]),
                    dict(merged_cells=[dict(spans[0], row=1), *spans[1:]]),
                    dict(merged_cells=[spans[0], dict(spans[1], row=3, column=3, colspan=1), spans[2]])):
        path.write_text(json.dumps(dict(report, tables=[dict(table, **invalid)])), encoding="utf-8")
        assert "rapor bozuk" in run("verify", files[2], files[0], ok=False)
    for altered in (dict(report, page_markers=False),
                    dict(report, tables=[dict(table, parts=[a, dict(b, sha256="0" * 64), c])]),
                    dict(report, tables=[dict(table, parts=[a, dict(b, data_rows=21), dict(c, data_rows=3)])])):
        path.write_text(json.dumps(altered), encoding="utf-8")
        assert "BAŞARISIZ" in run("verify", files[2], files[0], ok=False)


def test_join_html_limit(tmp):
    """Tam sınıra kadar birleştir. Aşan sayfa, işaretiyle birlikte ayrı bir tabloya başlar."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    files = draw_pdf(tmp, "kapasite", 3, inventory_page)
    args = [SCRIPT, "convert", *files[:2], "--join-tables", "--page-markers"]
    with patch.object(pdf2md, "MAX_TABLE_CELLS", 75), patch.object(sys, "argv", args):
        pdf2md.main()
    first, second = json.loads(read(files[2][:-3] + ".rapor.json"))["tables"]
    assert first["rows"] == 25 and len(first["parts"]) == 2 and second["page"] == 3 and "parts" not in second
    assert "<!-- s. 3 -->\n\n<table>" in read(files[2])
    exact(files)


def test_join_html_header_position(tmp):
    """Başlık metni aynı olsa da kapsadığı sütunlar farklı."""
    md = separate_tables(draw_pdf(tmp, "konum", 2, lambda p, n: grouped_header(p, n, right=n == 2)))
    assert '<th colspan="2">Kalem</th><th>Adet</th>' in md and '<th>Kalem</th><th colspan="2">Adet</th>' in md


def test_join_html_header_style(tmp):
    """Yalnızca başlığın yazı biçimi değişse bile iki başlık korunur."""
    md = separate_tables(draw_pdf(tmp, "bicim", 2, lambda p, n: grouped_header(p, n, font="hebo" if n == 2 else "helv")))
    assert '<th colspan="2">Kalem</th>' in md and '<th colspan="2"><strong>Kalem</strong></th>' in md


def test_join_html_numeric_header(tmp):
    """HTML etiketlerindeki harfler sayısal satırı yazılı başlığa dönüştürmez."""
    md = separate_tables(draw_pdf(tmp, "sayilar", 2, lambda p, n: grouped_header(p, n, numeric=True, font="hebo")))
    assert md.count('<th colspan="2"><strong>12</strong></th><th><em>34</em></th>') == 2, md


def test_join_html_keep_header(tmp):
    """Açıkça korunan başlık her iki tabloda da yer alır."""
    files = draw_pdf(tmp, "koru", 2, grouped_header)
    _, original = converted(files, "--tables")
    _, md = converted(files, "--join-tables", "--keep", "Kalem")
    assert md == original and md.count('<th colspan="2">Kalem</th>') == 2, md


def test_join_html_total(tmp):
    """Son satırı kapsayan dikey toplam hücresi de kalın toplam etiketi de tabloyu bitirir."""
    for kind, cell in [("bold", "<td><strong>Toplam</strong></td>"), ("vertical", '<td rowspan="2">Toplam</td>')]:
        def page(p, n):
            grouped_header(p, n, total=kind if n == 1 else None)
        md = separate_tables(draw_pdf(tmp, kind, 2, page))
        assert cell in md and md.count('<th colspan="2">Kalem</th>') == 2, md


def test_join_tables_raw_conflict(tmp):
    """--join-tables, --tables seçeneğini kendiliğinden açar."""
    pdf, out, md = draw_pdf(tmp, "ham", 2, continued_page)
    result = run("convert", pdf, out, "--raw-text", "--join-tables", ok=False)
    assert "--raw-text" in result and "--join-tables" in result and not os.path.exists(md) and "Traceback" not in result


def test_beside_three_tables(tmp):
    """Üç tablo ortak satırlara yazılmış. Boş hücrelerde komşu tablodan değer görünmemeli."""
    def page(p, n):
        for x, title, amount in [(396, "Doğu", "312"), (216, "Batı", "254"), (36, "Kuzey", "146")]:
            beside_grid(p, x, 110, [(title, "Adet"), ("Kutu", amount), ("Dosya", "")])
    files = draw_pdf(tmp, "uc", 1, page)
    _, plain = converted(files)
    assert "| --- |" not in plain and "Kuzey Adet Batı Adet Doğu Adet" in plain, plain
    _, md = converted(files, "--tables")
    blocks = [s for s in md.strip().split("\n\n") if s.startswith("| ")]
    assert blocks == [f"| {title} | Adet |\n| --- | --- |\n| Kutu | {amount} |\n| Dosya |  |"
                      for title, amount in [("Kuzey", "146"), ("Batı", "254"), ("Doğu", "312")]], md
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert report["counts"]["tables"] == 3 and report["table_fallback_pages"] == []


def test_beside_merged_first(tmp):
    """Sağdaki tablo önce çizilmiş ve iki punto yukarıda olsa da soldaki birleşimli tablo önce gelir."""
    def page(p, n):
        beside_grid(p, 330, 108, [("Birim", "Tutar"), ("Satış", "45,60")])
        beside_grid(p, 50, 110, [("Depo", ""), ("Kalem", "17")], divider=30)
    files = draw_pdf(tmp, "hiza", 1, page)
    _, md = converted(files, "--tables", "--split-level", "1")
    assert '<th colspan="2">Depo</th>' in md and '<td>Kalem</td><td>17</td>' in md, md
    assert '</table>\n\n| Birim | Tutar |' in md and '| Satış | 45,60 |' in md, md
    assert any('</table>\n\n| Birim | Tutar |' in read(f) for f in Path(files[1], "bolumler").glob("*.md"))
    left, right = json.loads(read(files[2][:-3] + ".rapor.json"))["tables"]
    assert left["merged_cells"] == [{"row": 1, "column": 1, "rowspan": 1, "colspan": 2}]
    assert "merged_cells" not in right


def test_beside_filter(tmp):
    """Süzgeçler aynı yükseklikteki iki tabloya ayrı uygulanır."""
    def page(p, n):
        beside_grid(p, 50, 130, [("Gider", "TL"), ("Kira", "750"), ("Ulaşım", "32")])
        beside_grid(p, 330, 130, [("Gelir", "TL"), ("Bilet", "215"), ("Satış", "91")])
    files = draw_pdf(tmp, "suzgec", 1, page)
    _, md = converted(files, "--tables", "--drop", "Kira", "--keep", "215")
    assert "Kira" not in md and "750" not in md and "Ulaşım 32" in md, md
    assert "| Gelir | TL |" in md and "| Bilet | 215 |" in md and md.count("91") == 1, md
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert report["counts"]["tables"] == 1 and report["table_fallback_pages"] == [1]
    assert [d["t"] for d in report["dropped"]] == ["Kira 750"]
    _, md = converted(files, "--tables", "--drop", "Kira", "--keep", "750")
    assert "| Kira | 750 |" in md and "| Bilet | 215 |" in md, md


def test_beside_damaged_grid(tmp):
    """Yarım çizgili tablonun metni korunur, yanındaki sağlam tablo aktarılır."""
    def page(p, n):
        beside_grid(p, 50, 120, [("Mal", "Fiyat"), ("Çanta", "128")], divider=15)
        beside_grid(p, 330, 120, [("Şube", "Kod"), ("İzmir", "35")])
    files = draw_pdf(tmp, "eksik", 1, page)
    out, md = converted(files, "--tables")
    assert "ayrılamadı" in out and "Mal Fiyat" in md and "Çanta 128" in md, (out, md)
    assert "| Şube | Kod |" in md and "| İzmir | 35 |" in md, md
    assert all(md.count(s) == 1 for s in ("Mal", "Fiyat", "Çanta", "128", "Şube", "Kod", "İzmir", "35")), md
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert report["counts"]["tables"] == 1 and report["table_fallback_pages"] == [1]


def test_beside_fallback_columns(tmp):
    """Düz metne dönen çok sütunlu kısımda okuma sırası uyarısı korunur."""
    def page(p, n):
        rows = [("Birinci sütun", "İkinci sütun")] * 6
        beside_grid(p, 50, 120, rows, divider=15)
        beside_grid(p, 330, 120, [("Belge", "Kod"), ("Senet", "841")])
    files = draw_pdf(tmp, "sutunlar", 1, page)
    _, md = converted(files, "--tables")
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert report["multicolumn_pages"] == report["table_fallback_pages"] == [1], report
    assert md.count("Birinci sütun") == 6 and "| Senet | 841 |" in md, md


def test_beside_stacked(tmp):
    """Uzun tablo tamamlanmadan yan tablo başlamaz. İki sıranın arasındaki açıklama yerinde kalır."""
    def page(p, n):
        beside_grid(p, 50, 110, [("Bölge", "Kod"), ("Güney", "19"), ("Doğu", "23")])
        beside_grid(p, 330, 110, [("Depo", "Adet"), ("Merkez", "37")])
        put(p, 50, 230, "İkinci dönem.")
        beside_grid(p, 50, 260, [("Ürün", "Tür"), ("Elma", "A")])
        beside_grid(p, 330, 260, [("Birim", "Stok"), ("Çuval", "71"), ("Kasa", "84")])
        put(p, 50, 390, "Sayım bitti.")
    files = draw_pdf(tmp, "siralar", 1, page)
    _, md = converted(files, "--tables")
    assert md.count("| --- | --- |") == 4 and md.count("İkinci dönem.") == 1, md
    assert md.index("| Doğu | 23 |") < md.index("| Merkez | 37 |") < md.index("İkinci dönem.") \
        < md.index("| Elma | A |") < md.index("| Kasa | 84 |") < md.index("Sayım bitti."), md
    exact(files)


def test_beside_crossing(tmp):
    """İki dış kenarı da kesen tek metin, iki tabloya birden yazılmaz veya kaybolmaz."""
    def page(p, n):
        beside_grid(p, 50, 100, [("Sefer", "Kod"), ("Kuzey", "16"), ("Batı", "")])
        beside_grid(p, 240, 100, [("Bilet", "Tutar"), ("Toplu", "510"), ("", "84")])
        put(p, 182, 180, "Sınırı geçen yazı")
    files = draw_pdf(tmp, "kesisim", 1, page)
    _, plain = converted(files)
    out, md = converted(files, "--tables")
    assert "ayrılamadı" in out and md == plain and md.count("Sınırı geçen yazı") == 1, (out, md)
    assert json.loads(read(files[2][:-3] + ".rapor.json"))["counts"]["tables"] == 0


def test_beside_note(tmp):
    """Tabloların arasındaki not hiçbir hücreye ait değildir. Aynı satırdaki değerler kalır."""
    def page(p, n):
        beside_grid(p, 50, 100, [("Mal", "Adet"), ("Kutu", "12")])
        put(p, 225, 150, "Yeni kayıt.")
        beside_grid(p, 330, 100, [("Eşya", "Kod"), ("Karton", "36")])
    files = draw_pdf(tmp, "notlar", 1, page)
    _, md = converted(files, "--tables")
    assert md.count("Yeni kayıt.") == 1 and "\n\nYeni kayıt.\n" in md, md
    _, md = converted(files, "--tables", "--drop", "Yeni kayıt")
    assert "Yeni kayıt" not in md and "| Kutu | 12 |" in md and "| Karton | 36 |" in md, md


def test_beside_edge_numbers(tmp):
    """Tablonun yanından ayrılan değerler sayfa numarasına benzese de üst/altbilgi sayılmaz."""
    def page(p, n):
        for y, amount in [(20, "327"), (730, "681")]:
            beside_grid(p, 50, y, [("Kalem", "TL"), ("Kira", "750")])
            put(p, 470, y + 50, amount)
        put(p, 72, 280, "Dönem özeti.")
    files = draw_pdf(tmp, "kenar", 1, page)
    _, md = converted(files, "--tables")
    assert md.count("327") == md.count("681") == 1, md
    assert not json.loads(read(files[2][:-3] + ".rapor.json"))["dropped"]
    _, md = converted(files, "--tables", "--drop", "^681$")
    assert "681" not in md and "327" in md and md.count("| Kira | 750 |") == 2, md


def test_beside_verify_order(tmp):
    """PDF'te iki tablonun satırları iç içe. Konumlar özgün çıktıyı doğrular, tutar değişimini gizlemez."""
    def page(p, n):
        put(p, 42, 93, "Dönem başı.")
        for x in (50, 330):
            beside_grid(p, x, 135, [("", "")] * 3)
        for i, row in enumerate([("Gider", "Tutar", "Gelir", "Tutar"), ("Kira", "752,13", "Bilet", "215,54"),
                                 ("Ulaşım", "32,35", "Satış", "91,25")]):
            for x, value in zip((58, 138, 338, 418), row):
                put(p, x, 155 + 30 * i, value)
        put(p, 42, 285, "Gün sonu.")
    files = draw_pdf(tmp, "icice", 1, page)
    _, md = converted(files, "--tables", "--page-markers")
    left, right = [s for s in md.split("\n\n") if s.startswith("| ")]
    assert md.count("<!-- s. 1 -->") == 1 and "32,35" in left and "215,54" in right, md
    if shutil.which("pdftotext"):
        exact(files)
    else:
        out = subprocess.run([sys.executable, SCRIPT, "verify", files[2], files[0]], capture_output=True, text=True,
                             encoding="utf-8")
        assert "yerleşik motor" in out.stdout and "TAM EŞLEŞME" not in out.stdout, out
    for pair in (("752,13", "725,13"), (left + "\n\n" + right, right + "\n\n" + left)):
        out, code = replaced(files, pair)
        assert code and "BAŞARISIZ" in out and "hücre düzeni" in out and "-bbox" not in out, out


def test_beside_mixed_order(tmp):
    """İlk sayfada ham sıra doğru. İkincide sözcük kutuları ilk sayfanın sırasını bozmadan uygulanır."""
    def page(p, n):
        put(p, 42, 93, f"Dönem başı {n}.")
        pair = [(50, [("Kalem", "Tutar"), ("Kira", "750"), ("Ulaşım", "320")]),
                (330, [("Gelir", "Adet"), ("Bilet", "215"), ("Satış", "194")])]
        for x, rows in (pair if n == 1 else reversed(pair)):
            beside_grid(p, x, 135, rows)
        put(p, 42, 285, "Gün sonu.")
    files = draw_pdf(tmp, "sira", 2, page)
    _, md = converted(files, "--tables", "--page-markers")
    assert md.count("| Satış | 194 |") == 2 and md.count("| Ulaşım | 320 |") == 2
    assert [t["page"] for t in json.loads(read(files[2][:-3] + ".rapor.json"))["tables"]] == [1, 1, 2, 2]
    if shutil.which("pdftotext"):
        exact(files)


def test_beside_boxes_limits(tmp):
    """Eksik, fazla, yer değiştirmiş veya tablodan taşmış sözcük kutularına güvenme."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    def page(p, n):
        beside_grid(p, 330, 100, [("Ad", "Kod"), ("Çay", "48")])
        beside_grid(p, 50, 100, [("Mal", "Adet"), ("Kutu", "73")])
    pdf, _, _ = draw_pdf(tmp, "kutular", 1, page)
    with pdf2md.Document(pdf) as doc:
        sheet = doc.page(1, grids=True)
    raw = "Ad Kod Çay 48 Mal Adet Kutu 73"
    words = [f'<word xMin="{x}" yMin="{y}" xMax="{x + 28}" yMax="{y + 10}">{word}</word>'
             for x, y, word in zip((338, 418, 338, 418, 58, 138, 58, 138), (110, 110, 140, 140) * 2, raw.split())]
    def boxes(lines, code=0):
        result = subprocess.CompletedProcess([], code, '<page width="595">' + "".join(lines) + "</page>")
        with patch.object(pdf2md.subprocess, "run", return_value=result):
            return pdf2md.beside_table_text(pdf, sheet, raw, 2)
    assert boxes(words).split() == "Mal Adet Kutu 73 Ad Kod Çay 48".split()
    assert boxes(words, 1) is None
    for bad in (words[:-1], words * 2, words[::-1], [words[0].replace('xMin="338"', 'xMin="325"'), *words[1:]]):
        assert boxes(bad) is None


def test_vector_merge_mixed(tmp):
    """Önce HTML sonra normal Markdown. Filtre yalnız ilk tablonun biçimini etkiler."""
    def page(p, n):
        vector_merge(p)
        put(p, 50, 270, "Ek bilgiler.")
        for y in (300, 340, 380):
            p.draw_line((50, y), (310, y))
        for x in (50, 180, 310):
            p.draw_line((x, 300), (x, 380))
        for y, key, val in [(324, "Birim", "Adet"), (364, "Kutu", "15")]:
            put(p, 60, y, key)
            put(p, 190, y, val)
    files = draw_pdf(tmp, "iki", 1, page)
    _, md = converted(files, "--tables", "--drop", "Kalem", "--keep", "125")
    assert md.index("</table>") < md.index("Ek bilgiler.") < md.index("| Birim | Adet |")
    exact(files)
    _, md = converted(files, "--tables", "--drop", "Kalem")
    assert "Kalem" not in md and "125,40" not in md and "Defter" in md and "<table>" not in md
    assert "| Kutu | 15 |" in md
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert report["table_fallback_pages"] == [1] and report["counts"]["tables"] == 1


def test_vector_merge_report(tmp):
    """Çakışan, aşırı büyük veya görünür biçimle uyumsuz rapor tam eşleşme alamaz."""
    files = draw_pdf(tmp, "rapor", 1, lambda p, n: vector_merge(p))
    converted(files, "--tables")
    path = Path(files[2][:-3] + ".rapor.json")
    report = json.loads(read(path))
    rec, = report["tables"]
    first, second = rec["merged_cells"]
    for invalid in (dict(rows=True), dict(columns=100000), dict(merged_cells=None),
                    dict(merged_cells=[first, first]), dict(merged_cells=[dict(first, colspan=4)])):
        report["tables"] = [dict(rec, **invalid)]
        path.write_text(json.dumps(report), encoding="utf-8")
        assert "rapor bozuk" in run("verify", files[2], files[0], ok=False)
    report["tables"] = [dict(rec, merged_cells=[dict(first, colspan=2), second])]
    path.write_text(json.dumps(report), encoding="utf-8")
    assert "BAŞARISIZ" in run("verify", files[2], files[0], ok=False)


def test_vector_merge_border(tmp):
    """Sanal çizgiden geçmek serbest, gerçek hücre sınırından geçmek belirsizdir."""
    def page(p, n):
        vector_merge(p)
        put(p, 284, 214, "Sınırı aşan")
    files = draw_pdf(tmp, "tasan", 1, page)
    _, plain = converted(files)
    result, md = converted(files, "--tables")
    assert md == plain and "Sınırı aşan" in md and "ayrılamadı" in result, (result, md)
    assert json.loads(read(files[2][:-3] + ".rapor.json"))["table_fallback_pages"] == [1]


def test_vector_merge_layout_order(tmp):
    """Tablodan sonra çizilmiş üst satır, konumla bağımsız olarak doğrulanır. Değişik içeriği kabul etme."""
    import contextlib, io
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    title = "Malzemelerin dönem sonu sayımı"
    def page(p, n):
        vector_merge(p)
        put(p, 50, 70, title)
    files = draw_pdf(tmp, "sira", 1, page)
    _, md = converted(files, "--tables")
    table = "Stok\nOrtak Kalem 125,40\nDefter"
    raw, visible = table + "\n" + title, title + "\n" + table

    def verify():
        stream = io.StringIO()
        with patch.object(sys, "argv", [SCRIPT, "verify", files[2], files[0]]), \
                patch.object(pdf2md, "reference_pages", return_value=([[(1, raw)]], "pdftotext")), \
                patch.object(pdf2md, "pdftotext", return_value=([visible], [])) as check, \
                contextlib.redirect_stdout(stream):
            try:
                pdf2md.main()
            except SystemExit as exc:
                return exc.code, stream.getvalue(), check
        raise AssertionError("verify çıkış kodu vermedi")

    code, out, check = verify()
    assert code == 0 and "TAM EŞLEŞME" in out and "pdftotext -layout" in out, out
    assert check.call_count == 1 and check.call_args.args[-1] == ["-layout"]
    for old, new in (("125,40", "125,04"), ('rowspan="2"', 'rowspan="1"'), (title, "Farklı başlık")):
        Path(files[2]).write_text(md.replace(old, new), encoding="utf-8")
        code, out, check = verify()
        assert "TAM EŞLEŞME" not in out and not check.called, out


def test_vector_merge_layout_limits(tmp):
    """Atlanan sayfa, sayfa değiştiren metin ve farklı sıra bağımsız doğrulama sayılmaz."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    files = draw_pdf(tmp, "sinir", 2, lambda p, n: vector_merge(p))
    raw = [(1, "Kuzey merkezi\nStok"), (2, "Güney merkezi\nDepo")]
    expected = ["Stok Kuzey merkezi", "Depo Güney merkezi"]
    before = {"a": len(pdf2md.clean("".join(expected))), "removed": {}}
    for texts, skipped in ((expected, [2]), (expected[:1], []),
                           (["Stok Kuzey", "merkezi Depo Güney merkezi"], []),
                           ([raw[0][1], raw[1][1]], []), (["Stok Kuzey merkezi", "Depo Güney merkez"], [])):
        with patch.object(pdf2md, "pdftotext", return_value=(texts, skipped)):
            assert pdf2md.table_order_match(files[0], raw, {}, pdf2md.clean("".join(expected)), "", before) is None


def test_vector_merge_with_ocr(tmp):
    """HTML biçimi ortak olsa da yalnızca taramadan gelen tabloyu metin karşılaştırması dışında tut."""
    def page(p, n):
        if n == 1:
            vector_merge(p)
        else:
            grey(p, p.rect)
    files = draw_pdf(tmp, "iki-kaynak", 2, page)
    text, report = scanned_conversion(files, "--page-markers", **merged_scan())
    assert text.count("<table>") == 2 and report["counts"]["tables"] == 2
    assert [t["page"] for t in report["tables"]] == [1] and report["ocr_table_pages"] == [2]
    assert "4 birleşik hücre" in exact(files, "KABUL EDİLEBİLİR")
    out, code = replaced(files, ("125,40", "120,40"))
    assert code and "BAŞARISIZ" in out and "EKSİK [1] 5 FAZLA [1] 0" in out, out
    assert "OCR metni" in replaced(files, ("12,00 TL", "19,00 TL"))[0]


def test_tables_text_on_border(tmp):
    """Yatay sınırdaki rakamı bir sonraki satıra koymak yerine tablo biçiminden vazgeç."""
    def page(p, n):
        for y in (150, 180, 210, 240):
            p.draw_line((50, y), (280, y))
        for x in (50, 165, 280):
            p.draw_line((x, 150), (x, 240))
        put(p, 60, 166, "Madde")
        put(p, 172, 166, "Tutar")
        put(p, 60, 196, "İlk")
        put(p, 172, 210.75, "512")
        put(p, 60, 226, "İkinci")
    files = draw_pdf(tmp, "cizgi", 1, page)
    out, md = converted(files, "--tables")
    assert "0 Markdown tablosu" in out and md.index("İlk") < md.index("512") < md.index("İkinci"), (out, md)


def scanned_grid():
    """150 dpi, üç satır ve üç sütun. Test için yazıyı ayrı bir TSV çıktısı sağlıyor."""
    pixels = bytearray(b"\xff" * (400 * 300))
    for y in (50, 110, 170, 230):
        pixels[y * 400 + 40:y * 400 + 341] = bytes(301)
    for x in (40, 140, 240, 340):
        pixels[50 * 400 + x:231 * 400 + x:400] = bytes(181)
    return pixels


def test_scanned_grids_order(tmp):
    """Aynı hizadaki tablolar ortak satır ya da sütun sayılmadan okuma sırasıyla döner."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    from tarama_izgara import grid_candidates
    pixels = scanned_grid()
    xs, ys = [40, 140, 240, 340], [50, 110, 170, 230]
    assert grid_candidates(b"\xff" * len(pixels), 400, 300, 150) is None
    beside = b"".join(pixels[i:i + 400] * 2 for i in range(0, len(pixels), 400))
    for image, dx, dy in ((pixels * 2, 0, 300), (beside, 400, 0)):
        grids = grid_candidates(image, 400 + dx, 300 + dy, 150)
        assert [(g.xs, g.ys, g.spans) for g in grids] == [
            (xs, ys, {}), ([x + dx for x in xs], [y + dy for y in ys], {})]
    # Sağ tablo birkaç piksel yukarıdaysa bile önce sol tablo gelir.
    right = pixels[400 * 3:] + b"\xff" * (400 * 3)
    image = b"".join(pixels[i:i + 400] + right[i:i + 400] for i in range(0, len(pixels), 400))
    assert [g.xs[0] for g in grid_candidates(image, 800, 300, 150)] == [40, 440]


def test_scanned_grids_spans(tmp):
    """İkinci tablonun tam genişlikte başlığı ve iki satır yüksekliğinde son hücresi."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    from tarama_izgara import grid_candidates
    pixels = scanned_grid()
    for x in (140, 240):
        pixels[51 * 400 + x:110 * 400 + x:400] = b"\xff" * 59
    pixels[170 * 400 + 241:170 * 400 + 340] = b"\xff" * 99
    first, second = grid_candidates(scanned_grid() + pixels, 400, 600, 150)
    assert first.spans == {}
    assert second.spans == {(0, 0): (1, 3), (1, 2): (2, 1)}


def test_scanned_grids_rectangular_merge(tmp):
    """İki yönlü birleşme yalnız dikdörtgeni tamamlıyorsa geçerli."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    from tarama_izgara import grid_candidates
    pixels = scanned_grid()
    pixels[51 * 400 + 140:110 * 400 + 140:400] = b"\xff" * 59
    pixels[110 * 400 + 41:110 * 400 + 140] = b"\xff" * 99
    assert grid_candidates(pixels, 400, 300, 150) == []  # L biçiminde
    pixels[110 * 400 + 140:170 * 400 + 140:400] = b"\xff" * 60
    pixels[110 * 400 + 141:110 * 400 + 240] = b"\xff" * 99
    # Yazı birleşimin ortasındaki sanal kesişimden geçebilir.
    pixels[110 * 400 + 132:110 * 400 + 148] = bytes(16)
    grid, = grid_candidates(pixels, 400, 300, 150)
    assert grid.spans == {(0, 0): (2, 2)}


def test_scanned_grids_partial_edges(tmp):
    """Kısmen silinmiş kenar ya da tek satırdaki kesik ayraç birleşme sayılmaz."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    from tarama_izgara import grid_candidates
    for x, step in ((40, 1), (140, 1), (140, 10)):
        pixels = scanned_grid()
        for y in range(120, 161, step):
            pixels[y * 400 + x] = 255
        assert grid_candidates(pixels, 400, 300, 150) == [], (x, step)


def test_scanned_grid_borders(tmp):
    """Kopuk veya birleşik hücrede ve yan yana tablolarda sınırlar uydurulmaz."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    from tarama_izgara import grid_candidate
    pixels = scanned_grid()
    assert grid_candidate(pixels, 400, 300, 150) == ([40, 140, 240, 340], [50, 110, 170, 230])
    assert grid_candidate(b"\xff" * len(pixels), 400, 300, 150) is None
    for start, end in ((51, 110), (135, 140), (171, 230)):
        broken = pixels.copy()
        broken[start * 400 + 140:end * 400 + 140:400] = b"\xff" * (end - start)
        assert grid_candidate(broken, 400, 300, 150) == ([], [])
    pair = b"".join(bytes(pixels[i:i + 400]) * 2 for i in range(0, len(pixels), 400))
    assert grid_candidate(pair, 800, 300, 150) == ([], [])


def test_scanned_grid_dashed(tmp):
    """Sık kesintili çizginin iki yanındaki hücreleri birleştirme."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    from tarama_izgara import grid_candidate
    for horizontal in (False, True):
        pixels = scanned_grid()
        if horizontal:
            pixels[110 * 400 + 41:110 * 400 + 340:10] = b"\xff" * 30
        else:
            pixels[51 * 400 + 140:230 * 400 + 140:4000] = b"\xff" * 18
        assert grid_candidate(pixels, 400, 300, 150) == ([], [])


def test_scanned_grid_short_dashes(tmp):
    """Tamamı kısa kesiklerden oluşan iç ayraç, sütun veya satır kaybına yol açmasın."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    from tarama_izgara import grid_candidates
    for offset, stride, size in ((400 * 50 + 140, 400, 60), (400 * 110 + 40, 1, 100)):
        for dark, space in ((15, 5), (4, 4), (2, 6), (8, 12)):
            pixels = scanned_grid()
            for pos in range(1, 3 * size):
                if pos % size and (pos - 1) % (dark + space) >= dark:
                    pixels[offset + pos * stride] = 255
            assert grid_candidates(pixels, 400, 300, 150) == [], (stride, dark, space)


def scanned_words():
    """Birden çok sözcük, boş hücre, çizgi, aynı numaralı satırları olan ayrı metin blokları."""
    header = "level page_num block_num par_num line_num word_num left top width height conf text"
    lines = [header.replace(" ", "\t")]
    for block, y, words in [
            (1, 12, [(50, "Özet")]), (2, 50, [(40, " ")]),
            (3, 65, [(50, "Ad"), (150, "Kod"), (250, "Tutar")]),
            (3, 125, [(50, "İşlem"), (150, "A|B"), (250, "12,00"), (300, "TL")]),
            (3, 185, [(50, "Gider"), (250, "35,00")]),
            (4, 255, [(50, "ONAY")])]:
        for i, (x, text) in enumerate(words, 1):
            confidence = 72 if y == 125 and x >= 250 else 96
            lines.append(f"5\t1\t{block}\t1\t{y // 60 + 1}\t{i}\t{x}\t{y}\t35\t10\t{confidence}\t{text}")
    return "\n".join(lines) + "\n"


def test_scanned_table_uncertainty(tmp):
    """Sınırı kesen sözcük, okunmayan dolu hücre veya eksik konum verisinde düz OCR korunur."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import yerel_ocr
    original = scanned_words()
    for tsv in ("düz çıktı", original + "5\t1\n", original.replace("\t150\t125", "\t135\t125"),
                original.replace("\t250\t185", "\t350\t185"), original.replace("\t125\t35", "\t165\t35"),
                original.replace("\t72\t", "\tnan\t"), original.replace("\t35\t10\t", "\t?\t10\t"), original):
        pixels = scanned_grid()
        if tsv == original:  # Hücre boş sanıldı ama görüntüde koyu iz var.
            pixels[190 * 400 + 150:190 * 400 + 180] = bytes(30)
        with patch.object(yerel_ocr, "_render", return_value=(150, 400, 300, bytes(pixels))), \
                patch.object(yerel_ocr, "_run", side_effect=[tsv, "Özet\nGider 35,00\nONAY"]) as ocr:
            result = yerel_ocr._read_page(None, "tesseract", "tur", "s. 1", True)
        assert ocr.call_count == 2 and result.candidate and not result.tables, result
        assert result.lines == ["Özet", "Gider 35,00", "ONAY"]


def scanned_conversion(files, *opts, tsv=None, pixels=None, readings=(), width=400, scans=None):
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md, yerel_ocr
    argv = [SCRIPT, "convert", *files[:2], "--ocr", *opts]
    if "--join-tables" not in opts:
        argv.append("--tables")
    answers = iter(readings)
    pages = iter(scans) if scans is not None else None
    pixels = bytes(pixels or scanned_grid())

    def render(page):
        nonlocal pixels, tsv
        if pages is not None:
            pixels, tsv = next(pages)
        return 150, width, len(pixels) // width, pixels

    def recognize(command, label, image=None, *, timeout=None):
        if image is None:
            return "tur\n"
        if "--psm" in command:
            assert command[-2:] == ["--psm", "6"] and 0 < timeout <= 3
            assert image.startswith(b"P5\n") and len(image) < 100 * 60
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer
        assert image.startswith(f"P5\n{width} {len(pixels) // width}\n255\n".encode())
        if "tessedit_create_tsv=1" in command:
            return tsv or scanned_words()
        return "Özet\nGider 35,00\nONAY\n"

    with patch.object(sys, "argv", argv), patch.object(yerel_ocr.shutil, "which", return_value="tesseract"), \
            patch.object(yerel_ocr, "_render", render), \
            patch.object(yerel_ocr, "_run", recognize):
        pdf2md.main()
    return read(files[2]), json.loads(read(files[2][:-3] + ".rapor.json"))


def continued_scan(n, *, top=20, divider=0, span=None, note=False):
    """150 dpi. Normalde hem üst hem alt %15'e ulaşan tek tablo. Yalnız gövdede güven düşük."""
    pixels = bytearray(b"\xff" * (400 * 220))
    xs = [40, 140 + divider, 240, 340]
    covered = {"header": 1, "body": 2}.get(span)
    for i in range(4):
        y = top + 60 * i
        left = xs[1] if i == covered else xs[0]
        pixels[y * 400 + left:y * 400 + 341] = bytes(341 - left)
    for x in xs:
        start = top + 60 if span == "wide" and x == xs[1] else top
        pixels[start * 400 + x:(top + 181) * 400 + x:400] = bytes(top + 181 - start)
    words = [scanned_words().splitlines()[0]]
    rows = [("Ad", "Kod", "Tutar"), ("İşlem", "A|B<&", str(n * 100 + 12)), ("Gider", "", "35")]
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            if not text or (j == 0 and i == covered):
                continue
            confidence = 72 if (i, j) == (1, 2) else 96
            x, y = xs[j] + 10, top + i * 60 + 15
            words.append(f"5\t1\t1\t1\t{i + 1}\t{j + 1}\t{x}\t{y}\t35\t10\t{confidence}\t{text}")
    if note:
        words.append("5\t1\t2\t1\t1\t1\t50\t206\t35\t10\t96\tONAY")
    return bytes(pixels), "\n".join(words)


def test_join_scans_chain(tmp):
    """Üç sayfa bir tablo. Sayı ve güven kayıtlarında hücrelerin kaynak sayfası ve satırı korunur."""
    files = draw_pdf(tmp, "tarama-zincir", 3, lambda p, n: grey(p, p.rect))
    scans = [continued_scan(n) for n in (1, 2, 3)]
    header = "| Ad | Kod | Tutar |"
    plain, before = scanned_conversion(files, scans=scans)
    assert plain.count(header) == plain.count("<!-- OCR s.") == 3
    text, report = scanned_conversion(files, "--join-tables", "--ocr-check-numbers", scans=scans,
                                      readings=["112", "35", "217", "35", "312", "35"])
    assert "<!-- OCR s. 1–3 -->\n" + header in text and text.count(header) == text.count("<!-- /OCR -->") == 1
    assert text.count(r"| İşlem | A\|B\<& |") == text.count("| Gider |  | 35 |") == 3, text
    assert text.index("112") < text.index("212") < text.index("312") and "217" not in text
    assert report["counts"]["tables"] == report["counts"]["joined_tables"] == 1
    assert report["counts"]["paragraphs"] == 0 and report["block_kinds"] == "o"
    assert report["ocr_tables"] == before["ocr_tables"] and report["ocr_table_pages"] == [1, 2, 3]
    block, = report["ocr_blocks"]
    assert [(p["page"], p["data_rows"]) for p in block["parts"]] == [(1, 2), (2, 2), (3, 2)]
    assert report["ocr_low_confidence_cells"] == [{"page": n, "row": 2, "column": 3} for n in (1, 2, 3)]
    checks = report["ocr_number_checks"]
    assert [(c["page"], c["row"]) for c in checks] == [(n, r) for n in (1, 2, 3) for r in (2, 3)]
    assert checks[2] == dict(page=2, row=2, column=3, status="different", first="212", second="217")
    out = run("verify", files[2], files[0], ok=False)
    assert "GÖRSEL KONTROL GEREKLİ" in out and "s. 2 satır 2 sütun 3" in out, out
    assert scanned_conversion(files, scans=scans)[0] == plain


def test_join_scans_range(tmp):
    files = draw_pdf(tmp, "tarama-aralik", 4, lambda p, n: grey(p, p.rect))
    text, report = scanned_conversion(files, "--join-tables", "--page-markers", "--split-level", "1",
                                      "--start-page", "2", "--end-page", "3", scans=[continued_scan(2), continued_scan(3)])
    assert report["ocr_table_pages"] == [2, 3] and report["ocr_blocks"][0]["page"] == 2
    section, = Path(files[1], "bolumler").glob("*.md")
    for md in (text, read(section)):
        assert "<!-- s. 2 -->\n\n<!-- OCR s. 2–3 -->" in md and md.count("<!-- s. 3 -->") == 1
        assert "| <!-- s. 3 --> İşlem |" in md and md.count("| --- | --- | --- |") == 1
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def test_join_scans_html(tmp):
    """Herhangi bir parçada birleşim varsa tüm tablo HTML olur. Kaynak ve çıktı konumları ayrıdır."""
    files = draw_pdf(tmp, "tarama-html", 2, lambda p, n: grey(p, p.rect))
    for merged in ((1,), (2,), (1, 2)):
        scans = [continued_scan(n, span="body" if n in merged else None) for n in (1, 2)]
        text, report = scanned_conversion(files, "--join-tables", "--page-markers", scans=scans)
        assert text.count("<table>") == text.count("</table>") == text.count("<th>Ad</th>") == 1
        assert text.count("A|B&lt;&amp;") == 2 and text.count('rowspan="2"') == len(merged)
        tag = '<td rowspan="2">' if 2 in merged else "<td>"
        assert tag + "<!-- s. 2 --> İşlem" in text
        block, = report["ocr_blocks"]
        assert block["rows"] == 5 and block["columns"] == 3
        assert [s["row"] for s in block["merged_cells"]] == [2 * n for n in merged]
        assert [s["row"] for t in report["ocr_tables"] for s in t["merged_cells"]] == [2] * len(merged)
        assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def test_join_scans_wide_header(tmp):
    """İki sayfada da yatay birleşen başlık çıktıdaki tek satırda, kaynaklarda birer kez bulunur."""
    files = draw_pdf(tmp, "tarama-yatay", 2, lambda p, n: grey(p, p.rect))
    scans = [continued_scan(n, span="wide") for n in (1, 2)]
    text, report = scanned_conversion(files, "--join-tables", scans=scans)
    assert text.count('<th colspan="2">Ad Kod</th><th>Tutar</th>') == 1 and text.count("<tr>") == 5
    block, = report["ocr_blocks"]
    assert block["merged_cells"] == [dict(row=1, column=1, rowspan=1, colspan=2)]
    assert all(t["merged_cells"] == block["merged_cells"] for t in report["ocr_tables"])
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def test_join_scans_geometry(tmp):
    """150 dpi'de dört piksel 1,92 punto, beş piksel 2,4 puntodur. Yalnız iç çizgi kayıyor."""
    files = draw_pdf(tmp, "tarama-geometri", 2, lambda p, n: grey(p, p.rect))
    for first, second, joined in [(20, 20, True), (1, 20, False), (20, 38, False)]:
        scans = [continued_scan(1, top=first), continued_scan(2, top=second, divider=4)]
        text, report = scanned_conversion(files, "--join-tables", scans=scans)
        assert report["counts"]["tables"] == text.count("| Ad |") == (1 if joined else 2), text
    scans = [continued_scan(1), continued_scan(2, divider=5)]
    text, report = scanned_conversion(files, "--join-tables", scans=scans)
    assert report["counts"]["joined_tables"] == 0 and text.count("| Ad |") == 2


def test_join_scans_boundaries(tmp):
    """Başlık, güven veya aradaki metin belirsizse iki sayfanın özgün çıktısı birebir korunur."""
    files = draw_pdf(tmp, "tarama-kosul", 2, lambda p, n: grey(p, p.rect))
    first = continued_scan(1)
    pixels, tsv = first
    second = continued_scan(2)
    uncertain = (pixels, tsv.replace("\t96\tKod", "\t72\tKod"))
    numeric = (pixels, tsv.replace("Kod", "321").replace("Tutar", "456"))
    for scans in [[first, (pixels, tsv.replace("Tutar", "Adet"))], [uncertain, second], [second, uncertain],
                  [numeric] * 2, [(pixels, tsv.replace("Gider", "Toplam")), second],
                  [continued_scan(1, note=True), second], [continued_scan(1, span="header")] * 2]:
        before, _ = scanned_conversion(files, scans=scans)
        text, report = scanned_conversion(files, "--join-tables", scans=scans)
        assert text == before and report["counts"]["tables"] == 2 and report["counts"]["joined_tables"] == 0


def test_join_scans_header_check(tmp):
    """Sayısal başlığı ikinci okumada doğrulanamayan taramanın başlığını silme."""
    files = draw_pdf(tmp, "tarama-cift", 2, lambda p, n: grey(p, p.rect))
    scans = [(pixels, tsv.replace("Kod", "Kod7")) for pixels, tsv in (continued_scan(1), continued_scan(2))]
    for second, status in [("Kod7", "match"), ("Kod1", "different"), ("", "unreadable")]:
        # Düşük güvenli gövde hücresi her sayfada başlık hücresinden önce okunur.
        text, report = scanned_conversion(files, "--join-tables", "--ocr-check-numbers", scans=scans,
                                          readings=["112", "Kod7", "35", "212", second, "35"])
        assert report["counts"]["tables"] == text.count("Kod7") == (1 if status == "match" else 2)
        assert report["ocr_number_checks"][3]["status"] == status


def test_join_scans_filters(tmp):
    files = draw_pdf(tmp, "tarama-filtre", 2, lambda p, n: grey(p, p.rect))
    scans = [continued_scan(1), continued_scan(2)]
    text, report = scanned_conversion(files, "--join-tables", "--keep", "Kod", scans=scans)
    assert text.count("| Ad |") == 2 and report["counts"]["joined_tables"] == 0
    text, report = scanned_conversion(files, "--join-tables", "--drop", "212", "--keep", "212", scans=scans)
    assert text.count("| Ad |") == 1 and "212" in text and report["counts"]["joined_tables"] == 1
    text, report = scanned_conversion(files, "--join-tables", "--drop", "212", scans=scans)
    assert "212" not in text and "112" in text and "35" in text
    assert report["ocr_table_pages"] == [1] and report["table_fallback_pages"] == [2]
    assert report["counts"]["joined_tables"] == 0 and report["counts"]["tables"] == 1


def test_join_scans_limit(tmp):
    """Tam sınırda iki sayfa sığar. Sonraki iki sayfa yeni bir grup oluşturur."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    files = draw_pdf(tmp, "tarama-sinir", 4, lambda p, n: grey(p, p.rect))
    with patch.object(pdf2md, "MAX_TABLE_CELLS", 15):
        scans = [continued_scan(n, span="body") for n in range(1, 5)]
        text, report = scanned_conversion(files, "--join-tables", "--page-markers", scans=scans)
        assert pdf2md.valid_report(report)
    assert text.count("<table>") == report["counts"]["tables"] == report["counts"]["joined_tables"] == 2
    assert "<!-- OCR s. 1–2 -->" in text and "<!-- s. 3 -->\n\n<!-- OCR s. 3–4 -->" in text
    assert [b["rows"] for b in report["ocr_blocks"]] == [5, 5]
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def test_join_scans_multiple_tables(tmp):
    """Bir sayfada birden çok tablo varsa yalnız tekil tablolardan oluşan devamı birleştir."""
    files = draw_pdf(tmp, "tarama-coklu", 3, lambda p, n: grey(p, p.rect))
    pair = two_scans()
    scans = [(pair["pixels"], pair["tsv"]), continued_scan(2), continued_scan(3)]
    text, report = scanned_conversion(files, "--join-tables", "--page-markers", scans=scans)
    assert report["counts"]["tables"] == 3 and report["counts"]["joined_tables"] == 1
    assert report["counts"]["paragraphs"] == 3 and report["ocr_table_pages"] == [1, 2, 3]
    assert text.count("| --- | --- | --- |") == 3 and "<!-- OCR s. 2–3 -->" in text
    assert [(t["page"], t["table"]) for t in report["ocr_tables"]] == [(1, 1), (1, 2), (2, 1), (3, 1)]
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def test_join_scans_break(tmp):
    """Boş sayfa üzerinden atlama. Metin katmanlı bir damga da taramanın parçası olmasın."""
    def page(p, n):
        if n != 2:
            grey(p, p.rect)
        if n == 5:
            put(p, 60, 810, "İmzalandı")
    files = draw_pdf(tmp, "tarama-ara", 5, page)
    pages = [1, 3, 4, 5]
    text, report = scanned_conversion(files, "--join-tables", "--page-markers", scans=[continued_scan(n) for n in pages])
    assert report["ocr_table_pages"] == pages and [b["page"] for b in report["ocr_blocks"]] == [1, 3, 5]
    assert report["counts"]["tables"] == 3 and report["counts"]["joined_tables"] == 1
    assert "<!-- OCR s. 3–4 -->" in text and text.count("İmzalandı") == 1
    exact(files, "KABUL EDİLEBİLİR")


def test_join_scans_mixed(tmp):
    """Aynı belgede metin ve görüntü tabloları kendi aralarında birleşir. OCR bloğu doğrulamadan ayrılır."""
    files = draw_pdf(tmp, "tarama-karma", 5, lambda p, n: continued_page(p, n) if n <= 3 else grey(p, p.rect))
    text, report = scanned_conversion(files, "--join-tables", "--page-markers", scans=[continued_scan(4), continued_scan(5)])
    assert report["counts"]["tables"] == report["counts"]["joined_tables"] == 2
    assert text.count("| Kayıt | Adet |") == text.count("<!-- OCR s. 4–5 -->") == 1
    assert report["ocr_table_pages"] == [4, 5] and len(report["tables"]) == 1
    assert "yalnız PDF metin katmanı" in exact(files, "KABUL EDİLEBİLİR")


def test_join_scans_edits(tmp):
    files = draw_pdf(tmp, "tarama-fark", 2, lambda p, n: grey(p, p.rect))
    scanned_conversion(files, "--join-tables", "--page-markers", scans=[continued_scan(1), continued_scan(2, span="body")])
    for pair in [("<!-- OCR s. 1–2 -->", "<!-- OCR s. 1 -->"), ("<!-- s. 2 -->", ""),
                 ("<!-- s. 2 -->", "<!-- s. 3 -->"), ("212", "219"), ('rowspan="2"', 'rowspan="1"')]:
        out, code = replaced(files, pair)
        assert code == 1 and "OCR metni" in out and "GÖRSEL KONTROL GEREKLİ" not in out, out


def test_join_scans_report(tmp):
    """Parçalar, kaynak sayfalardaki hücrelerle ve çıktıdaki tablonun boyutlarıyla uyuşmalı."""
    files = draw_pdf(tmp, "tarama-rapor", 2, lambda p, n: grey(p, p.rect))
    _, report = scanned_conversion(files, "--join-tables", scans=[continued_scan(1), continued_scan(2, span="body")])
    path = Path(files[2][:-3] + ".rapor.json")
    block, = report["ocr_blocks"]
    a, b = block["parts"]
    first, second = report["ocr_tables"]
    changes = [dict(ocr_blocks=[dict(block, **bad)]) for bad in [
        dict(parts=[a, a]), dict(parts=[a, dict(b, page=3)]), dict(parts=[a, dict(b, data_rows=1)]),
        dict(rows=6), dict(merged_cells=[dict(block["merged_cells"][0], row=3)])]]
    changes += [dict(ocr_table_pages=[1]), dict(ocr_tables=[first, dict(second, columns=4)]),
                dict(ocr_tables=[first, dict(second, merged_cells=[])]), dict(counts=dict(report["counts"], tables=2))]
    for change in changes:
        path.write_text(json.dumps(dict(report, **change)), encoding="utf-8")
        assert "rapor bozuk" in run("verify", files[2], files[0], ok=False), change
    bad = dict(block, parts=[a, dict(b, sha256="0" * 64)])
    path.write_text(json.dumps(dict(report, ocr_blocks=[bad])), encoding="utf-8")
    out = run("verify", files[2], files[0], ok=False)
    assert "GÖRSEL KONTROL GEREKLİ" not in out and "Traceback" not in out, out


def test_scanned_table_mixed(tmp):
    """Vektör tablo metin katmanıyla, tarama tablosu OCR bloğunun özetiyle denetlenir."""
    def draw(p, n):
        if n == 2:
            grey(p, p.rect)
            return
        for x in (70, 200, 330):
            p.draw_line((x, 120), (x, 200))
        for y in (120, 160, 200):
            p.draw_line((70, y), (330, y))
        put(p, 80, 145, "Ürün")
        put(p, 210, 145, "Adet")
        put(p, 80, 185, "Defter")
        put(p, 210, 185, "7856")

    files = draw_pdf(tmp, "karisik", 2, draw)
    text, report = scanned_conversion(files, "--page-markers", "--split-level", "1")
    table = "| Ad | Kod | Tutar |\n| --- | --- | --- |\n| İşlem | A\\|B | 12,00 TL |\n| Gider |  | 35,00 |"
    assert "<!-- s. 2 -->\n\n<!-- OCR s. 2 -->\nÖzet\n\n" + table + "\n\nONAY\n<!-- /OCR -->" in text, text
    assert any(table in read(f) for f in Path(files[1], "bolumler").glob("*.md"))
    assert report["counts"]["tables"] == 2 and [t["page"] for t in report["tables"]] == [1], report
    assert report["counts"]["paragraphs"] == 2
    assert report["ocr_table_pages"] == [2] and report["table_fallback_pages"] == []
    assert report["ocr_low_confidence_cells"] == [{"page": 2, "row": 2, "column": 3}]
    check = exact(files, "KABUL EDİLEBİLİR")
    assert "OCR tablosu" in check and "TAM EŞLEŞME" not in check, check
    assert "s. 2 satır 2 sütun 3" in check, check
    for pair in (("Gider |  | 35,00", "Gider | 35,00 | "), ("Özet\n\n", "Özet\n"),
                 ("<!-- /OCR -->", ""), ("<!-- s. 2 -->", "<!-- s. 1 -->")):
        message, code = replaced(files, pair)
        assert code == 1 and "OCR metni" in message, message
    message, code = replaced(files, ("7856", "7865"))
    assert code == 1 and "BAŞARISIZ" in message and "tablo içeriği" in message, message


def test_scanned_table_filters(tmp):
    """Damga bir kere yazılır. Satır silme kararı tabloya dönünce geçersiz olmaz."""
    def draw(p, n):
        grey(p, p.rect)
        put(p, 75, 700, "ONAY")
    files = draw_pdf(tmp, "damgali", 1, draw)
    text, report = scanned_conversion(files, "--drop", "Gider")
    assert "35,00" not in text and "Gider" not in text and text.count("ONAY") == 1 and "12,00" in text, text
    assert report["ocr_table_pages"] == [] and report["table_fallback_pages"] == [1]
    assert report["ocr_low_confidence_cells"] == [] and report["counts"]["tables"] == 0
    text, report = scanned_conversion(files, "--drop", "Gider", "--keep", "Gider")
    assert "| Gider |  | 35,00 |" in text and text.count("ONAY") == 1 and report["counts"]["tables"] == 1, text


def test_scanned_table_incomplete(tmp):
    """Kısmen silinmiş ayraçta tablo uyarısı verilir. Sıradan bir taramada verilmez."""
    files = draw_pdf(tmp, "eksik", 1, lambda p, n: grey(p, p.rect))
    pixels = scanned_grid()
    pixels[60 * 400 + 140:105 * 400 + 140:400] = b"\xff" * 45
    for image, expected in ((pixels, [1]), (b"\xff" * len(pixels), [])):
        text, report = scanned_conversion(files, pixels=image)
        assert report["table_fallback_pages"] == expected and report["ocr_table_pages"] == [], report
        assert report["counts"]["tables"] == 0 and "Gider 35,00" in text, text
        assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def two_scans(beside=False):
    """Sağ ve sol tablo aynı TSV satırını paylaşabilir. Alt alta olanların arasında düz yazı var."""
    pixels = scanned_grid()
    header, *rows = scanned_words().splitlines()
    lines = [header]
    for line in rows:
        lines.append(line if beside else line.replace("ONAY", "Ara not"))
        if beside and line.endswith(("Özet", "ONAY")):
            continue
        fields = line.split("\t")
        if beside:
            fields[6] = str(int(fields[6]) + 400)
        else:
            fields[2] = str(int(fields[2]) + 4)
            fields[7] = str(int(fields[7]) + 300)
        fields[11] = {"Özet": "Devam", "Ad": "Cins", "İşlem": "Bedel", "12,00": "17,00",
                      "35,00": "39,00"}.get(fields[11], fields[11])
        lines.append("\t".join(fields))
    image = b"".join(pixels[i:i + 400] * 2 for i in range(0, len(pixels), 400)) if beside else pixels * 2
    return dict(tsv="\n".join(lines), pixels=image, width=800 if beside else 400)


def test_scanned_tables_stacked(tmp):
    files = draw_pdf(tmp, "iki", 1, lambda p, n: grey(p, p.rect))
    text, report = scanned_conversion(files, "--page-markers", "--split-level", "1", **two_scans())
    assert text.count("<!-- OCR s. 1 -->") == 1 and text.count("| --- | --- | --- |") == 2
    assert "35,00 |\n\nAra not  \nDevam\n\n| Cins" in text and "39,00 |\n\nONAY" in text, text
    assert any("Ara not" in read(f) and "39,00" in read(f) for f in Path(files[1], "bolumler").glob("*.md"))
    assert report["counts"]["tables"] == 2 and report["counts"]["paragraphs"] == 3
    assert report["ocr_table_pages"] == [1] and report["table_fallback_pages"] == []
    assert report["ocr_tables"] == [{"page": 1, "table": i, "rows": 3, "columns": 3, "merged_cells": []}
                                    for i in (1, 2)]
    assert "OCR metni" in replaced(files, ("39,00", "37,00"))[0]


def test_scanned_tables_beside(tmp):
    """İki tablonun aynı konumdaki düşük güvenli hücrelerini birbirine karıştırma."""
    files = draw_pdf(tmp, "yanyana", 1, lambda p, n: grey(p, p.rect))
    text, report = scanned_conversion(files, "--ocr-check-numbers", **two_scans(True),
                                      readings=["12,00 TL", "15,00 TL", "35,00", "39,00"])
    assert "35,00 |\n\n| Cins |" in text and text.count("Özet") == text.count("ONAY") == 1, text
    assert report["counts"]["tables"] == report["counts"]["paragraphs"] == 2
    assert report["ocr_low_confidence_cells"] == [
        {"page": 1, "table": i, "row": 2, "column": 3} for i in (1, 2)]
    assert [(c["table"], c["row"], c["status"]) for c in report["ocr_number_checks"]] == [
        (1, 2, "match"), (1, 3, "match"), (2, 2, "different"), (2, 3, "match")]
    out = run("verify", files[2], files[0], ok=False)
    assert "s. 1 tablo 2 satır 2 sütun 3" in out and "GÖRSEL KONTROL GEREKLİ" in out, out


def test_scanned_tables_filters(tmp):
    """Tek tablodan bir satır atılırsa diğer tablo ve sayı kontrolleri korunur."""
    files = draw_pdf(tmp, "suz", 1, lambda p, n: grey(p, p.rect))
    text, report = scanned_conversion(files, "--ocr-check-numbers", "--drop", "İşlem", **two_scans(),
                                      readings=["17,00 TL", "39,00"])
    assert "İşlem" not in text and "12,00" not in text and "12,00" not in json.dumps(report)
    assert "Gider 35,00" in text and "| Cins |" in text and "| Bedel |" in text, text
    assert report["ocr_table_pages"] == report["table_fallback_pages"] == [1]
    assert report["counts"]["tables"] == 1 and [c["status"] for c in report["ocr_number_checks"]] == ["match"] * 2
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def test_scanned_tables_budget(tmp):
    """İkinci tablodaki düşük güvenli hücre de sayfanın ortak bütçesinde öncelikli."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import yerel_ocr
    files = draw_pdf(tmp, "butce", 1, lambda p, n: grey(p, p.rect))
    scan = two_scans()
    scan["tsv"] = scan["tsv"].replace("\t72\t", "\t95\t").replace("\t95\t17,00", "\t60\t17,00")
    with patch.object(yerel_ocr, "_MAX_CHECKS", 1):
        _, report = scanned_conversion(files, "--ocr-check-numbers", **scan, readings=["17,00 TL"])
    assert [c["status"] for c in report["ocr_number_checks"]] == ["skipped", "skipped", "match", "skipped"]


def merged_scan():
    pixels = scanned_grid()
    for x in (140, 240):
        pixels[51 * 400 + x:110 * 400 + x:400] = b"\xff" * 59
    pixels[170 * 400 + 241:170 * 400 + 340] = b"\xff" * 99
    words = "\n".join(line for line in scanned_words().splitlines() if not line.endswith("35,00"))
    words = words.replace("\t150\t65", "\t135\t65").replace("Kod", "<Kod>&")
    words = words.replace("\t250\t125", "\t250\t165").replace("\t300\t125", "\t300\t165")
    return dict(pixels=pixels, tsv=words)


def test_scanned_table_spans(tmp):
    """Sözcük sanal sınırı geçebilir. Birleşik hücre bir defa yazılır ve bütün olarak yeniden okunur."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import yerel_ocr
    files = draw_pdf(tmp, "birlesim", 1, lambda p, n: grey(p, p.rect))
    with patch.object(yerel_ocr, "_cell_image", wraps=yerel_ocr._cell_image) as crop:
        text, report = scanned_conversion(files, "--ocr-check-numbers", **merged_scan(), readings=["12,00 TL"])
    assert crop.call_count == 1 and crop.call_args.args[3] == (240, 110, 340, 230)
    assert '<th colspan="3">Ad &lt;Kod&gt;&amp; Tutar</th>' in text, text
    assert '<td>A|B</td><td rowspan="2">12,00 TL</td></tr>\n<tr><td>Gider</td><td></td></tr>' in text
    assert text.count("12,00") == 1 and "<Kod>" not in text
    assert report["ocr_tables"][0]["merged_cells"] == [
        {"row": 1, "column": 1, "rowspan": 1, "colspan": 3},
        {"row": 2, "column": 3, "rowspan": 2, "colspan": 1}]
    assert report["ocr_number_checks"] == [{"page": 1, "row": 2, "column": 3, "status": "match"}]
    assert report["ocr_low_confidence_cells"] == [{"page": 1, "row": 2, "column": 3}]
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)
    assert "OCR metni" in replaced(files, ('rowspan="2"', 'rowspan="1"'))[0]


def test_scanned_table_merged_blank(tmp):
    """Birleşik bir hücrenin uzak ucundaki okunmamış yazının üstünü örtme."""
    files = draw_pdf(tmp, "bos", 1, lambda p, n: grey(p, p.rect))
    scan = merged_scan()
    scan["tsv"] = "\n".join(line for line in scan["tsv"].splitlines() if "\t165\t" not in line)
    text, report = scanned_conversion(files, **scan)
    assert '<td rowspan="2"></td>' in text and report["counts"]["tables"] == 1, text
    scan["pixels"][195 * 400 + 290:195 * 400 + 310] = bytes(20)
    text, report = scanned_conversion(files, "--ocr-check-numbers", **scan)
    assert report["table_fallback_pages"] == [1] and report["ocr_number_checks"] == []
    assert "Gider 35,00" in text and "<table>" not in text


def test_scanned_tables_report_validation(tmp):
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    files = draw_pdf(tmp, "raporlar", 1, lambda p, n: grey(p, p.rect))
    _, old = scanned_conversion(files)
    del old["ocr_tables"]
    assert pdf2md.valid_report(old)
    _, report = scanned_conversion(files, **two_scans())
    assert pdf2md.valid_report(report)
    incomplete = dict(report, ocr_low_confidence_cells=[])
    del incomplete["ocr_tables"]
    assert not pdf2md.valid_report(incomplete)
    first, second = report["ocr_tables"]
    for bad in (None, [first], [second, first], [first, first], [first, dict(second, table=True)],
                [first, dict(second, columns=10001)], [first, dict(second, rows=1)]):
        assert not pdf2md.valid_report(dict(report, ocr_tables=bad))
    cell = report["ocr_low_confidence_cells"][0]
    for bad in (None, True, 0, 3):
        assert not pdf2md.valid_report(dict(report, ocr_low_confidence_cells=[dict(cell, table=bad)]))
    del cell["table"]
    assert not pdf2md.valid_report(report)
    _, report = scanned_conversion(files, **merged_scan())
    table, = report["ocr_tables"]
    a, b = table["merged_cells"]
    for bad in (None, [a, a], [a, dict(b, row=1)], [dict(a, colspan=4)], [dict(a, rowspan=True)],
                [dict(b, rowspan=1)], [dict(b, column=0)]):
        assert not pdf2md.valid_report(dict(report, ocr_tables=[dict(table, merged_cells=bad)]))
    report["ocr_low_confidence_cells"][0]["row"] = 3
    assert not pdf2md.valid_report(report)


def test_scanned_table_report(tmp):
    """Sadece tablodan oluşan OCR bloklarında da sayfa ve içerik korunur."""
    files = draw_pdf(tmp, "tek", 1, lambda p, n: grey(p, p.rect))
    tsv = "\n".join(line for line in scanned_words().splitlines() if not line.endswith(("Özet", "ONAY")))
    text, report = scanned_conversion(files, tsv=tsv)
    assert "<!-- OCR s. 1 -->\n| Ad" in text and "35,00 |\n<!-- /OCR -->" in text
    assert report["counts"]["paragraphs"] == 0
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)
    message, code = replaced(files, ("35,00", "36,00"))
    assert code == 1 and "OCR metni" in message, message
    corrupt = [{"ocr_table_pages": pages} for pages in ([1, 1], [2], [True], None)]
    corrupt += [{"ocr_low_confidence_cells": cells} for cells in (None, [None], [{"page": 1, "row": 0, "column": 1}])]
    for change in corrupt:
        Path(files[2][:-3] + ".rapor.json").write_text(json.dumps({**report, **change}), encoding="utf-8")
        assert "rapor bozuk" in run("verify", files[2], files[0], ok=False)


def test_ocr_numbers_opt_in(tmp):
    """Ek okuma yalnız istenen taranmış tablolarda yapılır. Eski rapor geçerli kalır."""
    files = draw_pdf(tmp, "secim", 1, lambda p, n: grey(p, p.rect))
    for opts in [[], ["--ocr"], ["--tables"], ["--join-tables"]]:
        out = run("convert", *files[:2], "--ocr-check-numbers", *opts, ok=False)
        assert all(flag in out for flag in ("--ocr-check-numbers", "--tables", "--join-tables")) and "Traceback" not in out, out
        assert not Path(files[2]).exists()
    text, report = scanned_conversion(files)
    assert "ocr_number_checks" not in report
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)
    checked, newer = scanned_conversion(files, "--ocr-check-numbers", readings=["12,00  TL\n", "35,00"])
    assert checked == text and report["ocr_blocks"] == newer["ocr_blocks"]
    assert newer["ocr_number_checks"] == [
        {"page": 1, "row": r, "column": 3, "status": "match"} for r in (2, 3)]
    assert report["ocr_low_confidence_cells"] == newer["ocr_low_confidence_cells"]


def test_ocr_numbers_disagreement(tmp):
    """İlk okuma güvenli görünse bile farkı bildir. İki okuma da hatalı olabilir."""
    files = draw_pdf(tmp, "fark", 1, lambda p, n: grey(p, p.rect))
    words = scanned_words().replace("12,00", "3900").replace("35,00", "-1.200,50")
    text, report = scanned_conversion(files, "--ocr-check-numbers", tsv=words, readings=["3500 TL", "1200,50"])
    assert "| 3900 TL |" in text and "| -1.200,50 |" in text and "3500" not in text
    assert report["ocr_low_confidence_cells"] == [{"page": 1, "row": 2, "column": 3}]
    assert report["ocr_number_checks"] == [
        {"page": 1, "row": 2, "column": 3, "status": "different", "first": "3900 TL", "second": "3500 TL"},
        {"page": 1, "row": 3, "column": 3, "status": "different", "first": "-1.200,50", "second": "1200,50"}]
    check = run("verify", files[2], files[0], ok=False)
    assert "iki OCR okuması farklı" in check and "s. 1 satır 3 sütun 3" in check, check
    assert "GÖRSEL KONTROL GEREKLİ" in check and "TAM EŞLEŞME" not in check and "3500" not in check
    message, code = replaced(files, ("3900 TL", "3500 TL"))
    assert code == 1 and "OCR metni" in message, message


def test_ocr_numbers_crop(tmp):
    """İlk okumanın dışarıda bıraktığı eksi de kırpılır, yan hücre ve çizgiler alınmaz."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import yerel_ocr
    pixels = scanned_grid()
    for y in range(190, 193):
        pixels[y * 400 + 252:y * 400 + 262] = bytes(10)
        pixels[y * 400 + 222:y * 400 + 232] = bytes(10)
    pgm = yerel_ocr._cell_image(bytes(pixels), 400, 150, (240, 170, 340, 230), (280, 185, 315, 195))
    header, size, scale, crop = pgm.split(b"\n", 3)
    w, h = map(int, size.split())
    assert header == b"P5" and scale == b"255" and len(crop) == w * h
    assert w >= 315 - 252 and h >= 10 and crop.count(0) == 30


def test_ocr_numbers_unreadable(tmp):
    """Ek okuma zaman aşımında ya da boşsa ilk metin ve inceleme gereği korunur."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md, yerel_ocr
    files = draw_pdf(tmp, "okunamadi", 1, lambda p, n: grey(p, p.rect))
    doc = pdf2md.open_pdf(files[0])
    with patch.object(pdf2md, "open_pdf", return_value=doc), patch.object(doc, "close", wraps=doc.close) as close:
        text, report = scanned_conversion(files, "--ocr-check-numbers", readings=[yerel_ocr.OcrError("süre"), "\n"])
        close.assert_called_once()
    assert "12,00 TL" in text and "35,00" in text
    assert [c["status"] for c in report["ocr_number_checks"]] == ["unreadable", "unreadable"]
    assert "ikinci okuma yapılamadı" in run("verify", files[2], files[0], ok=False)


def test_prepare_closes_failed_input(tmp):
    """Hazırlık yarıda kalsa bile kaynak dosyayı serbest bırak."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    pdf, out, md = draw_pdf(tmp, "kapat", 1, lambda p, n: grey(p, p.rect))
    for command in (["probe", pdf], ["convert", pdf, out, "--ocr"]):
        doc = pdf2md.open_pdf(pdf)
        with patch.object(sys, "argv", [SCRIPT, *command, "--start-page", "2"]), \
                patch.object(pdf2md, "open_pdf", return_value=doc), patch.object(doc, "close", wraps=doc.close) as close:
            try:
                pdf2md.main()
                raise AssertionError("geçersiz sayfa aralığı kabul edildi")
            except SystemExit as exc:
                assert "sayfa aralığı geçersiz" in str(exc), exc
            close.assert_called_once()
    assert not os.path.exists(md)


def test_ocr_numbers_limits(tmp):
    """Önce düşük güvenli hücreye bak. İki sınıra da uy, atlananları açıkça bildir."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import yerel_ocr
    files = draw_pdf(tmp, "sinir", 1, lambda p, n: grey(p, p.rect))
    words = scanned_words().replace("\t72\t", "\t95\t").replace("\t96\t35,00", "\t60\t10²")
    with patch.object(yerel_ocr, "_MAX_CHECKS", 1):
        text, report = scanned_conversion(files, "--ocr-check-numbers", tsv=words, readings=["102"])
    assert "10²" in text and [c["status"] for c in report["ocr_number_checks"]] == ["skipped", "different"]
    assert "ikinci okuma atlandı" in run("verify", files[2], files[0], ok=False)
    with patch.object(yerel_ocr, "_CHECK_SECONDS", 0):
        _, report = scanned_conversion(files, "--ocr-check-numbers")
    assert [c["status"] for c in report["ocr_number_checks"]] == ["skipped", "skipped"]


def test_ocr_numbers_fallback(tmp):
    """Düz metne dönülürse hücreleri yeniden okuma, çıkarılmış satırları rapora ekleme."""
    files = draw_pdf(tmp, "duz", 1, lambda p, n: grey(p, p.rect))
    text, report = scanned_conversion(files, "--ocr-check-numbers", "--drop", "Gider")
    assert "Gider" not in text and "35,00" not in json.dumps(report)
    assert report["ocr_number_checks"] == [] and report["table_fallback_pages"] == [1]
    _, report = scanned_conversion(files, "--ocr-check-numbers", tsv="eksik")
    assert report["ocr_number_checks"] == [] and report["table_fallback_pages"] == [1]


def test_ocr_numbers_selected_pages(tmp):
    """Satır --keep ile korununca yalnız seçili sayfaların hücrelerini kendi konumlarıyla denetle."""
    files = draw_pdf(tmp, "secili", 3, lambda p, n: grey(p, p.rect))
    text, report = scanned_conversion(files, "--ocr-check-numbers", "--start-page", "2", "--page-markers",
                                      "--drop", "Gider", "--keep", "Gider",
                                      readings=["12,00 TL", "35,00", "12,00 TL", "39,00"])
    assert text.count("| Gider |  | 35,00 |") == 2 and "39,00" not in text
    assert [(c["page"], c["row"], c["column"], c["status"]) for c in report["ocr_number_checks"]] == [
        (2, 2, 3, "match"), (2, 3, 3, "match"), (3, 2, 3, "match"), (3, 3, 3, "different")]
    message = run("verify", files[2], files[0], ok=False)
    assert "s. 3 satır 3 sütun 3" in message and "GÖRSEL KONTROL GEREKLİ" in message, message


def test_ocr_numbers_invalid_report(tmp):
    files = draw_pdf(tmp, "bozuk", 1, lambda p, n: grey(p, p.rect))
    _, report = scanned_conversion(files, "--ocr-check-numbers", readings=["12,00 TL", "39,00"])
    diff = report["ocr_number_checks"][1]
    for bad in (None, [diff, diff], [{}], [None], [dict(diff, row=True)], [dict(diff, page=2)],
                [dict(diff, column=0)], [dict(diff, status="unknown")], [dict(diff, status="match")],
                [dict(diff, first="")], [dict(diff, second=39)], [dict(diff, second=diff["first"])]):
        report["ocr_number_checks"] = bad
        Path(files[2][:-3] + ".rapor.json").write_text(json.dumps(report), encoding="utf-8")
        message = run("verify", files[2], files[0], ok=False)
        assert "rapor bozuk" in message and "Traceback" not in message, message


def test_local_ocr_real_multiple_tables(tmp):
    """Gerçek Tesseract, birleştirilmiş başlık ile alttaki normal tabloyu aynı sayfada ayırır."""
    with pymupdf.open() as src:
        p = src.new_page(width=595, height=842)
        for top in (120, 380):
            for x in (72, 222, 372, 522):
                merged = top == 120 and x in (222, 372)
                p.draw_line((x, top + (48 if merged else 0)), (x, top + 144))
            for y in range(top, top + 145, 48):
                p.draw_line((72, y), (522, y))
        put(p, 235, 150, "Hesap bilgileri", 16)
        put(p, 72, 325, "Belge bilgileri", 16)
        for y, row in [(198, ("Kalem", "Kod", "Tutar")), (246, ("Dosya", "123", "450")),
                       (410, ("Kalem", "Kod", "Adet")), (458, ("Defter", "345", "120")),
                       (506, ("Silgi", "", "240"))]:
            for j, cell in enumerate(row):
                if cell:
                    put(p, 82 + 150 * j, y, cell, 16)
        scan = p.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    files = draw_pdf(tmp, "coklu", 1, lambda p, n: p.insert_image(p.rect, pixmap=scan))
    result, text = converted(files, "--ocr", "--tables")
    assert "2 Markdown tablosu" in result and '<th colspan="3">' in text, (result, text)
    assert text.index("450") < text.index("</table>") < text.index("Belge") < text.index("| --- |") < text.index("240")
    report = json.loads(read(files[2][:-3] + ".rapor.json"))
    assert report["counts"]["paragraphs"] == 1 and report["ocr_table_pages"] == [1]
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


def test_local_ocr_real_table(tmp):
    """Gerçek Tesseract, çizgileri de yazıları da yalnız resimde olan bir tabloyu okur."""
    with pymupdf.open() as src:
        p = src.new_page(width=595, height=842)
        put(p, 72, 105, "Hesap bilgileri", 16)
        for x in (72, 222, 372, 522):
            p.draw_line((x, 160), (x, 280))
        for y in (160, 200, 240, 280):
            p.draw_line((72, y), (522, y))
        for i, row in enumerate([("Kalem", "Kod", "Tutar"), ("Dosya", "123", "125,40"), ("Gider", "", "38,60")]):
            for j, cell in enumerate(row):
                if cell:
                    put(p, 82 + 150 * j, 186 + 40 * i, cell, 16)
        put(p, 72, 320, "Belge sonu", 16)
        scan = p.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    files = draw_pdf(tmp, "goruntu", 1, lambda p, n: p.insert_image(p.rect, pixmap=scan))
    result, md = converted(files, "--ocr", "--tables")
    assert "1 Markdown tablosu" in result and "| Gider |  | 38,60 |" in md, (result, md)
    assert md.index("Hesap") < md.index("| --- |") < md.index("123") < md.index("Belge"), md
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)
    result, checked = converted(files, "--ocr", "--tables", "--ocr-check-numbers")
    assert md == checked and "Sayı kontrolü" in result, result
    checks = json.loads(read(files[2][:-3] + ".rapor.json"))["ocr_number_checks"]
    assert {(c["row"], c["column"]) for c in checks} == {(2, 2), (2, 3), (3, 3)}, checks
    assert all(c["status"] in ("match", "different") for c in checks), checks


def test_local_ocr_mixed(tmp):
    """Görüntü ek metindir. Sayfa sırası, metinli sayfalar ve damga korunur, görünmez katman yeniden okunmaz."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md, yerel_ocr

    def page(p, n):
        if n in (1, 5):
            put(p, 72, 160, f"Metin {n} tutar 3500")
        else:
            grey(p, p.rect)
            if n == 2:
                put(p, 72, 600, "ONAY")
            if n == 3:
                put(p, 72, 160, "Mevcut OCR katmanı " * 3, hidden=True)

    files = draw_pdf(tmp, "karma", 5, page)
    pdf, out, md = files
    outputs = ["Diller\ntur\neng\n", "# Karar 20\n35 * 7\n<etiket>\nONAY\n", "\n"]

    def tesseract(command, label, image=None):
        if image is not None:
            assert image.startswith(b"P5\n") and "tur+eng" in command, command
        return outputs.pop(0)

    argv = [SCRIPT, "convert", pdf, out, "--ocr", "--ocr-lang", "tur+eng", "--page-markers", "--split-level", "1"]
    with patch.object(sys, "argv", argv), patch.object(yerel_ocr, "_run", tesseract), \
            patch.object(yerel_ocr.shutil, "which", return_value="tesseract"):
        pdf2md.main()
    text = read(md)
    assert not outputs and text.count("ONAY") == 1 and text.count("Mevcut OCR katmanı") == 3, text
    assert text.index("Metin 1") < text.index("<!-- s. 2 -->") < text.index(r"\# Karar 20") \
        < text.index("ONAY") < text.index("Mevcut") < text.index("Metin 5"), text
    assert r"35 \* 7" in text and r"\<etiket>" in text, text
    assert any(r"\# Karar 20" in read(f) for f in Path(out, "bolumler").glob("*.md"))
    report = json.loads(read(md[:-3] + ".rapor.json"))
    assert [b["page"] for b in report["ocr_blocks"]] == [2] and report["ocr_pages"] == [3], report
    assert report["image_only_pages"] == [4], report
    result = exact(files, "KABUL EDİLEBİLİR")
    assert "s. 2 yerel OCR" in result and "TAM EŞLEŞME" not in result, result
    changed, code = replaced(files, ("Karar 20", "Karar 21"))
    assert code == 1 and "OCR metni" in changed, changed
    changed, code = replaced(files, ("<!-- s. 2 -->", "<!-- s. 3 -->"))
    assert code == 1 and "sayfa işareti" in changed, changed
    changed, _ = replaced(files, ("Metin 5 tutar 3500", "Metin 5 tutar 8500"))
    assert "EKSİK" in changed and "FAZLA" in changed, changed


def test_local_ocr_optional(tmp):
    """Tesseract metinli PDF'ler için gerekmez. Eksik program veya hatalı dil ile çıktı ezilmez."""
    env = dict(os.environ, PATH="")
    pdf, out, md = draw_pdf(tmp, "secmeli", 2, lambda p, n: body(p, rows=5) if n == 1 else grey(p, p.rect))
    run("convert", pdf, out, "--ocr", "--end-page", "1", env=env)
    original = read(md)
    for args, expected in ((["--ocr"], "Tesseract bulunamadı"), (["--ocr-lang", "tur"], "--ocr"),
                           (["--ocr", "--ocr-lang", "../../x"], "geçersiz"), (["--ocr", "--raw-text"], "--raw-text")):
        message = run("convert", pdf, out, *args, env=env, ok=False)
        assert expected in message and "Traceback" not in message and read(md) == original, message


def test_local_ocr_failures(tmp):
    """Eksik dil, süre aşımı ve okuma hatası anlaşılır biçimde bildirilir."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import yerel_ocr
    pdf, _, _ = draw_pdf(tmp, "tanima", 1, lambda p, n: grey(p, p.rect))
    languages = subprocess.CompletedProcess([], 0, b"eng\ntur\n", b"")
    for lang, result, expected in (("tur+deu", None, "deu"),
                                   ("tur", subprocess.TimeoutExpired([], 90), "90 saniye"),
                                   ("tur", subprocess.CompletedProcess([], 1, b"", b"error"), "Tesseract hatası"),
                                   ("tur+eng", subprocess.CompletedProcess([], 0, b"ABC", b"Failed loading language"), "dil paketi")):
        with patch.object(yerel_ocr.shutil, "which", return_value="tesseract"), \
                patch.object(yerel_ocr.subprocess, "run", side_effect=[languages, result]):
            try:
                list(yerel_ocr.recognize(pdf, [1], lang))
                raise AssertionError("OCR hatası bekleniyordu")
            except yerel_ocr.OcrError as exc:
                assert expected in str(exc), exc


def test_local_ocr_pure(tmp):
    """Yalnız görüntüde bağımsız eşleşme iddia edilmez. Eksik blok, bozuk rapor ve boş okuma da başarı sayılmaz."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md, yerel_ocr
    files = draw_pdf(tmp, "tarama", 3, lambda p, n: grey(p, p.rect))
    pdf, out, md = files
    argv = [SCRIPT, "convert", pdf, out, "--ocr", "--start-page", "2", "--end-page", "2"]
    with patch.object(sys, "argv", argv), patch.object(yerel_ocr, "recognize", return_value=[(2, yerel_ocr.PageText([]))]):
        try:
            pdf2md.main()
            raise AssertionError("boş sayfa metin üretmemeli")
        except SystemExit as exc:
            assert "OCR ile okunamadı" in str(exc) and not os.path.exists(md), exc
    sample = yerel_ocr.PageText(["Tutar 1250 TL"])
    with patch.object(sys, "argv", argv), patch.object(yerel_ocr, "recognize", return_value=[(2, sample)]) as mock:
        pdf2md.main()
        mock.assert_called_once_with(pdf, [2], "tur", tables=False, check_numbers=False,
                                     fix=False, enhance=False, borderless=False)
    check = run("verify", md, pdf, ok=False)
    assert "GÖRSEL KONTROL GEREKLİ" in check and "TAM EŞLEŞME" not in check, check
    check, code = replaced(files, (read(md).split("\n\n")[-1], ""))
    assert code and "OCR metni" in check, check
    path = md[:-3] + ".rapor.json"
    data = json.loads(read(path))
    data["ocr_blocks"][0]["page"] = 1
    Path(path).write_text(json.dumps(data), encoding="utf-8")
    assert "rapor bozuk" in run("verify", md, pdf, ok=False)


def test_numbered_body_is_not_a_scan(tmp):
    """Her sayfanın ortasındaki tek numaralı satır silinip sayfa tarama diye OCR'a gönderilmez."""
    for y in (300, 600):
        files = draw_pdf(tmp, f"ortada{y}", 6, lambda p, n: put(p, 72, y, f"Normal yazılı sayfa {n}. Son."))
        result = run("convert", files[0], files[1], "--ocr", env=dict(os.environ, PATH=""))
        md = read(files[2])
        assert "yalnız görsel" not in result and all(f"sayfa {n}. Son." in md for n in range(1, 7)), (result, md)
        exact(files)


def test_local_ocr_short_text(tmp):
    """Kısa metin tek başına tarama değildir. Görseldeki tek gizli harf de OCR'ı engellemez."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md, yerel_ocr
    def page(p, n):
        if n == 1:
            put(p, 72, 160, "EVET")
        else:
            grey(p, p.rect)
            put(p, 72, 160, "X", hidden=True)
    pdf, out, md = draw_pdf(tmp, "kisa", 2, page)
    sample = yerel_ocr.PageText(["Tutar 1250 TL"])
    with patch.object(sys, "argv", [SCRIPT, "convert", pdf, out, "--ocr"]), \
            patch.object(yerel_ocr, "recognize", return_value=[(2, sample)]) as mock:
        pdf2md.main()
        mock.assert_called_once_with(pdf, [2], "tur", tables=False, check_numbers=False,
                                     fix=False, enhance=False, borderless=False)
    assert "EVET" in read(md) and "Tutar 1250 TL" in read(md)


def test_local_ocr_real(tmp):
    """Kuruluysa gerçek Tesseract ile yalnız görüntü olan sayfadaki rakamlar okunur."""
    with pymupdf.open() as src:
        page = src.new_page()
        put(page, 72, 200, "BELGE 12345", 30)
        scan = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), colorspace=pymupdf.csGRAY)
    files = draw_pdf(tmp, "belge", 1, lambda p, n: p.insert_image(p.rect, pixmap=scan))
    result, md = converted(files, "--ocr")
    assert "12345" in md and "yerel OCR (tur)" in result, (result, md)
    assert "GÖRSEL KONTROL GEREKLİ" in run("verify", files[2], files[0], ok=False)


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


def test_scan_same_size_as_letterhead(tmp):
    """Boyutu ve bayt sayısı antetle aynı olan farklı bir tarama, damgası olsa da bildirilir."""
    def page(p, pno):
        with pymupdf.open() as src:
            sheet = src.new_page(width=595, height=842)
            put(sheet, 72, 250, "ANTET" if pno == 1 else "375.000 TL", 24)
            pix = sheet.get_pixmap(colorspace=pymupdf.csGRAY)
        ref = p.insert_image(p.rect, pixmap=pix)
        p.parent.update_stream(ref, pix.samples, compress=False)      # ikisi de 595 × 842 bayt
        if pno == 1:
            body(p)
        else:
            put(p, 400, 780, "ASLI GİBİDİR", 9)
    files = draw_pdf(tmp, "farkli-gorsel", 2, page)
    out = run("probe", files[0])
    assert "KISMEN TARANMIŞ: s. 2 " in out and "UYGUN DEĞİL" in out, out
    out, md = converted(files)
    assert "s. 2 yalnız görsel" in out and "375.000 TL" not in md, out
    assert "s. 2 yalnız görsel" in exact(files, "KABUL EDİLEBİLİR")


def test_unknown_image_is_not_letterhead(tmp):
    """Görsel verisi yoksa, yarım okunuyorsa ya da çok büyükse tarama uyarısı korunur."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md, pdfmotor
    pdf, _, _ = draw_pdf(tmp, "belirsiz", 2, lambda p, n: grey(p, p.rect))
    for reads in ([0], [16, 8], [33 * 1024 * 1024]):
        with patch.object(pdfmotor.c, "FPDFImageObj_GetImageDataRaw", side_effect=reads * 2):
            info = [page for _, page in pdf2md.read_pages(pdf, 1, 2)]
        assert pdf2md.image_only(None, info, {1: 200, 2: 10}) == ([2], []), info


def test_few_scanned_pages(tmp):
    """Onda birden az sayfa yalnız görselse uyarı engelleyici (büyük harfli) değildir ama sayfalar sayılır."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80))
    pix.set_rect(pymupdf.IRect(10, 10, 40, 40), (0, 0, 0))
    png = pix.tobytes("png")

    def scans(doc):
        doc[4].insert_image(doc[4].rect, stream=png)
    files = draw_pdf(tmp, "ekli", 20, lambda p, pno: pno == 5 or body(p), finish=scans)
    out = run("probe", files[0])
    assert "kısmen taranmış: s. 5 " in out and "KISMEN TARANMIŞ" not in out and "UYGUN DEĞİL" not in out, out
    converted(files)
    assert "s. 5 yalnız görsel" in exact(files, "KABUL EDİLEBİLİR")
    os.remove(files[2][:-3] + ".rapor.json")            # başka araçla üretilmiş Markdown'da da sayılır
    assert "s. 5 yalnız görsel" in exact(files, "KABUL EDİLEBİLİR")


def test_incremental_update_missing_eof(tmp):
    """Eski kaydın son işareti, yeni kayıttan eksilen işaretin yerini tutmaz."""
    pdf, out, md = draw_pdf(tmp, "ek-kayit", 1, lambda p, n: body(p, rows=10))
    with pymupdf.open(pdf) as doc:
        doc.set_metadata({"title": "Ek kayıt"})
        doc.saveIncr()
    with open(pdf, "rb") as f:
        data = f.read().rstrip()
    assert data[-2048:].count(b"%%EOF") == 2 and data.endswith(b"%%EOF")
    assert "HASARLI" not in run("probe", pdf)
    with open(pdf, "wb") as f:
        f.write(data[:-5])
    probe = run("probe", pdf)
    assert "HASARLI" in probe and "UYGUN DEĞİL" in probe, probe
    assert "sonu eksik" in run("convert", pdf, out)
    result = run("verify", md, pdf)
    assert "sonu eksik" in result and "TAM EŞLEŞME" not in result, result
    os.remove(md[:-3] + ".rapor.json")
    assert "sonu eksik" in run("verify", md, pdf)


def test_damaged_and_miscoded(tmp):
    """Yarım inmiş dosya ve Türkçe harfleri yanlış kodlanmış metin probe'da engellenir."""
    pdf, _, _ = draw_pdf(tmp, "tam", 3, lambda p, pno: body(p))
    half = os.path.join(tmp, "yarim.pdf")
    with open(pdf, "rb") as f, open(half, "wb") as g:
        data = f.read().rstrip()
        g.write(data.removesuffix(b"%%EOF"))            # açılıyor ama sonu eksik
    out = run("probe", half)
    assert "HASARLI" in out and "UYGUN DEĞİL" in out, out
    with open(half, "wb") as g:
        g.write(data[:300])                             # açılmıyor
    assert "HASARLI" in run("probe", half, ok=False)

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
    assert "aktarılmadı, s. 3" in exact(files, "KABUL EDİLEBİLİR")      # yan duran 3. sayfanın metni alınmaz, söylenir
    assert "EKSİK" not in run("verify", files[2], files[0])


# ---- başlık mı üstbilgi mi ----------------------------------------------------------------------------------

def test_numbered_headings_at_page_top_are_not_a_header(tmp):
    """Her sayfanın başındaki "MADDE n" gövde puntosunda da olsa içeriktir; bölüm boyunca yinelenen "BÖLÜM n" üstbilgidir."""
    def article(p, pno):
        put(p, 72, 60, f"MADDE {pno}")
        body(p, rows=30)
        put(p, 290, 800, str(pno), 9)
    toc = [[1, f"MADDE {i}", i] for i in range(1, 5)]
    files = draw_pdf(tmp, "madde", 4, article, toc=toc)
    _, md = converted(files)
    assert [f"# MADDE {i}" in md for i in range(1, 5)] == [True] * 4, md[:300]
    exact(files)
    _, md = converted(draw_pdf(tmp, "yerimsiz", 4, article))
    assert all(f"MADDE {i}" in md for i in range(1, 5)), md[:300]

    def running(p, pno):
        put(p, 72, 45, f"BÖLÜM {(pno - 1) // 4 + 1}", 9)
        if pno % 4 == 1:
            put(p, 72, 90, f"BÖLÜM {(pno - 1) // 4 + 1}", 15, "hebo")
        body(p, top=120, rows=30)
        put(p, 290, 800, str(pno), 9)
    files = draw_pdf(tmp, "bolum", 12, running, toc=[[1, f"BÖLÜM {i + 1}", 4 * i + 1] for i in range(3)])
    _, md = converted(files)
    assert [ln for ln in md.split("\n") if "BÖLÜM" in ln] == ["# BÖLÜM 1", "# BÖLÜM 2", "# BÖLÜM 3"], md[:300]
    exact(files)


def test_bookmarked_plain_headings_are_kept(tmp):
    """Sayfa başındaki, sayfayla birlikte artan numaralı satır üstbilgiye benzese de yer imi onu gösteriyorsa başlıktır."""
    def page(p, pno):
        put(p, 72, 60, f"Bölge {pno} Raporu")
        body(p, rows=30)
        put(p, 290, 800, str(pno), 9)
    files = draw_pdf(tmp, "bolge", 4, page, toc=[[1, f"Bölge {i} Raporu", i] for i in range(1, 5)])
    _, md = converted(files)
    assert re.findall(r"(?m)^# Bölge (\d) Raporu$", md) == ["1", "2", "3", "4"], md[:300]
    exact(files)


def test_bookmarked_name_in_the_header_stays_a_header(tmp):
    """Bölüm adı hem üstbilgide hem başlıkta geçiyorsa yer imi başlığa bağlanır; üstbilgi yine atılır."""
    names = ["Giriş", "Yöntem", "Bulgular"]

    def page(p, pno):
        put(p, 72, 45, names[(pno - 1) // 3], 9)
        if pno % 3 == 1:
            put(p, 72, 90, names[(pno - 1) // 3], 15, "hebo")
        body(p, top=120, rows=30)
    files = draw_pdf(tmp, "adli", 9, page, toc=[[1, name, 3 * i + 1] for i, name in enumerate(names)])
    _, md = converted(files)
    assert [ln for ln in md.split("\n") if ln.strip("# ") in names] == ["# " + n for n in names], md[:300]
    exact(files)


def test_page_numbers_named_in_the_bookmarks_are_not_headings(tmp):
    """Yer imleri "1", "Sayfa 2", "iii" diye adlandırılmışsa sayfa numaraları başlığa dönüşüp paragrafı bölmez."""
    roman = ["i", "ii", "iii", "iv", "v", "vi", "vii"]
    for name in (str, "Sayfa {}".format, lambda n: roman[n - 1], lambda n: f"- {n} -"):
        def page(p, pno):
            for row in range(48):
                put(p, 72, 80 + 14 * row, "uygun bulunmuştur." if pno == 7 and row == 47 else DOLU)
            put(p, 285, 805, name(pno), 9)
        files = draw_pdf(tmp, "numarali", 7, page, toc=[[1, name(n), n] for n in range(1, 8)])
        _, md = converted(files)
        assert len(md.split("---\n", 2)[-1].split("\n\n")) == 1 and "#" not in md, (name(1), md[-600:])
        exact(files)

    def section(p, pno):                # her beş sayfada baştan başlayan numara, uzun belgede seyrek kalır
        body(p, rows=6)
        put(p, 285, 805, f"- {(pno - 1) % 5 + 1} -", 9)
    files = draw_pdf(tmp, "bastan", 60, section, toc=[[1, f"- {(n - 1) % 5 + 1} -", n] for n in range(1, 61)])
    assert not re.search(r"(?m)^#", converted(files)[1])

    def header(p, pno):                 # numaralı üstbilginin adı yalnız bir sayfada yer imidir
        put(p, 72, 45, f"{pno} YARGITAY KARARLARI", 9)
        body(p, top=100, rows=40)
    files = draw_pdf(tmp, "adlari", 6, header, toc=[[1, "YARGITAY KARARLARI", 3]])
    assert "KARARLARI" not in converted(files)[1].split("---\n", 2)[-1]

    def chapter(p, pno):                # yer imi "1", "2" olan bölüm numarası, altta aynı sayıyı taşıyan sayfa numarası
        if pno % 2 == 0:
            put(p, 290, 50, str(pno // 2))
        body(p, top=100, rows=40)
        put(p, 290, 805, str(pno), 9)
    files = draw_pdf(tmp, "bolumno", 8, chapter, toc=[[1, str(n), 2 * n] for n in range(1, 5)])
    md = converted(files)[1]
    got = re.findall(r"(?m)^# (\d+)$", md)
    assert got == ["1", "2", "3", "4"], got


def test_other_numbered_headings_at_page_top_are_kept(tmp):
    """Geçici ve ek maddeler, "MADDE 12/3", "Karar No: 4" ve numarası baştan başlayan ikinci kanunun maddeleri üstbilgi değildir."""
    kinds = ["GEÇİCİ MADDE {}", "Geçici Madde {} –", "EK MADDE {}", "MADDE 12/{}", "Karar No: {}"]
    for names in [[kind.format(n) for n in range(1, 7)] for kind in kinds] + [[f"MADDE {n}" for n in (1, 2, 3, 4, 1, 2, 3, 4)]]:
        def page(p, pno):
            put(p, 72, 60, names[pno - 1])
            body(p, rows=30)
            put(p, 290, 800, str(pno), 9)
        files = draw_pdf(tmp, "ustte", len(names), page)
        _, md = converted(files)
        assert [ln for ln in re.sub(r"[#*\\]", "", md).split("\n") if ln.strip() in names] == names, (names[0], md[:300])
        exact(files)


def test_year_and_file_number_are_not_page_numbers(tmp):
    """Tek başına duran yıl ya da dosya numarası, sayfa numaralarına uymuyorsa atılmaz."""
    def single(p, pno):
        put(p, 72, 60, "2021/1457")
        body(p, rows=20)
    files = draw_pdf(tmp, "dosya", 1, single)
    assert "\n2021/1457\n" in converted(files)[1]
    exact(files)

    def cover(p, pno):
        if pno == 1:
            put(p, 270, 740, "ANKARA", 12, "hebo")
            put(p, 282, 790, "2021", 12, "hebo")
        else:
            body(p)
            put(p, 290, 805, str(pno - 1), 10)
    files = draw_pdf(tmp, "kapak", 8, cover)
    assert blocks(converted(files)[1])[:2] == ["# ANKARA", "# 2021"], converted(files)[1][:300]
    exact(files)

    def journal(p, pno):                # dergiden alınmış iki sayfa
        put(p, 290, 50, str(1523 + pno), 10)
        body(p)
    assert "152" not in converted(draw_pdf(tmp, "dergi", 2, journal))[1]


def test_content_repeated_at_page_tops(tmp):
    """Sayfa başına denk gelen mahkeme adı, karar tarihi, "Vaka n" ve "Tablo n" üstbilgi sayılıp atılmaz."""
    court = ["T.C.", "YARGITAY", "3. HUKUK DAİRESİ"]

    def decision(p, pno):               # karar yeni sayfadan başlar, kimi iki sayfa sürer
        if pno % 3:
            for row, text in enumerate(court):
                put(p, 72, 64 + 14 * row, text, 11, "hebo")
        body(p, top=120 if pno % 3 else 64, rows=40, last="uygun bulunmuştur." if pno % 3 != 2 else DOLU)
        put(p, 290, 805, str(pno), 9)
    files = draw_pdf(tmp, "daire", 9, decision)
    md = converted(files)[1]
    assert [md.count(text) for text in court] == [6, 6, 6], md[:300]
    exact(files)

    dates = ["Karar Tarihi: 14.02.2019", "Karar Tarihi: 03.11.2020", "Karar Tarihi: 27.06.2017"]
    for tops, numbered in ((dates, True), (dates, False), ([f"Vaka {n}" for n in range(1, 7)], True), ([f"Tablo {n}" for n in range(1, 7)], True)):
        def page(p, pno):
            put(p, 72, 80, tops[pno - 1])
            body(p, top=110, rows=30)
            if numbered:
                put(p, 290, 805, str(pno), 9)
        files = draw_pdf(tmp, "ustsatir", len(tops), page)
        assert [text for text in blocks(converted(files)[1]) if text in tops] == tops, (tops[0], numbered)
        exact(files)


def test_chapter_names_in_the_header(tmp):
    """Bölümden bölüme değişen üstbilgi, bölümler kısa olsa da atılır ve paragrafı bölmez; tek sayfalığı şüpheli gösterilir."""
    names = ["Giriş", "Kavramsal çerçeve", "Tarihsel gelişim", "Sorumluluğun şartları", "Zararın hesaplanması", "Sonuç"]

    def page(p, pno):
        put(p, 72, 50, "Ekler" if pno == 25 else names[(pno - 1) // 4], 9)
        for row in range(48):
            put(p, 72, 90 + 14 * row, "uygun bulunmuştur." if pno == 25 and row == 47 else DOLU)
        put(p, 290, 805, str(pno), 9)
    files = draw_pdf(tmp, "bolumadi", 25, page)
    _, md = converted(files)
    assert not any(name in md for name in names) and len(blocks(md)) == 3, blocks(md)[:4]
    assert re.search("şüpheli.*'Ekler'", run("probe", files[0]))
    exact(files)


def test_numbered_labels_that_are_not_headings(tmp):
    """Sayfa altındaki "Ek-n" etiketi ve altındaki başlığı yineleyen "KARAR n" üstbilgisi metnin arasına girmez."""
    def annex(p, pno):
        for row in range(48):
            put(p, 72, 80 + 14 * row, "uygun bulunmuştur." if pno == 6 and row == 47 else DOLU)
        put(p, 285, 805, f"Ek-{pno}", 9)
    files = draw_pdf(tmp, "ek", 6, annex)
    assert "Ek-" not in converted(files)[1]
    exact(files)

    def repeated(p, pno):
        put(p, 72, 45, f"KARAR {pno}", 9)
        put(p, 72, 90, f"KARAR {pno}", 15, "hebo")
        body(p, top=120, rows=30)
    for toc in (None, [[1, f"KARAR {n}", n] for n in range(1, 7)]):
        files = draw_pdf(tmp, "yineleyen", 6, repeated, toc=toc)
        _, md = converted(files)
        assert re.findall(r"(?m)^.*KARAR \d$", md) == [f"# KARAR {n}" for n in range(1, 7)], md[:300]
        exact(files)


def test_emphasis_inside_a_paragraph_is_not_a_heading(tmp):
    """--headings gövde puntosundaki kalın stile düzey verse de paragrafın ortasındaki kalın cümle başlık olmaz."""
    def page(p, pno):
        put(p, 72, 80, f"KARAR ÖZETİ {pno}", 11, "hebo")
        for row in range(12):
            if row == 5:
                put(p, 72, 110 + 14 * row, "Her zaman ve her koşulda uygulanacak olan usul budur, bunu ifade ettik. Bugün", 11, "hebo")
            else:
                put(p, 72, 110 + 14 * row, DOLU.rstrip(",") + "." if row == 4 else "uygun bulunmuştur." if row == 11 else DOLU)
    files = draw_pdf(tmp, "vurgu", 3, page)
    _, md = converted(files, "--headings", "11b=2")
    assert re.findall(r"(?m)^#+ .*", md) == [f"## KARAR ÖZETİ {n}" for n in (1, 2, 3)], md[:900]
    exact(files)


def test_given_heading_level_survives_joining(tmp):
    """--headings ile verilen düzey, satır önceki paragrafın hemen altında olsa da yer imi olsa da uygulanır."""
    def page(p, pno):
        for row in range(6):
            put(p, 72, 100 + 14 * row, DOLU if row < 5 else DOLU.rstrip(",") + ".")
        put(p, 72, 184, "YENİ BÖLÜMDEKİ UYGULAMA ESASLARI VE YÜRÜRLÜK TARİHİ", 12, "hebo")
        body(p, top=198, rows=20)
    for toc in ([[1, "YENİ BÖLÜMDEKİ UYGULAMA ESASLARI VE YÜRÜRLÜK TARİHİ", 1]], None):
        files = draw_pdf(tmp, "duzey", 1, page, toc=toc)
        _, md = converted(files, "--headings", "12b=2")
        assert "\n## YENİ BÖLÜMDEKİ UYGULAMA ESASLARI VE YÜRÜRLÜK TARİHİ\n" in md, (toc, md[:900])
        exact(files)
        _, md = converted(files, "--headings", "12b=0")
        assert "# YENİ" not in md, (toc, md[:900])


def test_wrapped_title_under_a_full_line(tmp):
    """Sağ kenara dayanıp noktayla biten satırın hemen altındaki, sarılmış kalın madde adı başlıktır."""
    def page(p, pno):
        for part in range(3):
            top = 90 + 140 * part
            for row in range(6):
                put(p, 72, top + 14 * row, DOLU if row < 5 else DOLU.rstrip(",") + ".")
            put(p, 72, top + 84, "Verilerin silinmesi, yok edilmesi veya aktarılması ile saklama ve imha", 11, "hebo")
            put(p, 72, top + 98, "sürelerinin belirlenmesi", 11, "hebo")
            put(p, 72, top + 112, DOLU)
            put(p, 72, top + 126, DOLU)
    files = draw_pdf(tmp, "sarili", 2, page)
    for options in (("--headings", "11b=2"), ()):
        _, md = converted(files, *options)
        assert len(re.findall(r"(?m)^#+ Verilerin silinmesi, .* belirlenmesi$", md)) == 6, (options, md[:900])
    exact(files)


def test_clauses_in_ragged_text(tmp):
    """Sola yaslı metinde "a) …," bentlerinin her biri ayrı paragraftır; sonraki sözcüğün sığdığı satır bilerek kırılmıştır."""
    clauses = ["a) Bakan: Adalet Bakanını,", "b) Bakanlık: Adalet Bakanlığını,", "c) Kurul: İhale Kurulunu,", "ifade eder."]
    lines = ["Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun", "görülmüş, davacının temyiz itirazları yerinde bulunmadığından hükmün",
             "onanmasına, aşağıda yazılı harcın temyiz edene yükletilmesine ve"]

    def page(p, pno):
        y = 90
        for part in range(4):
            for text in lines * 2 + ["karar verilmiştir.", "Bu Yönetmelikte geçen;"] + clauses:
                put(p, 72, y, text)
                y += 14
    files = draw_pdf(tmp, "bent", 2, page)
    out, md = converted(files)
    assert "paragraf kipi: gap" in out and [blocks(md).count(text) for text in clauses] == [8] * 4, (out, blocks(md)[:8])
    exact(files)


def test_hanging_indent(tmp):
    """Kaynakça ve numaralı maddede ilk satırdan içeride süren satırlar aynı paragraftır; paragraf başı girintisi yenisini açar."""
    entry = ["EREN, Borçlar Hukuku Genel Hükümler, yirmi yedinci baskı, Yetkin Yayınevi,", "Türk Borçlar Kanununa göre güncellenmiş ve genişletilmiş", "baskı, Ankara 2022."]

    def page(p, pno):
        for row in range(14):
            put(p, 72, 80 + 14 * row, DOLU if row < 13 else "uygun bulunmuştur.")
        for k in range(8):
            put(p, 72, 290 + 28 * k, f"{k + 1}. " + entry[0])
            put(p, 90, 304 + 28 * k, entry[1])
        for k in range(4):              # girintili paragraf, son satırı dolu biten paragraftan sonra
            put(p, 100, 540 + 42 * k, "Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun olup,")
            put(p, 72, 554 + 42 * k, DOLU)
            put(p, 72, 568 + 42 * k, DOLU)
    files = draw_pdf(tmp, "asili", 2, page)
    out, md = converted(files, "--para-mode", "margin")
    got = blocks(md)
    assert sum(text == f"{n}. {entry[0]} {entry[1]}" for text in got for n in range(1, 9)) == 16, got[:6]
    assert sum(text.startswith("Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun olup,") for text in got) == 8, got
    exact(files)


def test_page_markers_inside_a_paragraph(tmp):
    """Birkaç sayfa süren paragrafta her sayfanın işareti, sayfanın başladığı yerdedir; metin denetimini etkilemez."""
    def page(p, pno):
        for row in range(50):
            put(p, 72, 60 + 14 * row, DOLU.replace("Dava", f"S{pno}") if row == 0 else DOLU)
    files = draw_pdf(tmp, "isaret", 4, page)
    for options in ((), ("--raw-text",), ("--dehyphenate",)):
        _, md = converted(files, "--page-markers", *options)
        assert re.findall(r"<!-- s\. (\d+) -->", md) == ["1", "2", "3", "4"], (options, md[:300])
        assert all(re.search(rf"<!-- s\. {i} -->\s*S{i} ", md) for i in range(1, 5)), options
        exact(files)


def test_page_marker_in_a_long_bold_paragraph(tmp):
    """Başlık stilindeki uzun kalın paragraf sayfa değiştirse de işaret, yeni sayfanın başladığı yerdedir."""
    def page(p, pno):
        for row in range(48):
            bold = pno == 1 and row >= 44 or pno == 2 and row < 4
            text = DOLU.replace("Dava", f"S{pno}") if row == 0 else DOLU
            put(p, 72, 80 + 14 * row, "uygun bulunmuştur." if row in (3, 43) else text, 11, "hebo" if bold else "helv")
    files = draw_pdf(tmp, "kalin", 3, page)
    _, md = converted(files, "--page-markers")
    assert re.findall(r"<!-- s\. (\d+) -->", md) == ["1", "2", "3"], md[:300]
    assert all(re.search(rf"<!-- s\. {i} -->\s*\**S{i} ", md) for i in (1, 2, 3)), md
    exact(files)

    def split(p, pno):                  # iki sayfaya bölünmüş başlık bölünmez, işaret ardından gelir
        for row in range(48):
            if pno == 1 and row == 47 or pno == 2 and row == 0:
                put(p, 72, 80 + 14 * row, ("KİŞİSEL VERİLERİN SAKLANMASINA VE KORUNMASINA", "İLİŞKİN ESASLAR")[pno - 1], 11, "hebo")
            else:
                put(p, 72, 80 + 14 * row, "uygun bulunmuştur." if row in (46, 47) else DOLU)
    files = draw_pdf(tmp, "bolunmus", 2, split)
    _, md = converted(files, "--page-markers", "--headings", "11b=2")
    assert re.search(r"## KİŞİSEL .* KORUNMASINA İLİŞKİN ESASLAR\n\n<!-- s\. 2 -->\n\nDava", md), md[-900:]
    exact(files)


def blocks(md):
    """Ön madde dışındaki bloklar, vurgu ve kaçış işaretleri olmadan."""
    return [re.sub(r"[*\\\\]", "", part) for part in md.split("\n---\n", 1)[1].strip().split("\n\n")]


def test_footnotes_longer_than_the_text(tmp):
    """Dipnotu metninden uzun sayfalarda ve başka puntoyla dizilmiş bölümde düz yazı başlık olmaz."""
    def page(p, pno):
        put(p, 72, 90, f"Bölüm {pno}", 12, "hebo")
        for row in range(8):
            put(p, 72, 110 + 15 * row, "Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun,", 12)
        for row in range(30):
            put(p, 72, 300 + 12 * row, (f"{pno} " if row == 0 else "") + "Bkz. Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun,", 10)
    for count in (2, 5):
        files = draw_pdf(tmp, "dipnotlu", count, page)
        _, md = converted(files)
        assert re.findall(r"(?m)^#+ (.*)", md) == [f"Bölüm {n}" for n in range(1, count + 1)], md[:900]
        exact(files)

    def chapter(p, pno):
        for row in range(30):
            put(p, 72, 90 + 16 * row, DOLU, 12 if pno == 2 else 11)
    _, md = converted(draw_pdf(tmp, "iripunto", 4, chapter))
    assert "#" not in md and "**" not in md, md[:900]


def test_probe_looks_at_both_ends(tmp):
    """Tablo örneklemi belgenin sonunu da kapsar."""
    def page(p, pno):
        body(p, rows=20)
        for i in range(5 if pno > 15 else 0):
            p.draw_line((72, 500 + 20 * i), (400, 500 + 20 * i))
            p.draw_line((72 + 82 * i, 500), (72 + 82 * i, 580))
    pdf, _, _ = draw_pdf(tmp, "tablo", 29, page)
    out = run("probe", pdf)
    assert "Örneklem (15 sayfa)" in out and " 0 tablo" not in out and "UYGUN DEĞİL" in out, out
    assert "Örneklem (4 sayfa)" in run("probe", pdf, "--start-page", "26")


def test_page_range_is_checked(tmp):
    """0 "verilmedi" sayılmaz; geçersiz aralık bütün belgeyi işlemez."""
    pdf, out, _ = draw_pdf(tmp, "aralik", 3, lambda p, pno: body(p, rows=10))
    for option in ("--start-page", "--end-page"):
        assert "sayfa aralığı geçersiz" in run("convert", pdf, out, option, "0", ok=False)
    assert not os.path.exists(out)


# ---- Kanun dergisi (TBMM tutanak PDF'leri) ------------------------------------------------------------------

def gazette(p, n, heads, top=60):
    """OCR katmanlı kanun dergisi sayfası: üstbilgi satırı, altında madde metni."""
    grey(p, p.rect)
    put(p, 200, top, heads[n - 1], hidden=True)
    for row in range(20):
        put(p, 72, 120 + 14 * row, f"Sayfa {n} satır {row} " + DOLU, 10, hidden=True)


def test_gazette_headers_in_ocr_layer(tmp):
    """"No. 245 — 464 — 11 . 6 . 1963" üstbilgisi, OCR bozduğu sayfalarda da atılır; metindeki benzer satır kalır."""
    heads = ["— 463 —", "No. 245 — 464 — 11 . 6 . 1963", "JTo. 245 — 465 — 11 . 6 . 1963", "ffo. 245 — 46G — İl . 6 . 1963",
             "No. 245 467 11 . 6 . 1963", "No. 245 — 468 — 11 . 6 . 1963"]

    def page(p, n):
        gazette(p, n, heads)
        if n == 3:
            put(p, 72, 430, "No. 245 — 465 — 11 . 6 . 1963 sayılı karar", 10, hidden=True)
    files = draw_pdf(tmp, "dergi", 6, page)
    res, md = converted(files)
    assert not [h for h in heads if h in md.replace("sayılı karar", "").split("\n")] and "463" not in md, md
    assert md.count("1963") == 1 and "sayılı karar" in md, md
    assert not [ln for ln in md.split("\n") if ln.startswith("#")], md
    kept = [d["t"] for d in json.loads(read(files[2][:-3] + ".rapor.json"))["dropped"]]
    assert sorted(kept) == sorted(heads), kept
    exact(files, "KABUL EDİLEBİLİR")
    assert "No. 245 — 464 — 11 . 6 . 1963" in converted(files, "--keep", "— 464 —")[1]


def test_gazette_headers_on_two_pages(tmp):
    """İki sayfalık yasada da üstbilgi atılır: numarası ilk sayfanınkini izler."""
    files = draw_pdf(tmp, "ikisayfa", 2, lambda p, n: gazette(p, n, ["— 19 —", "No. 7 — 20 — 9.2.1962"]))
    md = converted(files)[1]
    assert "No. 7" not in md and "19 —" not in md, md


def test_lines_like_gazette_headers_are_kept(tmp):
    """Sayfa başındaki tutar ya da kanun künyesi, numarası sayfayla ilerlemiyorsa üstbilgi değildir."""
    heads = ["7453 — 27 — 28 . 2 . 1960", "7453 — 40 — 29 . 2 . 1960", "3588 16.11.1989", "7129 — 12 — 7 . 5 . 1958"]
    md = converted(draw_pdf(tmp, "kunye", 4, lambda p, n: gazette(p, n, heads)))[1]
    assert all(h in md for h in heads), md
    # Örnek satırların bulunduğu belgede de başka içerikli ilk satır kalır
    heads = ["— 81 —", "No. 7079 — 82 — 26 . 2 . 1958", "Fasıl 419 — Mahkeme masrafları", "No. 7079 — 84 — 26 . 2 . 1958"]
    md = converted(draw_pdf(tmp, "fasil", 4, lambda p, n: gazette(p, n, heads)))[1]
    assert heads[2] in md and "No. 7079" not in md, md


def articles(p, n, hidden=True):
    if hidden:
        grey(p, p.rect)
    if n > 1:
        for row in range(30):
            put(p, 72, 100 + 14 * row, f"{n} {row} " + DOLU, 10, hidden=hidden)
        return
    put(p, 150, 90, "Orman Umum Müdürlüğü Kanunu", 16, hidden=hidden)
    lines = ["MADDE 1. — Bağlı cetvelde gösterilen kadrolar kaldırılmıştır.", "MADDE 2. — Bu kanun neşri tarihinde meriyete girer.",
             "MADDE 3. — Bu kanun hükümlerini Maliye Vekili yürütür.", "28 Şubat 1960", "(1 A) İŞARETLİ CETVEL"]
    for i, text in enumerate(lines):
        put(p, 72, 140 + 34 * i, text, 13, hidden=hidden)


def test_ocr_article_text_is_not_heading(tmp):
    """OCR'ın gövdeden iri okuduğu madde metni düz metindir; büyük harfli cetvel adı ve belge adı başlık kalır."""
    files = draw_pdf(tmp, "madde", 3, articles)
    md = converted(files)[1]
    heads = [ln.lstrip("# ") for ln in md.split("\n") if ln.startswith("#")]
    assert heads == ["Orman Umum Müdürlüğü Kanunu", "(1 A) İŞARETLİ CETVEL"], md
    assert "\nMADDE 2. — Bu kanun neşri tarihinde meriyete girer.\n" in md, md
    exact(files, "KABUL EDİLEBİLİR")
    assert "### MADDE 2. —" in converted(files, "--headings", "13=3")[1], "--headings üstündür"


def test_digital_article_heading_is_unchanged(tmp):
    """Dijital metinde punto güvenilirdir: iri dizilmiş madde satırının düzeyine dokunulmaz."""
    md = converted(draw_pdf(tmp, "dijital", 3, lambda p, n: articles(p, n, hidden=False)))[1]
    assert re.search(r"^#+ MADDE 2\. —", md, re.M), md


TUTANAK = [("Cilt", "32", "33", "62", "63"), ("Birleşim", "60", "66", "53", "54"), ("Sayfa", "115", "1002", "487:502", "41,138:155")]


def minutes(p, columns, x=(72, 172, 292), step=16):
    """Sütun sütun yazılmış küçük tablo: pdftotext -raw onu satır satır okumaz."""
    put(p, 72, 100, "MADDE 9. — Bu Kanun hükümlerini Bakanlar Kurulu yürütür.")
    put(p, 72, 130, "BU KANUNA AİT TUTANAKLAR")
    for left, column in zip(x, columns):
        for row, cell in enumerate(column):
            put(p, left, 160 + step * row, cell)
    put(p, 72, 280, "Bu Kanunu Milli Savunma Komisyonu görüşmüştür.")


def test_number_table_read_by_columns_is_not_loss(tmp):
    """Kanun sonundaki "Cilt Birleşim Sayfa" tablosu: sıra ayrılığı kayıp sayılmaz, gerçek değişiklik yakalanır."""
    if not shutil.which("pdftotext"):
        return
    files = draw_pdf(tmp, "tutanak", 1, lambda p, n: minutes(p, TUTANAK))
    md = converted(files)[1]
    assert "32 60 115" in " ".join(md.split()), md
    out = exact(files, "KABUL EDİLEBİLİR")
    assert "s. 1 sayı tablosunu pdftotext sütun sütun okuyor" in out and "%0.0000" in out, out
    # rakam değişti, iki hücre yer değiştirdi, hücre silindi
    for old, text in (("1002", "1003"), ("487:502", "487:520"), ("41,138:155", "")):
        out, code = replaced(files, (old, text))
        assert code == 1 and "BAŞARISIZ" in out and "sayı tablosunu" not in out, (old, text, out)
    out, code = replaced(files, ("115", "@"), ("1002", "115"), ("@", "1002"))
    assert code == 1 and "sayı tablosunu" not in out, out


def test_prose_columns_are_not_confirmed_as_number_table(tmp):
    """Yan yana metin sütunları satır satır okunup doğrulanmış sayılmaz."""
    scripts = os.path.dirname(SCRIPT)
    code = f"import sys; sys.path.insert(0, {scripts!r}); from pdf2md import number_table as t\n" \
        "raw = 'Cilt\\n32\\n33\\nSayfa\\n115\\n1002\\nsol sütun\\nsürüyor\\nsağ sütun\\nbitiyor'\n" \
        "table = 'Cilt   Sayfa\\n32     115\\n33     1002\\n'\n" \
        "assert t(raw, table + 'sol sütun\\nsürüyor\\nsağ sütun\\nbitiyor')\n" \
        "assert not t(raw, table + 'sol sütun     sağ sütun\\nsürüyor       bitiyor')\n" \
        "assert not t(raw, 'sol sütun     sağ sütun\\nsürüyor       bitiyor')\n"
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert res.returncode == 0, res.stderr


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
    index_path = os.path.join(out, "00-icindekiler.md")
    with open(index_path, "a", encoding="utf-8") as f:
        f.write("- [Notum](bolumler/notum.md)\n")       # dizine elle eklenen bağlantı dosyayı bizim yapmaz
    for args in ((), ("--split-level", "1")):
        assert "00-icindekiler.md" in run("convert", pdf, out, *args, ok=False)
        assert "Notum" in read(index_path) and read(note) == "benim notum"
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(index)
    run("convert", pdf, out, "--split-level", "1", "--end-page", "1")
    assert sorted(os.listdir(os.path.join(out, "bolumler"))) == [f"0{i}-karar-{i}-ozeti.md" for i in range(1, 5)] + ["notum.md"]
    with open(os.path.join(out, "00-icindekiler.md"), "w", encoding="utf-8") as f:
        f.write("# Elle yazılmış dizin\n")
    assert "başka bir klasör ver" in run("convert", pdf, out, "--split-level", "1", ok=False)
    assert read(os.path.join(out, "00-icindekiler.md")) == "# Elle yazılmış dizin\n"
    assert "bir klasör değil" in run("convert", pdf, note, ok=False)


def test_split_checks_every_target_before_writing(tmp):
    """Son bölümdeki çakışma da önceki dosyalardan hiçbirini değiştirmemeli."""
    def page(p, number):
        put(p, 72, 90, f"Karar {number}", 14, "hebo")
        body(p, top=120, rows=10)
    pdf, out, md = draw_pdf(tmp, "cakisiyor", 2, page)
    parts = os.path.join(out, "bolumler")
    os.makedirs(parts)
    note = os.path.join(parts, "02-karar-2.md")
    with open(note, "w", encoding="utf-8") as f:
        f.write("Bu benim notum.")
    assert "02-karar-2.md" in run("convert", pdf, out, "--split-level", "1", ok=False)
    assert read(note) == "Bu benim notum." and os.listdir(parts) == ["02-karar-2.md"]
    assert os.listdir(out) == ["bolumler"] and not os.path.exists(md)


def test_split_untrusted_report(tmp):
    """İçindekilere elle eklenen bağlantı da raporsuz kalmış bölüm de silinmez."""
    pdf, out, _ = draw_pdf(tmp, "koru", 1, lambda p, n: body(p))
    for i, invalid in enumerate((None, "{bozuk", '{"files": [null]}', '{"files": ["bolumler/04-notum.md"]}')):
        folder = os.path.join(out, str(i))
        run("convert", pdf, folder, "--split-level", "1")
        report = os.path.join(folder, "koru.rapor.json")
        part = os.path.join(folder, "bolumler", "00-giris.md")
        index = os.path.join(folder, "00-icindekiler.md")
        note = os.path.join(folder, "bolumler", "04-notum.md")
        with open(note, "w", encoding="utf-8") as f:
            f.write("Kişisel not.")
        with open(index, "a", encoding="utf-8") as f:
            f.write("- [Not](bolumler/04-notum.md)\n")
        if invalid is None:
            os.remove(report)
        else:
            with open(report, "w", encoding="utf-8") as f:
                f.write(invalid)
        before = list(map(read, (part, index, note)))
        assert "başka bir klasör ver" in run("convert", pdf, folder, "--split-level", "1", ok=False)
        assert "başka bir klasör ver" in run("convert", pdf, folder, ok=False)
        assert not os.path.exists(report) if invalid is None else read(report) == invalid
        assert list(map(read, (part, index, note))) == before


def test_split_changed_part(tmp):
    """Kullanıcının sonradan değiştirdiği bölümün üzerine yazılmaz ve bölüm silinmez."""
    pdf, out, _ = draw_pdf(tmp, "degisen", 1, lambda p, n: body(p))
    run("convert", pdf, out, "--split-level", "1")
    part = os.path.join(out, "bolumler", "00-giris.md")
    with open(part, "w", encoding="utf-8") as f:
        f.write("Kendi metnim.")
    assert "00-giris.md" in run("convert", pdf, out, "--split-level", "1", ok=False)
    run("convert", pdf, out)
    assert read(part) == "Kendi metnim."


def test_split_protects_links(tmp):
    if os.name == "nt":
        return
    pdf, out, _ = draw_pdf(tmp, "bagli", 1, lambda p, n: body(p))
    run("convert", pdf, out, "--split-level", "1")
    folder, name = os.path.join(out, "bolumler"), "00-giris.md"
    part, note = os.path.join(folder, name), os.path.join(tmp, name)
    os.replace(part, note)
    before = read(note)
    os.symlink(note, part)
    assert "başka bir klasör ver" in run("convert", pdf, out, "--split-level", "1", ok=False)
    os.unlink(part)
    os.rmdir(folder)
    os.symlink(tmp, folder)
    assert "başka bir klasör ver" in run("convert", pdf, out, "--split-level", "1", ok=False)
    run("convert", pdf, out)
    assert read(note) == before


def test_two_documents_in_one_folder(tmp):
    """Aynı klasöre bölünmeden dönüştürülen başka belge, ötekinin bölümlerini silmez."""
    def page(p, pno):
        put(p, 72, 90, f"Karar {pno}", 14, "hebo")
        body(p, top=120, rows=30)
    a, b = draw_pdf(tmp, "a", 4, page), draw_pdf(tmp, "b", 4, page)
    out = os.path.join(tmp, "ortak")
    run("convert", a[0], out, "--split-level", "1")
    run("convert", b[0], out)
    assert os.path.exists(os.path.join(out, "00-icindekiler.md")) and len(os.listdir(os.path.join(out, "bolumler"))) == 4


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None for p in Path(folder).rglob("*")}


def test_same_name_different_sources(tmp):
    """Aynı adlı diğer dosya ana metni, raporu veya bölümleri devralamaz."""
    a, b, out = (Path(tmp) / name for name in ("a", "b", "ortak"))
    for folder, amount in ((a, "111.000"), (b, "222.000")):
        folder.mkdir()
        def page(p, n):
            put(p, 72, 90, "Karar", 14, "hebo")
            put(p, 72, 110, f"Tutar {amount} TL")
            body(p, top=135, rows=8)
        draw_pdf(folder, "karar", 1, page)
    run("convert", a / "karar.pdf", out, "--split-level", "1")
    before = snapshot(out)
    for args in ((), ("--split-level", "1")):
        assert "başka bir klasör ver" in run("convert", b / "karar.pdf", out, *args, ok=False)
        assert snapshot(out) == before
    shutil.copyfile(b / "karar.pdf", a / "karar.pdf")
    assert "önceki sürüm" in run("convert", a / "karar.pdf", out, ok=False)
    assert snapshot(out) == before


def test_main_output_protects_notes(tmp):
    """İlk çalıştırmada kişisel not, sonraki çalıştırmada elle düzenlenmiş çıktı korunur."""
    pdf, out, md = draw_pdf(tmp, "notlar", 1, lambda p, n: body(p, rows=10))
    os.mkdir(out)
    Path(md).write_text("Dava notlarım", encoding="utf-8")
    before = snapshot(out)
    assert "notlar.md" in run("convert", pdf, out, "--split-level", "1", ok=False)
    assert snapshot(out) == before
    os.rename(md, os.path.join(out, "kisisel.md"))
    run("convert", pdf, out, "--split-level", "1")
    with open(md, "a", encoding="utf-8") as f:
        f.write("Kişisel değerlendirme\n")
    before = snapshot(out)
    for args in ((), ("--split-level", "1")):
        assert "notlar.md" in run("convert", pdf, out, *args, ok=False)
        assert snapshot(out) == before


def test_orphan_index_prevents_mixed_output(tmp):
    """Ana dosya ve rapor taşınmışsa aynı adlı yeni belge eski bölümlerin yanına yazılmaz."""
    pdf, out, md = draw_pdf(tmp, "ortak", 1, lambda p, n: body(p, rows=10))
    run("convert", pdf, out, "--split-level", "1")
    for path in (Path(md), Path(md).with_suffix(".rapor.json")):
        path.rename(Path(tmp) / path.name)
    draw_pdf(tmp, "ortak", 2, lambda p, n: body(p, rows=12))
    before = snapshot(out)
    assert "00-icindekiler.md" in run("convert", pdf, out, ok=False)
    assert snapshot(out) == before


def test_previous_report_without_output_hashes(tmp):
    """0.2.0 raporu hâlâ doğrulanır. Üzerine yazmak için içerik aynı olmalı."""
    files = draw_pdf(tmp, "eski", 1, lambda p, n: body(p, rows=10))
    pdf, out, md = files
    converted(files, "--split-level", "1")
    path = Path(md).with_suffix(".rapor.json")
    old = json.loads(read(path))
    del old["md_sha256"], old["index_sha256"]
    path.write_text(json.dumps(old), encoding="utf-8")
    exact(files)
    before = snapshot(out)
    assert "başka bir klasör ver" in run("convert", pdf, out, "--page-markers", ok=False)
    assert snapshot(out) == before
    converted(files, "--split-level", "1")
    assert {"md_sha256", "index_sha256"} <= json.loads(read(path)).keys()
    converted(files, "--page-markers")
    assert "<!-- s. 1 -->" in read(md)


def test_index_of_another_document_is_never_removed(tmp):
    """Dizin sonradan başka belgeninkiyle değişmişse eski rapor onu ve bölümleri sildirmez."""
    def page(p, pno):
        put(p, 72, 90, f"Karar {pno}", 14, "hebo")
        body(p, top=120, rows=30)
    pdf, root, _ = draw_pdf(tmp, "eski", 3, page)
    for i, other in enumerate(("# Dizin\n\nKaynak: `baska.pdf`\n", "# Elle yazılmış\n")):
        out = os.path.join(root, str(i))
        index, parts = os.path.join(out, "00-icindekiler.md"), os.path.join(out, "bolumler")
        run("convert", pdf, out, "--split-level", "1")
        with open(index, "w", encoding="utf-8") as f:
            f.write(other)
        run("convert", pdf, out)
        assert read(index) == other and len(os.listdir(parts)) == 3, other
        os.remove(index)
        # Son raporda artık bölümler yok. Dizin kaldırılsa da sahipliği belirsiz dosyalara yazılmaz.
        assert "başka bir klasör ver" in run("convert", pdf, out, "--split-level", "1", ok=False)
        assert not os.path.exists(index) and len(os.listdir(parts)) == 3


def test_failed_write_keeps_the_previous_output(tmp):
    """Yeni dosyaların hepsi yazılmadan ne eskiler silinir ne de üzerlerine yazılır."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    old, removed = os.path.join(tmp, "a.md"), []
    with open(old, "w", encoding="utf-8") as f:
        f.write("eski")
    try:
        pdf2md.write_files(tmp, {"a.md": "yeni", "bolumler/b.md": None}, lambda: removed.append(1))
        raise AssertionError("hata bekleniyordu")
    except TypeError:
        pass
    assert read(old) == "eski" and not removed and os.listdir(tmp) == ["a.md"], os.listdir(tmp)
    pdf2md.write_files(tmp, {"a.md": "yeni", "bolumler/b.md": "b"}, lambda: removed.append(read(old)))
    assert removed == ["eski"] and read(old) == "yeni" and sorted(os.listdir(tmp)) == ["a.md", "bolumler"]


def test_blocked_target_does_not_cost_the_old_parts(tmp):
    """Yeni dosya yerine konamıyorsa (kilitli dosya) önceki dizin ve bölümler silinmiş olmaz."""
    def page(p, pno):
        put(p, 72, 90, f"Karar {pno}", 14, "hebo")
        body(p, top=120, rows=30)
    pdf, out, md = draw_pdf(tmp, "kilit", 3, page)
    run("convert", pdf, out, "--split-level", "1")
    os.remove(md)
    os.mkdir(md)
    assert "yazılamadı" in run("convert", pdf, out, ok=False)
    assert os.path.exists(os.path.join(out, "00-icindekiler.md")) and len(os.listdir(os.path.join(out, "bolumler"))) == 3
    os.rmdir(md)
    run("convert", pdf, out)
    assert sorted(os.listdir(out)) == ["bolumler", "kilit.md", "kilit.rapor.json"] and not os.listdir(os.path.join(out, "bolumler"))


def test_blocked_report_leaves_no_partial_output(tmp):
    pdf, out, _ = draw_pdf(tmp, "engel", 1, lambda p, n: body(p))
    (Path(out) / "engel.rapor.json").mkdir(parents=True)
    before = snapshot(out)
    assert "yazılamadı" in run("convert", pdf, out, "--split-level", "1", ok=False)
    assert snapshot(out) == before


def test_failed_move_restores_output(tmp):
    """Raporun taşınması veya eski bölümün kaldırılması son anda engellenebilir."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    root = Path(tmp)
    for name in ("a.md", "a.rapor.json", "eski1.md", "eski2.md"):
        (root / name).write_text(f"eski {name}", encoding="utf-8")
    before = snapshot(tmp)
    files = {"a.md": "yeni", "bolumler/b.md": "b", "a.rapor.json": "{}"}
    replace = os.replace
    for blocked in ("a.rapor.json", "eski2.md"):
        def fail(src, dst):
            if Path(dst) == root / blocked or Path(src) == root / blocked:
                raise PermissionError("kilitli")
            replace(src, dst)
        with patch.object(os, "replace", fail):
            try:
                pdf2md.write_files(tmp, files, lambda: [root / "eski1.md", root / "eski2.md"])
                raise AssertionError("taşıma başarısız olmalıydı")
            except PermissionError as exc:
                assert str(exc) == "kilitli"
        assert snapshot(tmp) == before


def test_failed_restore_keeps_backup(tmp):
    """Geri yükleme de engellenirse eski içerik hata iletisindeki yoldan kurtarılabilir."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    root = Path(tmp)
    main = root / "a.md"
    main.write_text("ilk içerik", encoding="utf-8")
    replace = os.replace

    def fail(src, dst):
        if Path(dst) == main and main.read_text(encoding="utf-8") == "ilk içerik":
            return replace(src, dst)
        raise PermissionError("kilitli")

    with patch.object(os, "link", side_effect=OSError("desteklenmiyor")), patch.object(os, "replace", fail):
        try:
            pdf2md.write_files(tmp, {"a.md": "yeni", "a.rapor.json": "{}"}, lambda: [])
            raise AssertionError("geri yükleme başarısız olmalıydı")
        except OSError as exc:
            assert "geri alma tamamlanamadı" in str(exc)
            assert any(p.is_file() and p != main and str(p) in str(exc)
                       and p.read_text(encoding="utf-8") == "ilk içerik" for p in root.rglob("*")), exc


def test_linked_or_restricted_output_stays_so(tmp):
    """Çıktı dosyası bağlantıysa gösterdiği dosya yenilenir; başkalarına kapatılmış dosya açılmaz."""
    if os.name == "nt":
        return
    pdf, out, md = draw_pdf(tmp, "baglanti", 1, lambda p, pno: body(p, rows=10))
    report, target = md[:-3] + ".rapor.json", os.path.join(tmp, "hedef.md")
    run("convert", pdf, out)
    os.replace(md, target)
    os.symlink(target, md)
    os.chmod(report, 0o600)
    run("convert", pdf, out, "--page-markers")
    assert os.path.islink(md) and "<!-- s. 1 -->" in read(target) and "Dava konusu" in read(target)
    assert os.stat(report).st_mode & 0o777 == 0o600, oct(os.stat(report).st_mode)
    with open(target, "w", encoding="utf-8") as f:
        f.write("eski")
    assert "başka bir klasör ver" in run("convert", pdf, out, ok=False)
    assert os.path.islink(md) and read(target) == "eski"


def test_main_outputs_cannot_redirect_into_input_or_parts(tmp):
    if os.name == "nt":
        return
    pdf, out, md = draw_pdf(tmp, "hedef", 1, lambda p, n: body(p, rows=10))
    folder = os.path.join(out, "bolumler")
    os.makedirs(folder)
    note = os.path.join(folder, "04-notum.md")
    with open(note, "w", encoding="utf-8") as f:
        f.write("Benim notum")
    with open(pdf, "rb") as f:
        original = f.read()
    for name in (md, md[:-3] + ".rapor.json"):
        for dest in (pdf, note):
            os.symlink(dest, name)
            assert "başka bir klasör ver" in run("convert", pdf, out, "--split-level", "1", ok=False)
            os.unlink(name)
            assert read(note) == "Benim notum" and os.listdir(out) == ["bolumler"]
            with open(pdf, "rb") as f:
                assert f.read() == original


def test_failed_write_through_a_link(tmp):
    """Bağlantının gösterdiği disk dolarsa oradaki eski çıktı olduğu gibi kalır."""
    if os.name == "nt":
        return
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    disk, out = os.path.join(tmp, "disk"), os.path.join(tmp, "out")
    os.mkdir(disk)
    os.mkdir(out)
    with open(os.path.join(disk, "a.md"), "w", encoding="utf-8") as f:
        f.write("eski")
    os.symlink(os.path.join(disk, "a.md"), os.path.join(out, "a.md"))

    def full(source, target):
        with open(target, "w", encoding="utf-8") as f:
            f.write("y")
        raise OSError(28, "No space left on device")
    copyfile, shutil.copyfile = shutil.copyfile, full
    try:
        pdf2md.write_files(out, {"a.md": "yeni"}, lambda: None)
        raise AssertionError("hata bekleniyordu")
    except OSError:
        pass
    finally:
        shutil.copyfile = copyfile
    assert read(os.path.join(disk, "a.md")) == "eski" and os.listdir(disk) == os.listdir(out) == ["a.md"], os.listdir(disk)
    pdf2md.write_files(out, {"a.md": "yeni"}, lambda: None)
    assert os.path.islink(os.path.join(out, "a.md")) and read(os.path.join(disk, "a.md")) == "yeni" and os.listdir(disk) == ["a.md"]


def test_document_named_like_the_index(tmp):
    """Adı dizin dosyasınınkiyle aynı olan PDF bölünmez, hiçbir şey yazılmaz; bölünmeden yeniden yeniden dönüştürülür."""
    def page(p, pno):
        put(p, 72, 90, f"Karar {pno}", 14, "hebo")
        body(p, top=120, rows=30)
    pdf, out, md = draw_pdf(tmp, "00-icindekiler", 3, page)
    assert "yeniden adlandır" in run("convert", pdf, out, "--split-level", "1", ok=False)
    assert not os.path.exists(out)
    for _ in range(2):
        run("convert", pdf, out)
        assert "Karar 3" in read(md)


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


def replaced(files, *pairs):
    """Markdown'da (eski, yeni) değişikliklerini yapıp verify'ı koşar, dosyayı geri yazar. Dönen: (çıktı, çıkış kodu)."""
    md = read(files[2])
    new = md
    for old, text in pairs:
        assert new.count(old) == 1, (new.count(old), old)
        new = new.replace(old, text)
    with open(files[2], "w", encoding="utf-8") as f:
        f.write(new)
    res = subprocess.run([sys.executable, SCRIPT, "verify", files[2], files[0]], capture_output=True, text=True, encoding="utf-8")
    with open(files[2], "w", encoding="utf-8") as f:
        f.write(md)
    return res.stdout + res.stderr, res.returncode


def test_verify_long_loss_in_a_long_file(tmp):
    """Oran küçük kalsa da 40 karakterlik tek kayıp başarısızlıktır."""
    line = "Karar tarihi: {}.03.2024, esas {} sayılı dosya incelendi ve görüşüldü."

    def page(p, pno):
        put(p, 72, 80, line.format(pno + 10, 4100 + 7 * pno))
        body(p, rows=42)
    files = draw_pdf(tmp, "uzunca", 40, page)
    converted(files)
    out, code = replaced(files, (line.format(15, 4135), ""))
    assert code == 1 and "BAŞARISIZ" in out and "s. 5:" in out, out


def test_verify_title_equal_to_the_header(tmp):
    """Üstbilgiyle aynı olan başlık silinirse, atılmış üstbilgi sanılıp gözden kaçmaz."""
    title = "KIDEM TAZMİNATI VE HAKLI NEDENLE FESİH"

    def page(p, pno):
        put(p, 72, 50, title, 9)
        if pno == 1:
            put(p, 72, 95, title, 14, "hebo")
        body(p, top=130, rows=40)
        put(p, 290, 805, str(pno), 9)
    files = draw_pdf(tmp, "makale", 6, page)
    converted(files)
    exact(files)
    out, _ = replaced(files, ("# " + title, ""))
    assert "TAM EŞLEŞME" not in out and "EKSİK [33]" in out, out


def test_verify_swapped_and_transposed_numbers(tmp):
    """Yer değiştirmiş iki tutar ve tablo sayfasında rakamı kaymış sayı görünür."""
    def page(p, pno):
        body(p, rows=30)
        if pno == 2:
            put(p, 72, 540, "Davacı lehine 12.450,75 TL, davalı lehine 8.321,10 TL vekâlet ücretine hükmedilmiştir.")
    files = draw_pdf(tmp, "tutar", 3, page)
    converted(files)
    out, _ = replaced(files, ("12.450,75", "@"), ("8.321,10", "12.450,75"), ("@", "8.321,10"))
    assert "TAM EŞLEŞME" not in out and "EKSİK" in out and "12.450,75" in out and "8.321,10" in out, out

    def table(p, pno):                  # hücreleri sütun sütun yazılmış tablo: iki tarafta sıra farklı
        body(p, rows=20 if pno == 2 else 45)
        if pno == 2:
            for col in range(5):
                for row in range(8):
                    put(p, 72 + 90 * col, 420 + 14 * row + 3 * (col % 2), f"{(row + 2) * (col + 3)}.{row}{col + 1}")
    files = draw_pdf(tmp, "cetvel", 12, table)
    converted(files)
    assert "sayılar tutmuyor" not in run("verify", files[2], files[0])
    out, _ = replaced(files, ("27.71", "72.71"))
    assert "TAM EŞLEŞME" not in out and "27.71" in out and "72.71" in out, out
    out, _ = replaced(files, ("27.71", "28.71"))        # tek rakamı değişmiş
    warning = next((ln for ln in out.split("\n") if "sayılar tutmuyor" in ln), "")
    if shutil.which("pdftotext"):
        assert "27.71" in warning and "28.71" in warning, out
    else:                               # yerleşik motorda sıra aynıdır; fark yerinde görünür
        assert "EKSİK [1] 7 FAZLA [1] 8" in out, out


def test_verify_double_print_on_another_page(tmp):
    """Üstbilgisi yalnız ikinci sayfada çift basılmış belgede ilk sayfadaki aynı sözlü başlığın kaybı görünür."""
    head = "KARAR DERGİSİ İKİNCİ SAYI ÖZETLERİ"

    def page(p, pno):
        put(p, 72, 45, head, 9)
        if pno == 1:
            put(p, 72, 130, head, 15, "hebo")
        body(p, top=180, rows=30)
        if pno == 2:
            put(p, 72.4, 45, head, 9)       # ardı ardına basılmış kopyayı PDFium kendisi siler
    files = draw_pdf(tmp, "cift", 4, page)
    _, md = converted(files)
    assert md.count(head) == 1, md[:300]
    exact(files)
    assert [d["p"] for d in json.loads(read(files[2][:-3] + ".rapor.json"))["doubled"]] == [2]
    out, code = replaced(files, (f"# {head}\n", "\n"))
    assert EXACT not in out and "KARARDERGİSİİKİNCİSAYIÖZETLERİ" in re.sub(r"\s", "", out), out


def test_verify_sees_colons_the_option_did_not_remove(tmp):
    """--strip-colon yalnız başlık sonundakini siler: gövdedeki saatin ':' işareti ve silinen başlık fark olarak görünür."""
    def page(p, pno):
        put(p, 72, 90, f"Konu {'abcd'[pno - 1]}:", 14, "hebo")
        put(p, 72, 120, f"Duruşma saat 1{pno}:30 olarak belirlendi.")
        body(p, top=150, rows=20)
    files = draw_pdf(tmp, "saat", 4, page)
    _, md = converted(files, "--strip-colon")
    assert "# Konu b\n" in md, md[:300]
    exact(files)
    for change, lost in ((("12:30", "1230"), "EKSİK [1] :"), (("# Konu b\n", "# Konu\n"), "EKSİK [2] b:")):
        out, _ = replaced(files, change)
        assert lost in out, (change, out)


def test_verify_empty_markdown_of_a_short_document(tmp):
    """Birkaç harflik belgede de boşaltılmış Markdown kabul edilmez."""
    files = draw_pdf(tmp, "kisa", 1, lambda p, pno: put(p, 72, 100, "Merhaba."))
    converted(files)
    exact(files)
    out, code = replaced(files, ("Merhaba.", ""))
    assert code and "BAŞARISIZ" in out, out


def test_verify_heading_printed_twice(tmp):
    """Kalın görünsün diye iki kez basılmış başlığın sözleri gövdede de geçiyorsa doğru çıktı geçer, silineni kalır."""
    head = "Davalının temyiz itirazları"

    def page(p, pno):
        body(p, rows=6)
        if pno == 2:
            put(p, 72, 200, head, 11, "hebo")
            put(p, 72, 230, head + " yerinde görülmemiştir.")
        body(p, top=260, rows=20)
        if pno == 2:
            put(p, 72.4, 200, head, 11, "hebo")
    files = draw_pdf(tmp, "ciftbaslik", 4, page)
    _, md = converted(files)
    exact(files)
    found = next(ln for ln in md.split("\n") if ln.strip("#* ") == head)
    assert "TAM EŞLEŞME" not in replaced(files, (found + "\n", "\n"))[0]


def test_verify_bold_header_on_a_page_with_a_table(tmp):
    """Kalın görünsün diye iki kez basılmış üstbilgi, tablolu ya da boş sayfada doğru çıktıyı başarısız göstermez."""
    def page(p, pno, fields, when):
        def head(dx):
            for x, text in ((72, "YARGITAY KARARLARI DERGİSİ"), (440, "Cilt 40 Sayı 3"))[:fields]:
                put(p, x + dx, 45, text, 9)
        head(0)
        if when == "hemen":
            head(0.4)
        body(p, top=100, rows=12)
        for r in range(8):
            for col in range(4):
                put(p, 72 + 115 * col, 290 + 16 * r, f"Kalem {pno}{r}" if col == 0 else f"{(r + 3) * (col + 2) + pno}.{r}{col}0,{col}{r}")
        body(p, top=440, rows=20)
        if when == "sonra":
            head(0.4)
    for fields, when in ((1, "hemen"), (2, "hemen"), (2, "sonra")):
        files = draw_pdf(tmp, "tablolu", 4, lambda p, pno: page(p, pno, fields, when))
        assert "YARGITAY" not in converted(files)[1], (fields, when)
        exact(files)

    def shadow(p, pno):                 # kopya, boş sayfada üstbilginin hemen ardındadır; PDFium onu kendisi siler
        put(p, 72, 45, "YARGITAY KARARLARI DERGİSİ", 9)
        if pno != 2:
            body(p, top=100, rows=40)
        put(p, 73.2, 45, "YARGITAY KARARLARI DERGİSİ", 9)
    files = draw_pdf(tmp, "golge", 4, shadow)
    converted(files)
    exact(files)


def test_verify_block_printed_twice(tmp):
    """İki kez basılmış üstbilgi iki satırlık ya da iki alanlı olup kopyası bloğun ardından gelse de doğru çıktı tamdır."""
    fields = {"iki satır": [(72, 40, "YARGITAY KARARLARI DERGİSİ"), (72, 52, "Hukuk Bölümü")],
              "iki alan": [(72, 45, "YARGITAY KARARLARI DERGİSİ"), (440, 45, "Cilt 40 Sayı 3")]}
    for name, parts in fields.items():
        def page(p, pno):
            for dx in (0, 0.4):
                for x, y, text in parts:
                    put(p, x + dx, y, text, 9)
            body(p, top=100, rows=12)
            for r in range(8):
                for col in range(4):
                    put(p, 72 + 115 * col, 290 + 16 * r, f"Kalem {pno}{r}" if col == 0 else f"{(r + 3) * (col + 2) + pno}.{r}{col}0,{col}{r}")
            body(p, top=440, rows=20)
        files = draw_pdf(tmp, "blok", 4, page)
        assert "YARGITAY" not in converted(files)[1], name
        exact(files)


def test_verify_repeated_heading_that_was_printed_twice(tmp):
    """PDF'te kalın görünsün diye iki kez basılmış başlık Markdown'da iki kez yazılırsa fazlalık görünür."""
    def page(p, pno):
        body(p, top=100, rows=8)
        for dx in (0, 0.4):
            put(p, 72 + dx, 235, f"Davalının temyiz itirazları {pno}", 13, "hebo")
        body(p, top=260, rows=20)
    files = draw_pdf(tmp, "yinelenen", 3, page)
    converted(files)
    exact(files)
    head = "# Davalının temyiz itirazları 2"
    out, _ = replaced(files, (head, head + "\n\n" + head))
    assert "FAZLA [26]" in out, out


def test_verify_repeated_line_of_a_table_is_not_a_double_print(tmp):
    """Alt alta iki aynı satır iki satırdır; biri silinirse fark görünür."""
    def page(p, pno):
        body(p, top=100, rows=8)
        for row in range(2):
            put(p, 72, 235 + 14 * row, "Onanmasına karar verildi.")
        body(p, top=290, rows=20)
    files = draw_pdf(tmp, "ayni", 1, page)
    _, md = converted(files)
    exact(files)
    line = re.search(r"Onanmasına karar verildi\.\s+Onanmasına karar verildi\.", md).group()
    assert "EKSİK" in replaced(files, (line, "Onanmasına karar verildi."))[0]


def test_verify_raw_line_like_a_heading(tmp):
    """--raw-text çıktısında '# Sonuç' diye başlayan gövde satırı, sonraki "Sonuç:" başlığından silinen ':' ile karışmaz."""
    def page(p, pno):
        body(p, rows=5)
        put(p, 72, 200, "# Sonuç")
        body(p, top=240, rows=5)
        put(p, 72, 340, "Sonuç:", 14, "hebo")
        body(p, top=370, rows=20)
    files = draw_pdf(tmp, "diyez", 2, page)
    _, md = converted(files, "--raw-text", "--strip-colon")
    assert "Sonuç:" not in md, md[:900]
    exact(files)


def test_verify_order_of_foreign_markdown(tmp):
    """Metnin yarısı yer değiştirmişse eksik olmasa da SIRA FARKI ile kalır."""
    words = "elma armut kiraz üzüm ayva incir erik nar muz limon dut vişne".split()
    paras = [" ".join(words[(i * 5 + j * (i + 1)) % 12] + str(i) for j in range(9)) for i in range(8)]
    pdf, _, _ = draw_pdf(tmp, "sira", 1, lambda p, pno: [put(p, 72, 100 + 40 * i, t) for i, t in enumerate(paras)])
    path = os.path.join(tmp, "sira.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(paras[4:] + paras[:4]))
    assert "SIRA FARKI" in run("verify", path, pdf, ok=False)


def test_long_document_in_parallel(tmp):
    """Çekirdeklere dağıtılan uzun belge sayfa sırasını korur."""
    files = draw_pdf(tmp, "uzun", 160, lambda p, pno: (put(p, 72, 80, f"Karar metni {pno} sayılı dosyada."), body(p, rows=6)))
    _, md = converted(files)
    assert [int(n) for n in re.findall(r"metni (\d+) sayılı", md)] == list(range(1, 161))
    exact(files)


def test_selection_options(tmp):
    """--headings, --drop, --keep ve --dehyphenate."""
    def page(p, pno):
        put(p, 72, 50, "DERGİ ADI", 9)
        put(p, 72, 90, f"Vurgu {pno}", 14, "hebo")
        put(p, 72, 120, "Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun görülme-")
        put(p, 72, 134, "miştir.")
        put(p, 72, 170, "Filigran satırı burada durur.")
        body(p, top=200, rows=20)
    files = draw_pdf(tmp, "secim", 4, page)
    _, md = converted(files)
    assert "# Vurgu 1" in md and "DERGİ ADI" not in md and "Filigran" in md and "görülme-miştir" in md, md[:600]
    _, md = converted(files, "--headings", "14b=0", "--drop", "^Filigran", "--keep", "^DERGİ", "--dehyphenate")
    assert "# " not in md and md.count("DERGİ ADI") == 4 and "Filigran" not in md, md[:600]
    assert "görülmemiştir." in md and "görülme-" not in md, md[:600]
    exact(files)


def test_hyphen_after_a_digit_is_kept(tmp):
    """--dehyphenate satır sonunda rakamdan sonraki tireyi (eksi, bent, aralık) silmez."""
    def page(p, pno):
        for i in range(12):
            put(p, 72, 100 + 42 * i, "Dava konusu olayda mahkemece verilen karar uyarınca hesaptaki bakiye -1.250,00-")
            put(p, 72, 114 + 42 * i, "tutarında olup verilen karar usul ve yasaya uygundur, sanığın eylemi TCK m. 142/2-")
            put(p, 72, 128 + 42 * i, "h bendine uymaktadır.")
    files = draw_pdf(tmp, "eksi", 2, page)
    _, md = converted(files, "--dehyphenate")
    assert md.count("-1.250,00-tutarında") == 24 and md.count("142/2-h bendine") == 24, md[:900]
    exact(files)


def test_soft_hyphen_joins_the_word(tmp):
    def page(p, pno):
        for i in range(12):
            put(p, 72, 100 + 28 * i, "Dava konusu olayda mahkemece verilen karar usul ve yasaya uygun yönet\xad")
            put(p, 72, 114 + 28 * i, "melik hükümlerine göre verilmiştir.")
    assert converted(draw_pdf(tmp, "yumusak", 1, page))[1].count("yönetmelik") == 12


def test_verify_superscript_digit(tmp):
    def page(p, n):
        put(p, 72, 90, "Hesapta 10² olarak verilen deger.")
        body(p, top=120, rows=10)
    files = draw_pdf(tmp, "uslu", 1, page)
    converted(files)
    exact(files)
    out, _ = replaced(files, ("10²", "102"))
    assert "TAM EŞLEŞME" not in out and "EKSİK [1] ² FAZLA [1] 2" in out, out
    assert "UYARI: üst veya alt simgeli rakam" in out, out


def test_verify_multiplication_marks(tmp):
    """Tutarların içinde bir çarpma işareti kaybolduğunda veya eklendiğinde fark görünür."""
    html = ("<p>Hesap 12∙500 TL, toplam 14 • 600 TL ve kalan 12500 TL olarak belirlenmiştir. "
            "12 * 80 ifadesinde çarpanlar ayrıdır.</p>")
    pdf = story_pdf(os.path.join(tmp, "hesap.pdf"), html)
    out = os.path.join(tmp, "hesap-md")
    files = pdf, out, os.path.join(out, "hesap.md")
    converted(files)
    assert "0 yer, 0 karakter" in exact(files)
    for old, new, expected in (("12∙500", "12500", "EKSİK [1] ∙"), ("14 • 600", "14600", "EKSİK [1] •"),
                               ("12500", "12*500", "FAZLA [1] *"), ("12500", "12 * 500", "FAZLA [1] *"),
                               (r"12 \* 80", "1280", "EKSİK [1] *")):
        result, _ = replaced(files, (old, new))
        assert "TAM EŞLEŞME" not in result and expected in result and "çarpma işlemini" in result, result


def test_verify_literal_page_marker(tmp):
    """Bir PDF sayfa işaretinin yazılışını örnek verebilir. Dönüştürücünün eklediği işaretle karışmaz."""
    pdf = story_pdf(os.path.join(tmp, "im.pdf"), "<p>Metindeki &lt;!-- s. 9 --&gt; işareti delildir.</p>")
    out = os.path.join(tmp, "im-md")
    files = pdf, out, os.path.join(out, "im.md")
    _, md = converted(files, "--page-markers")
    assert "<!-- s. 1 -->" in md and r"\<!-- s. 9 -->" in md
    exact(files)
    result, _ = replaced(files, (r"\<!-- s. 9 -->", ""))
    assert "EKSİK [10] <!--s.9-->" in result, result


def test_verify_source_changed(tmp):
    """Aynı sayfa sayısı ve aynı metin, görseli değişen PDF'in eski raporunu geçerli kılmaz."""
    files = draw_pdf(tmp, "kaynak", 2, lambda p, n: n == 2 or body(p))
    pdf, _, md = files
    converted(files)
    copy = shutil.copyfile(pdf, os.path.join(tmp, "kopya.pdf"))
    assert EXACT in run("verify", md, copy)
    with pymupdf.open(pdf) as doc:
        page = doc[1]
        grey(page, page.rect)
        doc.saveIncr()
    out = run("verify", md, pdf, ok=False)
    assert "PDF değişmiş" in out and "TAM EŞLEŞME" not in out and "Karşılaştırma motoru" not in out, out
    converted(files)
    assert "s. 2 yalnız görsel" in exact(files, "KABUL EDİLEBİLİR")


def test_pdf_changes_during_processing(tmp):
    """Kaynak okunurken değişirse eski metinle yeni PDF için geçerli rapor veya sonuç üretilmez."""
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import pdf2md
    files = draw_pdf(tmp, "degisiyor", 1, lambda p, n: body(p, rows=8))
    pdf, out, md = files
    digest = pdf2md.pdf_sha256

    def append(path):
        value = digest(path)
        with open(path, "ab") as f:
            f.write(b"\n")
        return value

    for args in (["convert", pdf, out], ["verify", md, pdf]):
        with patch.object(pdf2md, "pdf_sha256", append), patch.object(sys, "argv", [SCRIPT] + args):
            try:
                pdf2md.main()
                raise AssertionError("işlem durmalıydı")
            except SystemExit as exc:
                assert "sırasında değişti" in str(exc), exc
        if args[0] == "convert":
            assert not os.listdir(out)
            converted(files)


def test_verify_invalid_report(tmp):
    """Eski ya da bozuk raporla sayfa seçilmez, dönüştürme yenilenir."""
    files = draw_pdf(tmp, "bozukrapor", 3, lambda p, n: body(p, rows=8))
    converted(files, "--start-page", "2")
    path = files[2][:-3] + ".rapor.json"
    original = json.loads(read(path))
    for key, value in (("last_page", None), ("last_page", 4), ("last_page", 1), ("first_page", "2"),
                       ("first_page", 0), ("first_page", True), ("pages", 3.0), ("pdf_sha256", None),
                       ("truncated", "false"), ("raw_text", 0), ("dehyphenate", None),
                       ("image_only_pages", [1]), ("ocr_pages", [False]), ("broken_pages", None),
                       ("colons", {"Başlık": [42]}), ("block_kinds", "xyz"), ("dropped", [None]),
                       ("doubled", [{"p": 2, "t": "x", "top": True, "k": "cift", "n": "iki"}])):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({**original, key: value}, f)
        out = run("verify", files[2], files[0], ok=False)
        assert "rapor bozuk" in out and "Traceback" not in out, (key, value, out)
    del original["pdf_sha256"]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(original, f)
    out = run("verify", files[2], files[0], ok=False)
    assert "eski" in out and "convert" in out and "TAM EŞLEŞME" not in out, out


def test_verify_wrong_pdf(tmp):
    """Sayfa sayısı tutmayan PDF ile karşılaştırma başlamadan durur."""
    files = draw_pdf(tmp, "bir", 3, lambda p, pno: body(p))
    other = draw_pdf(tmp, "iki", 4, lambda p, pno: body(p))
    converted(files)
    assert "3 sayfalık bir PDF'ten üretilmiş" in run("verify", files[2], other[0], ok=False)


def run_test(test):
    with tempfile.TemporaryDirectory() as tmp:
        try:
            test(tmp)
        except Exception:
            return test.__name__, traceback.format_exc()
    return test.__name__, None


if __name__ == "__main__":
    import test_bes_ozellik, test_cizgisiz, test_sayi_ocr, test_sutunlar, test_tablo_disa_aktar, test_tarama_duzelt
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    print("Doğrulama motoru: " + ("pdftotext" if shutil.which("pdftotext") else "yerleşik (pdftotext yok)"))
    modules = [sys.modules[__name__], test_bes_ozellik, test_cizgisiz, test_sayi_ocr,
               test_sutunlar, test_tablo_disa_aktar, test_tarama_duzelt]
    tests = {k: fn for mod in modules for k, fn in sorted(vars(mod).items())
             if k.startswith("test_") and callable(fn) and any(a in k for a in sys.argv[1:] or [""])}
    real_ocr = [name for name in tests if name.startswith("test_local_ocr_real")]
    if real_ocr and (not shutil.which("tesseract") or "tur" not in
            subprocess.run(["tesseract", "--list-langs"], capture_output=True, timeout=10).stdout.decode(errors="replace").splitlines()):
        for name in real_ocr:
            print(f"ATLANDI {name} (Tesseract ve tur dil paketi gerekir)")
        real_ocr = []
    # Hücrelerin ikinci okuması süreyle sınırlı. Gerçek OCR testlerini diğer işlemlerle yarıştırma.
    results = [run_test(tests[name]) for name in real_ocr]
    others = [test for name, test in tests.items() if not name.startswith("test_local_ocr_real")]
    if others:
        with concurrent.futures.ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
            results.extend(pool.map(run_test, others))
    for name, error in results:
        print(f"KALDI  {name}\n{error}" if error else f"GEÇTİ  {name}")
    sys.exit(1 if any(error for _, error in results) else 0)
