# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24.3,<2", "pypdfium2>=5,!=5.5.0,<6"]
# ///
"""Metin çıkarma motorunun (pdfmotor) ve karşılaştırmanın (karsilastir) testleri.

Çalıştırma: uv run tests/test_motor.py
PyMuPDF yalnız örnek PDF'leri çizmek içindir; motor onu kullanmaz.
"""
import io, os, pathlib, re, subprocess, sys, tempfile, time, traceback

import pymupdf

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import karsilastir                                                                              # noqa: E402
import pdfmotor                                                                                 # noqa: E402


def written(path, objects):
    """PDF'i nesne nesne yazar; objects 1. nesneden başlayarak gövdeleridir, birincisi katalogdur."""
    out, offsets = "%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{start}\n%%EOF\n"
    with open(path, "w", encoding="latin-1") as f:
        f.write(out)
    return path


def flow(content, entries=""):
    return f"<<{entries}/Length {len(content)}>>\nstream\n{content}\nendstream"


def raw_pdf(path, content, font, extra=()):
    """Tek sayfalık PDF'i nesne nesne yazar: yazı tipi sözlüğü ve içerik akışı olduğu gibi."""
    return written(path, [
        "<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        flow(content), font, *extra])


def drawn(tmp, draw, pages=1, finish=None):
    doc = pymupdf.open()
    for _ in range(pages):
        draw(doc.new_page(width=595, height=842))
    if finish:
        finish(doc)
    path = os.path.join(tmp, "cizim.pdf")
    doc.save(path)
    return path


def first_page(path, **options):
    with pdfmotor.Document(path) as doc:
        return doc.page(1, **options)


def texts(page):
    return ["".join(s["text"] for s in p["spans"]) for p in page.pieces]


def test_overprinted_accent_pdf(tmp):
    """Aksanlar ayrı metin nesneleri. Akıştaki sıradan bağımsız olarak harfe bağlanır."""
    def draw(page):
        font = "Times-Roman"
        for i, (word, sign) in enumerate((("Muller", "¨"), ("Dolar", "´"))):
            y = 100 + 30 * i
            start = 80 + pymupdf.get_text_length(word[0], font, 12)
            off = (pymupdf.get_text_length(word[1], font, 12) - pymupdf.get_text_length(sign, font, 12)) / 2
            page.insert_text((80, y), word, fontsize=12, fontname=font)
            page.insert_text((start + off, y - 0.05), sign, fontsize=12, fontname=font)
    assert texts(first_page(drawn(tmp, draw))) == ["Müller", "Dólar"]


def _accent_sample(s, x=100):
    from types import SimpleNamespace
    view = SimpleNamespace(left=0, bottom=0, w=200, h=300)
    style = (10, ("Times", False, False, 0.7, -0.2), (1, 0))
    chars = ([ord(c) for c in s], [(x, 100, x, 108, x + 4, 98)] * len(s), [style] * len(s),
             list(range(1, len(s) + 1)))
    return chars, view


def test_overprinted_accent_order():
    for s, expected in (("a¨", "ä"), ("´u", "ú"), ("¨ı", "ı\u0308")):
        chars, view = _accent_sample(s)
        out = pdfmotor._attach_accents(chars, set(), view)
        assert "".join(map(chr, out[0])) == expected
        assert all(len(col) == len(expected) for col in out)
        assert out[3] == [1 if s[0].isalpha() else 2] * len(expected)


def test_uncertain_accents_stay_in_place():
    for s in ("a¨o", "¨a´", "7¨", "B´", "a'", "a¨"):
        chars, view = _accent_sample(s)
        assert pdfmotor._attach_accents(chars, {1} if s == "a¨" else set(), view) is chars
    chars, view = _accent_sample("a¨", -1)
    assert pdfmotor._attach_accents(chars, set(), view) is chars
    chars, view = _accent_sample("a¨")
    chars[3][1] = 1
    assert pdfmotor._attach_accents(chars, set(), view) is chars
    chars[3][1] = 2
    chars[1][1] = (101, 100, 101, 108, 105, 98)
    assert pdfmotor._attach_accents(chars, set(), view) is chars


def test_column_barriers(tmp):
    def frame(page):
        for x in (40, 210, 520):
            page.draw_line((x, -50), (x, 270), color=(1, 1, 1))
        for y in (50, 150, 270):
            page.draw_line((40, y), (520, y), color=(1, 1, 1))
        page.draw_line((40, 130), (210, 130))

    path = drawn(tmp, frame)
    assert not first_page(path).column_barriers
    page = first_page(path, grids=True)
    assert page.grid_bounds == [(40, 0, 520, 270)] and not page.grid_boxes
    assert page.column_barriers == [(40, 0, 210, 270)]
    assert page.horizontal_rules == [(130, 40, 210)]


def test_column_barriers_visible_vertical(tmp):
    def frame(page):
        for x in (40, 210, 520):
            page.draw_line((x, -50), (x, 270), color=(1, 1, 1))
        for y in (50, 150, 270):
            page.draw_line((40, y), (520, y), color=(1, 1, 1))
        page.draw_line((210, 50), (210, 270), dashes="[3 2] 0")

    page = first_page(drawn(tmp, frame), grids=True)
    assert page.grid_bounds == page.column_barriers == [(40, 0, 520, 270)]


def test_turkish_letters_of_missing_font(tmp):
    """Gömülü olmayan yazı tipinde genişliği sıfır verilmiş İ, ş, ğ kaybolmaz ve yerinde kalır."""
    widths = " ".join("0" if code in (208, 221, 222, 240, 253, 254) else "500" for code in range(32, 256))
    font = ("<</Type/Font/Subtype/TrueType/BaseFont/TimesNewRoman/FirstChar 32/LastChar 255/Widths[" + widths + "]"
            "/Encoding<</Type/Encoding/BaseEncoding/WinAnsiEncoding/Differences[208/Gbreve 221/Idotaccent/Scedilla "
            "240/gbreve 253/dotlessi/scedilla]>>/FontDescriptor 6 0 R>>")
    descriptor = ("<</Type/FontDescriptor/FontName/TimesNewRoman/Flags 34/FontBBox[-568 -307 2000 1007]/ItalicAngle 0"
                  "/Ascent 891/Descent -216/CapHeight 662/StemV 80>>")
    # her harf ayrı metin nesnesi: PDFium genişliği sıfır olan nesneyi metin sayfasına almaz
    word, content, x = "\xddtira\xf0 kabul edilmi\xfe", "", 72
    for ch in word:
        content += f"BT /F1 12 Tf {x} 700 Td ({ch}) Tj ET\n"
        x += 6
    page = first_page(raw_pdf(os.path.join(tmp, "eksik.pdf"), content, font, [descriptor]))
    assert "".join(texts(page)).replace(" ", "") == "İtirağkabuledilmiş", texts(page)
    # bir nesnede yinelenen harf düşmez; kalın görünsün diye üst üste basılan kopya eklenmez
    content = ("BT /F1 12 Tf 72 700 Td (al) Tj ET BT /F1 12 Tf 84 700 Td [(\xfe) -500 (\xfd) -500 (\xfe)] TJ ET "
               + "".join(f"BT /F1 12 Tf {x} 680 Td (\xfe) Tj ET " for x in (72, 72.4)))
    page = first_page(raw_pdf(os.path.join(tmp, "eksik2.pdf"), content, font, [descriptor]))
    got = "".join(texts(page))
    assert got.count("ş") == 3 and got.count("ı") == 1, texts(page)


HELV = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"


def mapped(tmp, content, *pairs):
    """Harflerinin Unicode karşılığı verilen yazı tipiyle yazılmış sayfanın metinleri."""
    table = " ".join(f"<{ord(ch):02X}> <{code}>" for ch, code in pairs)
    cmap = ("/CIDInit /ProcSet findresource begin begincmap 1 begincodespacerange <00> <FF> endcodespacerange "
            f"{len(pairs)} beginbfchar {table} endbfchar endcmap end")
    font = HELV.replace(">>", "/ToUnicode 6 0 R>>")
    path = raw_pdf(os.path.join(tmp, "eslem.pdf"), content, font, [f"<</Length {len(cmap)}>>\nstream\n{cmap}\nendstream"])
    return texts(first_page(path))


def test_letters_outside_the_basic_plane(tmp):
    """PDFium'un iki yarım kod olarak verdiği matematik harfi tek harf olur; eşi olmayan yarım, dosyayı bozmaz."""
    got = mapped(tmp, "BT /F1 12 Tf 72 700 Td (axb) Tj 0 -20 Td (ayb) Tj ET", ("x", "D835DC65"), ("y", "D835"))
    assert got == ["a\U0001d465b", "a\ufffdb"], got
    "".join(got).encode("utf-8")


def test_scaled_text_with_wide_gaps(tmp):
    """Nesnenin içindeki geniş aralığa PDFium'un eklediği boşluğun matrisi başkadır; punto ve yön ilk harften alınır."""
    content = ("BT /F1 24 Tf 0.5 0 0 0.5 72 700 Tm [(Esas) -900 (Karar) -900 (No)] TJ "
               "/F1 12 Tf 0 1 -1 0 300 300 Tm [(yan) -900 (yazi)] TJ 1 0 0 1 72 660 Tm (duz) Tj ET")
    page = first_page(raw_pdf(os.path.join(tmp, "aralik.pdf"), content, HELV))
    assert {round(s["size"], 2) for p in page.pieces for s in p["spans"]} == {12.0}, page.pieces
    assert " ".join(texts(page)).split() == ["Esas", "Karar", "No", "duz"], texts(page)
    assert "".join(page.rotated).replace(" ", "") == "yanyazi", page.rotated


def test_ligature_keeps_all_letters(tmp):
    """Tek biçimle basılan "ffi" ve "…" bütün harfleriyle, boşluksuz okunur."""
    got = mapped(tmp, "BT /F1 12 Tf 72 700 Td (eWcient) Tj 0 -20 Td (son% ve) Tj ET",
                 ("W", "006600660069"), ("%", "002E002E002E"))
    assert got == ["efficient", "son... ve"], got


def test_actual_text(tmp):
    """ActualText etiketli metinde PDFium bütün harfleri aynı yere koyar: yinelenen harf düşmez, metin yinelenmez."""
    line = "Mahkememizin 1122 sayili karari 11.11.2011 tarihlidir"
    content = (f"BT /F1 12 Tf 72 700 Td /Span <</ActualText ({line})>> BDC ({line}) Tj EMC "
               "0 -20 Td (onceki ) Tj /Span <</ActualText (Esas 2019/7)>> BDC (Esas ) Tj /F1 12.5 Tf (2019) Tj "
               "/F1 12 Tf (/7) Tj EMC ( sayili) Tj ET")
    got = texts(first_page(raw_pdf(os.path.join(tmp, "etiket.pdf"), content, HELV)))
    assert "".join(got).replace(" ", "") == (line + "onceki Esas 2019/7 sayili").replace(" ", ""), got
    # boş etiket metin taşımaz: altındaki nesnelerin hepsi okunur
    content = ("BT /F1 12 Tf 72 700 Td (ilk ) Tj /Span <</ActualText ()>> BDC (davaci ) Tj /F1 12.5 Tf (mahkeme ) Tj "
               "/F1 12 Tf (karar) Tj EMC ( devam) Tj ET")
    got = texts(first_page(raw_pdf(os.path.join(tmp, "bosetiket.pdf"), content, HELV)))
    assert "".join(got) == "ilk davaci mahkeme karar devam", got


def test_actual_text_outside_the_basic_plane(tmp):
    """Yalnız matematik harfi ya da emoji taşıyan ActualText kaybolmaz; etiketi paylaşan nesneler onu yinelemez."""
    for label, under, want in (("D835DC65", "(x) Tj", "\U0001d465"), ("D835DC65D83DDE00", "(xy) Tj", "\U0001d465\U0001f600"),
                               ("D835DC65D835DC66", "(x) Tj /F1 12.5 Tf (y) Tj /F1 12 Tf", "\U0001d465\U0001d466"),
                               ("0009", "( ) Tj", "")):
        content = f"BT /F1 12 Tf 72 700 Td (oran ) Tj /Span <</ActualText <FEFF{label}>>> BDC {under} EMC (tir) Tj ET"
        got = texts(first_page(raw_pdf(os.path.join(tmp, "etiket.pdf"), content, HELV)))
        assert "".join("".join(got).split()) == f"oran{want}tir", (label, got)


def test_negative_font_size(tmp):
    """Eksi punto ile ters çevrilmiş koordinat birbirini götürür: yazı yataydır."""
    page = first_page(raw_pdf(os.path.join(tmp, "eksi.pdf"),
                              "BT /F1 -12 Tf -1 0 0 -1 72 700 Tm (duz yazi) Tj ET", HELV))
    assert texts(page) == ["duz yazi"] and not page.rotated and round(page.pieces[0]["size"]) == 12, (texts(page), page.rotated)


def test_form_values_and_notes(tmp):
    """Doldurulmuş form alanı (görünümü kaydedilmemiş olsa da) ve serbest metin notu okunur; gizli alan okunmaz."""
    def finish(doc):
        page = doc[0]
        for i, name in enumerate(("Ayse Yilmaz", "Mehmet Demir", "gizli deger")):
            field = pymupdf.Widget()
            field.field_name, field.field_type, field.field_value = f"alan{i}", pymupdf.PDF_WIDGET_TYPE_TEXT, name
            field.rect, field.text_fontsize = pymupdf.Rect(150, 88 + 30 * i, 400, 104 + 30 * i), 11
            page.add_widget(field)
        _, bare, hidden = (w.xref for w in page.widgets())
        doc.xref_set_key(bare, "AP", "null")
        doc.xref_set_key(hidden, "F", "2")
        page.add_freetext_annot(pymupdf.Rect(72, 300, 400, 320), "serbest not")
    path = drawn(tmp, lambda page: page.insert_text((72, 100), "Ad Soyad:"), finish=finish)
    got = texts(first_page(path))
    assert sorted(got) == ["Ad Soyad:", "Ayse Yilmaz", "Mehmet Demir", "serbest not"], got


def test_form_page_keeps_its_size(tmp):
    """Sayfa kutusu sayfa ağacından miras alınıyorsa alanı içeriğe katmak sayfayı Letter'a (612x792) kırpmaz."""
    def finish(doc):
        field = pymupdf.Widget()
        field.field_name, field.field_type, field.field_value = "alan", pymupdf.PDF_WIDGET_TYPE_TEXT, "Ankara"
        field.rect, field.text_fontsize = pymupdf.Rect(72, 400, 300, 416), 11
        doc[0].add_widget(field)
        tree = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
        for key, box in (("MediaBox", "[0 0 700 900]"), ("CropBox", "[50 40 645 882]")):
            doc.xref_set_key(tree, key, box)
        doc.update_object(doc[0].xref, re.sub(r"/(MediaBox|CropBox) \[[^]]*\]", "", doc.xref_object(doc[0].xref)))
    def draw(page):
        page.set_mediabox(pymupdf.Rect(0, 0, 700, 900))
        page.insert_text((72, 40), "en ustteki satir")
        page.insert_text((560, 60), "sagda")
    page = first_page(drawn(tmp, draw, finish=finish))
    assert (round(page.width), round(page.height)) == (595, 842), (page.width, page.height)
    assert sorted(texts(page)) == ["Ankara", "en ustteki satir", "sagda"], texts(page)


def test_form_letters_missing_in_the_field_font(tmp):
    """Alanın yazı tipinde olmayan "İ", "ğ", "ı" düşmez. Kayıtlı görünüm, belge onu eski saymıyorsa okunur."""
    values = ["Şükrü Işığıgüzel", "İğdır Asliye Hukuk Mahkemesi", "yeni deger"]
    def finish(doc, need=True):
        for i, value in enumerate(values):
            field = pymupdf.Widget()
            field.field_name, field.field_type, field.field_value = f"alan{i}", pymupdf.PDF_WIDGET_TYPE_TEXT, "kayitli gorunum"
            field.rect, field.text_fontsize = pymupdf.Rect(150, 88 + 30 * i, 400, 104 + 30 * i), 11
            doc[0].add_widget(field)
        for i, field in enumerate(doc[0].widgets()):
            doc.xref_set_key(field.xref, "V", "<" + ("\ufeff" + values[i]).encode("utf-16-be").hex() + ">")
            if i < 2:
                doc.xref_set_key(field.xref, "AP", "null")
        if need:
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm/NeedAppearances", "true")
    for need, last in ((True, "yeni deger"), (False, "kayitli gorunum")):
        path = drawn(tmp, lambda page: page.insert_text((72, 100), "Taraf:"), finish=lambda doc: finish(doc, need))
        with pdfmotor.Document(path) as doc:
            got, again = texts(doc.page(1)), texts(doc.page(1))
        assert sorted(got) == sorted(["Taraf:", last] + values[:2]) and again == got, (need, got, again)


def form_pdf(tmp, field, listed=True, extra=(), form=""):
    """Tek alanlı form: alanın sözlüğü olduğu gibi yazılır. 7. nesneden sonrası extra'dır. form: AcroForm'a eklenenler."""
    box = "" if "/Rect" in field else "/Rect[200 700 400 722]"
    path = raw_pdf(os.path.join(tmp, "form.pdf"), "BT /F1 11 Tf 72 640 Td (Adres:) Tj ET", HELV,
                   [f"<</Type/Annot/Subtype/Widget/F 4/P 3 0 R/T(a)/DA(/Helv 18 Tf 0 g){box}{field}>>", *extra])
    with open(path, encoding="latin-1") as f:
        text = f.read()
    form = f"/AcroForm<<{form}/Fields[{'6 0 R' if listed else ''}]/DA(/Helv 0 Tf 0 g)/DR<</Font<</Helv 5 0 R>>>>>>"
    text = text.replace("/Type/Catalog", "/Type/Catalog" + form).replace("/Contents 4 0 R", "/Contents 4 0 R/Annots[6 0 R]")
    with open(path, "w", encoding="latin-1") as f:      # kaydıran ekten sonra xref'i PDFium yeniden kurar
        f.write(text)
    return [(t, round(p["size"])) for page in [first_page(path)] for p, t in zip(page.pieces, texts(page)) if t != "Adres:"]


def test_form_field_kinds(tmp):
    """Alan kendi puntosuyla, seçim kutusu görünen adıyla okunur; forma yazılmamış alan ve liste kutusu da okunur."""
    assert form_pdf(tmp, "/FT/Tx/V(DAVA DILEKCESI)") == [("DAVA DILEKCESI", 18)]
    assert [t for t, _ in form_pdf(tmp, "/FT/Tx/V(DAVA)/DA(/Helv . Tf)")] == ["DAVA"]          # bozuk punto
    options = "/Opt[[(06)(Ankara)][(34)(Istanbul)]]"
    assert [t for t, _ in form_pdf(tmp, "/FT/Ch/Ff 131072/V(34)" + options)] == ["Istanbul"]
    assert [t for t, _ in form_pdf(tmp, "/FT/Tx/V(Ankara 2019/7)", listed=False)] == ["Ankara 2019/7"]
    cities = "/Opt[(Ankara)(Istanbul)(Bursa)(Adana)(Konya)(Mersin)]"          # kutuya ikisi sığar, seçili olan altta
    assert [t for t, _ in form_pdf(tmp, "/FT/Ch/Rect[200 640 400 680]/V(Konya)" + cities)] == ["Ankara", "Istanbul", "Konya"]


def test_undrawn_fields_keep_turkish_letters(tmp):
    """Forma yazılmamış alan için sayfayı PDFium çizince öbür alanların "ğ", "ı", "İ" harfleri de düşmemeli."""
    def finish(doc):
        page = doc[0]
        for n, (kind, value) in enumerate(((pymupdf.PDF_WIDGET_TYPE_TEXT, "Iğdır Asliye Hukuk"),
                                           (pymupdf.PDF_WIDGET_TYPE_TEXT, "Yetim İğne Işık"),
                                           (pymupdf.PDF_WIDGET_TYPE_LISTBOX, "İzmir"))):
            w = pymupdf.Widget()
            w.field_type, w.field_name, w.field_value = kind, f"alan{n}", value
            w.rect = pymupdf.Rect(150, 200 + 60 * n, 400, 230 + 60 * n)
            w.choice_values = ["İzmir", "Iğdır"] if n == 2 else None
            page.add_widget(w)
        fields = [w.xref for w in page.widgets()]
        for xref in fields:
            doc.xref_set_key(xref, "AP", "null")
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm/Fields", f"[{fields[0]} 0 R {fields[2]} 0 R]")
    path = drawn(tmp, lambda page: page.insert_text((72, 100), "Taraf:"), finish=finish)
    with pdfmotor.Document(path) as doc:
        got, again = texts(doc.page(1)), texts(doc.page(1))
    assert sorted(got) == sorted(["Taraf:", "Iğdır Asliye Hukuk", "Yetim İğne Işık", "İzmir", "Iğdır"]) and again == got, (got, again)


def test_unlisted_field_does_not_spoil_its_neighbours(tmp):
    """Sayfada forma yazılmamış alan varken de serbest notun ve düğmenin "ı", "ş", "İ" harfleri okunur; seçim kutusunun
    kodu değil adı yazılır."""
    note = "/Subtype/FreeText/Contents<" + "\ufeffKarşı oy: Üye İ. Şahin".encode("utf-16-be").hex() + ">"
    shape = "/Type/XObject/Subtype/Form/BBox[0 0 200 22]/Resources<</Font<</Helv 12 0 R>>>>"      # Helv formda "ı"sızdır
    fields = [note, "/Subtype/Widget/FT/Tx/T(a)/V(Ankara)",
              "/Subtype/Widget/FT/Btn/Ff 65536/T(b)/MK<</CA<FEFF00590061007A006401310072>>>/AP<</N 10 0 R>>",
              "/Subtype/Widget/FT/Ch/Ff 131072/T(c)/V(34)/Opt[[(06)(Bursa)][(34)(Istanbul)]]/AP<</N 11 0 R>>"]
    for need in ("", "/NeedAppearances true"):
        path = written(os.path.join(tmp, "komsu.pdf"), [
            f"<</Type/Catalog/Pages 2 0 R/AcroForm<</Fields[]{need}/DA(/Helv 0 Tf 0 g)/DR<</Font<</Helv 5 0 R>>>>>>>>",
            "<</Type/Pages/Kids[3 0 R]/Count 1>>",
            "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Annots[6 0 R 7 0 R 8 0 R 9 0 R]"
            "/Resources<</Font<</F1 5 0 R>>>>>>",
            flow("BT /F1 11 Tf 72 700 Td (Govde) Tj ET"), HELV,
            *(f"<</Type/Annot/F 4/P 3 0 R/DA(/Helv 11 Tf 0 g)/Rect[200 {600 - 50 * i} 400 {622 - 50 * i}]{field}>>"
              for i, field in enumerate(fields)),
            flow("BT /Helv 11 Tf 2 6 Td (Yazd\xfdr) Tj ET", shape), flow("BT /Helv 11 Tf 2 6 Td (Istanbul) Tj ET", shape),
            TURKISH % "Helvetica"])
        want = sorted(["Govde", "Karşı oy: Üye İ. Şahin", "Ankara", "Yazdır", "Istanbul"])
        for order in ((1,), (1, 1)):
            assert sorted(all_texts(path, order)[1]) == want, (need, order, all_texts(path, order))


def test_form_value_is_written_once_and_only_if_visible(tmp):
    """Görünümü iç içe nesneyle çizilen değer iki kez yazılmaz; sıfır boyutlu alan sayfada görünmez, okunmaz."""
    def shape(content, resources):
        return (f"<</Type/XObject/Subtype/Form/BBox[0 0 200 22]/Resources<<{resources}>>/Length {len(content)}>>\n"
                f"stream\n{content}\nendstream")
    nested = [shape("q /Fm0 Do Q", "/XObject<</Fm0 8 0 R>>"),
              shape("BT /Helv 11 Tf 2 6 Td (Ankara Asliye) Tj ET", "/Font<</Helv 5 0 R>>")]
    assert form_pdf(tmp, "/FT/Tx/V(Ankara Asliye)/AP<</N 7 0 R>>", extra=nested) == [("Ankara Asliye", 11)]
    assert form_pdf(tmp, "/FT/Tx/V(gizli kod 991)/Rect[300 500 300 500]") == []


def test_stale_or_unseen_form_appearance(tmp):
    """Ekranda gösterilmeyen alanın ve boşaltılmış alanın dosyada kalmış eski görünümü okunmaz."""
    old = ["<</Type/XObject/Subtype/Form/BBox[0 0 200 22]/Resources<</Font<</Helv 5 0 R>>>>/Length 35>>\n"
           "stream\nBT /Helv 11 Tf 2 6 Td (ESKI) Tj ET  \nendstream"]
    field = "/FT/Tx/V(%s)/AP<</N 7 0 R>>"
    assert form_pdf(tmp, field % "ESKI", extra=old) == [("ESKI", 11)]
    for flags in (2, 32, 36):           # gizli, ekranda gösterme, ekranda gösterme + yazdır
        assert form_pdf(tmp, field % "ESKI" + f"/F {flags}", extra=old) == [], flags
    stale = "/NeedAppearances true"
    assert form_pdf(tmp, field % "", extra=old, form=stale) == []
    assert [t for t, _ in form_pdf(tmp, field % "YENI", extra=old, form=stale)] == ["YENI"]
    # forma yazılmamış alanın türünü PDFium bilmez; değeri yine de eski görünümün yerine geçer
    empty = [flow("/Tx BMC EMC", "/Type/XObject/Subtype/Form/BBox[0 0 200 22]")]
    for shape in (old, empty):
        assert [t for t, _ in form_pdf(tmp, field % "YENI", listed=False, extra=shape, form=stale)] == ["YENI"], shape
    assert "YENI" not in str(form_pdf(tmp, field % "YENI" + "/Ff 8192", listed=False, extra=old, form=stale))    # parola


TURKISH = ("<</Type/Font/Subtype/Type1/BaseFont/%s/Encoding<</Type/Encoding/BaseEncoding/WinAnsiEncoding/Differences"
           "[208/Gbreve 221/Idotaccent/Scedilla 240/gbreve 253/dotlessi/scedilla]>>>>")


def noted_pages(path, notes, tree="", page="/Resources<</Font<</F1 3 0 R>>>>", contents=None, fonts=("Helvetica",), kids=None,
                extra=()):
    """Her sayfasında bir not olan belge. notes: not sözlükleri; tree ve page: sayfa ağacına ve sayfalara yazılanlar;
    contents: sayfaların ortak kullandığı içerik nesnesi. 3. nesne yazı tipi, 4. notların görünümü, 5. onun içeriğidir."""
    first, n = 6 + len(fonts), len(notes)
    text = "BT /F1 11 Tf 72 700 Td (Davac\xfd vekili %s say\xfdl\xfd karar\xfdn bozulmas\xfdn\xfd istemi\xfetir.) Tj ET"
    objects = ["<</Type/Catalog/Pages 2 0 R>>",
               f"<</Type/Pages/Count {n}/MediaBox[0 0 595 842]{tree}/Kids[" + (kids or " ".join(
                   f"{first + 3 * i} 0 R" for i in range(n))) + "]>>",
               TURKISH % fonts[0], flow("BT /F1 11 Tf 2 6 Td (Damga) Tj ET",
                                          "/Type/XObject/Subtype/Form/BBox[0 0 200 22]/Resources<</Font<</F1 3 0 R>>>>"),
               contents or "null", *(TURKISH % name for name in fonts)]
    for i, note in enumerate(notes):
        at = first + 3 * i
        own = page.replace("3 0 R", f"{6 + i % len(fonts)} 0 R") if len(fonts) > 1 else page
        objects += [f"<</Type/Page/Parent 2 0 R{own}/Contents {5 if contents else at + 1} 0 R/Annots[{at + 2} 0 R]>>",
                    flow(text % (i + 1)), f"<</Type/Annot/F 4/Rect[72 400 272 422]{note}>>"]
    return written(path, [*objects, *extra])


def all_texts(path, order=None):
    """Sayfa numarası -> metinleri; sayfalar order sırasıyla okunur."""
    with pdfmotor.Document(path) as doc:
        return {n: texts(doc.page(n)) for n in order or range(1, len(doc) + 1)}


STAMP = "/Subtype/Stamp/AP<</N 4 0 R>>"


def test_notes_do_not_disturb_inherited_resources(tmp):
    """Yazı tipleri sayfa ağacında yazılıysa sayfaya damga katılınca sayfanın kendi "ı", "ş" harfleri bozulmaz."""
    path = os.path.join(tmp, "miras.pdf")
    noted_pages(path, [STAMP] * 2, tree="/Resources<</Font<</F1 3 0 R>>>>", page="")
    for order in (None, (2, 1, 2)):
        got = all_texts(path, order)
        assert got == {n: [f"Davacı vekili {n} sayılı kararın bozulmasını istemiştir.", "Damga"] for n in (1, 2)}, got


def test_notes_keep_the_font_names(tmp):
    """Damgalı sayfalar tek tek kopyalanıp kapatılır; kapanan sayfanın yazı tipi sonrakine karışmaz."""
    fonts, path = ("Helvetica", "Times-Bold", "Courier"), os.path.join(tmp, "tipler.pdf")
    noted_pages(path, [STAMP] * 24, fonts=fonts)
    with pdfmotor.Document(path) as doc:
        got = [doc.page(n).pieces[0]["spans"][0]["font"] for n in range(1, 25)]
    assert got == [fonts[i % 3] for i in range(24)], got


def test_notes_stay_on_their_own_page(tmp):
    """Sayfalar aynı içerik dizisini paylaşsa ya da aynı sayfa iki kez geçse de alanın değeri yalnız kendi sayfasına girer."""
    path, body = os.path.join(tmp, "ortak.pdf"), "Davacı vekili 1 sayılı kararın bozulmasını istemiştir."
    names = [f"/Subtype/FreeText/DA(/Helv 11 Tf)/Contents(Taraf {n})" for n in (1, 2, 3)]
    first = 7
    for notes, own in ((names, ["Taraf 1", "Taraf 2", "Taraf 3"]), ([STAMP] * 3, ["Damga"] * 3)):
        noted_pages(path, notes, contents=f"[{first + 1} 0 R]")
        for order in ((1, 2, 3), (3, 2, 1, 3)):
            got = all_texts(path, order)
            assert got == {n: [body, own[n - 1]] for n in (1, 2, 3)}, (order, got)
    noted_pages(path, names[:2], kids="7 0 R 7 0 R")
    assert all_texts(path) == {1: [body, "Taraf 1"], 2: [body, "Taraf 1"]}, all_texts(path)


def test_drawn_notes_are_read_whatever_their_kind(tmp):
    """Ekranda çizilen her notun yazısı okunur; görünümü kaydedilmemiş serbest notunki de. Açılır pencere ve gizli not okunmaz."""
    path, shape = os.path.join(tmp, "notlar.pdf"), "/AP<</N 4 0 R>>"
    kinds = {"Watermark": "Damga", "Line": "Damga", "Square": "Damga", "Redact": "Damga", "Popup": None}
    noted_pages(path, [f"/Subtype/{kind}{shape}" for kind in kinds])
    got = all_texts(path)
    assert [page[1:] for page in got.values()] == [[t] if t else [] for t in kinds.values()], got
    free = "/Subtype/FreeText/DA(/Helv 11 Tf)/Contents<" + "\ufeffKarşı oy yazısı, İstanbul".encode("utf-16-be").hex() + ">"
    blank = flow("0 0 200 22 re S", "/Type/XObject/Subtype/Form/BBox[0 0 200 22]")       # yalnız çerçeve çizen görünüm
    noted_pages(path, [free, free + "/F 2", free + shape, free + "/AP<</N 19 0 R>>"], extra=[blank])
    got = all_texts(path)
    assert [page[1:] for page in got.values()] == [["Karşı oy yazısı, İstanbul"], [], ["Damga"], []], got


def test_invisible_flag_hides_only_unknown_notes(tmp):
    """Invisible işareti (1) yalnız tanınmayan not türlerini gizler; damga ekranda görünür, okunur."""
    path = os.path.join(tmp, "isaret.pdf")
    noted_pages(path, [STAMP + f"/F {flags}" for flags in (4, 1, 5, 3, 33)] + ["/Subtype/Ozel/AP<</N 4 0 R>>/F 5"])
    got = all_texts(path)
    assert [page[1:] for page in got.values()] == [["Damga"], ["Damga"], ["Damga"], [], [], []], got


def test_reference_to_a_deleted_object(tmp):
    """İçerik ya da not dizisinde silinmiş nesneye başvuru kalmış sayfanın ne gövdesi ne öbür notları kaybolur."""
    path, body = os.path.join(tmp, "kopuk.pdf"), "Davacı vekili 1 sayılı kararın bozulmasını istemiştir."
    for old, new in (("/Annots[9 0 R]", "/Annots[99 0 R 9 0 R 98 0 R]"), ("/Contents 8 0 R", "/Contents[8 0 R 99 0 R]")):
        for tree, page in (("", "/Resources<</Font<</F1 3 0 R>>>>"), ("/Resources<</Font<</F1 3 0 R>>>>", "")):
            noted_pages(path, [STAMP], tree=tree, page=page)
            with open(path, encoding="latin-1") as f:
                text = f.read()
            assert old in text
            with open(path, "w", encoding="latin-1") as f:
                f.write(text.replace(old, new))
            for order in ((1,), (1, 1)):
                assert all_texts(path, order) == {1: [body, "Damga"]}, (new, tree, all_texts(path, order))


def test_space_at_line_end(tmp):
    """Satır sonundaki boşluk (Word'de paragrafın sürdüğünü gösterir) korunur; olmayan boşluk eklenmez."""
    content = "BT /F1 11 Tf 72 700 Td (satir suruyor ) Tj 0 -14 Td (satir bitti.) Tj 0 -14 Td (yeni satir) Tj ET"
    got = texts(first_page(raw_pdf(os.path.join(tmp, "bosluk.pdf"), content, HELV)))
    assert got == ["satir suruyor ", "satir bitti.", "yeni satir"], got


def test_hyphens(tmp):
    """Satır sonu tiresi tire, yumuşak tire (U+00AD) yumuşak tire olarak kalır."""
    def draw(page):
        writer, font = pymupdf.TextWriter(page.rect), pymupdf.Font("helv")
        for i, text in enumerate(("bilgi-", "belge yönet\xad", "mel iki-üç")):
            writer.append((72, 100 + 14 * i), text, font=font, fontsize=11)
        writer.write_text(page)
    got = texts(first_page(drawn(tmp, draw)))
    assert got[0] == "bilgi-" and got[1] == "belge yönet\xad" and got[2] == "mel iki-üç", got


def test_style_names():
    """Kalın ve italik, yazı tipinin adından okunur."""
    bold = ["Arial-BoldMT", "Roboto-Black", "TimesNewRomanPS-BoldItalicMT", "CMBX12", "Calibri,Bold", "SFBX1095"]
    plain = ["ArialMT", "TimesNewRomanPSMT", "CMR10", "Garamond", "Cambria", "MediumSerifau"]
    assert all(pdfmotor.BOLD_NAME.search(n) for n in bold), [n for n in bold if not pdfmotor.BOLD_NAME.search(n)]
    assert not any(pdfmotor.BOLD_NAME.search(n) for n in plain), [n for n in plain if pdfmotor.BOLD_NAME.search(n)]
    assert all(pdfmotor.ITAL_NAME.search(n) for n in ("Arial-ItalicMT", "Helvetica-Oblique", "Yazi-Eğik"))


def test_styles_and_gaps(tmp):
    """Kalın bölüm ayrı span olur; geniş boşluk yeni parça başlatır."""
    def draw(page):
        page.insert_text((72, 100), "duz ")
        page.insert_text((72 + pymupdf.get_text_length("duz ", fontsize=11), 100), "kalin", fontname="hebo")
        page.insert_text((300, 100), "uzakta")
    page = first_page(drawn(tmp, draw))
    assert texts(page) == ["duz kalin", "uzakta"], texts(page)
    assert [s["bold"] for s in page.pieces[0]["spans"]] == [False, True]


def test_rotation(tmp):
    """Döndürülmüş sayfa göründüğü gibi okunur; yatay sayfadaki dikey yazı ayrı tutulur."""
    def draw(page):
        page.insert_text((72, 100), "ilk satir")
        page.insert_text((72, 120), "ikinci satir")
        page.insert_text((30, 400), "dikey not", rotate=90)
    page = first_page(drawn(tmp, draw))
    assert texts(page) == ["ilk satir", "ikinci satir"] and page.rotated == ["dikey not"], (texts(page), page.rotated)
    page = first_page(drawn(tmp, draw, finish=lambda doc: doc[0].set_rotation(90)))
    assert (page.width, page.height) == (842, 595) and "dikey not" in "".join(texts(page)), texts(page)


def test_cropped_page(tmp):
    """Kesim alanının dışındaki yazı alınmaz; kesim alanı sayfa ağacından miras kalsa da."""
    def draw(page):
        page.insert_text((72, 20), "kesilecek")
        page.insert_text((72, 100), "kalacak")
    path = drawn(tmp, draw, finish=lambda doc: doc[0].set_cropbox(pymupdf.Rect(20, 40, 575, 800)))
    page = first_page(path)
    assert texts(page) == ["kalacak"] and round(page.height) == 760, (texts(page), page.height)
    copy = os.path.join(tmp, "kopya.pdf")
    with pdfmotor.Document(path) as doc:
        assert doc.save_visible(copy)
    assert tuple(pymupdf.open(copy)[0].mediabox)[2:] == (575, 802)
    with pdfmotor.Document(drawn(tmp, draw)) as doc:
        assert not doc.save_visible(os.path.join(tmp, "gereksiz.pdf"))


def test_visible_copy_protects_the_source(tmp):
    """Kopyayı kaynağın üstüne yazmak bağlantı veya açık dosya üzerinden de mümkün değildir."""
    def draw(page):
        page.insert_text((72, 100), f"sayfa {page.number}")
        page.set_cropbox(pymupdf.Rect(20, 40, 575, 800))
    source = pathlib.Path(drawn(tmp, draw, pages=3))
    original = source.read_bytes()
    hard, link = source.with_name("ayni.pdf"), source.with_name("bag.pdf")
    hard.hardlink_to(source)
    targets = [str(source), source, os.path.join(tmp, ".", source.name), hard]
    try:
        link.symlink_to(source)
    except OSError:
        if os.name != "nt":      # Windows'ta simgesel bağlantı kurmak özel izin gerektirebilir
            raise
    else:
        targets.append(link)
    with source.open("r+b") as stream, pdfmotor.Document(source) as doc:
        for target in [*targets, stream]:
            try:
                raise AssertionError(doc.save_visible(target))
            except ValueError as exc:
                assert "kaynak" in str(exc), exc
            assert source.read_bytes() == original, target
        copy, buffer = source.with_name("kopya.pdf"), io.BytesIO()
        copy.write_bytes(b"x" * 10000)
        assert doc.save_visible(copy) and doc.save_visible(buffer)
        assert not buffer.closed and source.read_bytes() == original
        for data in (copy.read_bytes(), buffer.getvalue()):
            assert data.rstrip().endswith(b"%%EOF")
            with pymupdf.open(stream=data, filetype="pdf") as saved:
                assert [p.get_text().strip() for p in saved] == ["sayfa 0", "sayfa 1", "sayfa 2"]


def test_visible_copy_of_an_inherited_box(tmp):
    """Kutular sayfa ağacında yazılıysa ve kesim alanı Letter'sa (PDFium'un varsayılanı) da görünen kopya çıkarılır."""
    def inherit(doc):
        page = doc[0]
        tree = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
        for key, box in (("MediaBox", "[0 0 720 920]"), ("CropBox", "[0 0 612 792]")):
            doc.xref_set_key(tree, key, box)
        doc.update_object(page.xref, re.sub(r"/(MediaBox|CropBox) ?\[[^]]*\]", "", doc.xref_object(page.xref)))
    copy = os.path.join(tmp, "kopya.pdf")
    with pdfmotor.Document(drawn(tmp, lambda page: page.insert_text((72, 20), "kesilecek"), finish=inherit)) as doc:
        assert doc.save_visible(copy)
    assert tuple(pymupdf.open(copy)[0].mediabox) == (0, 0, 612, 792), pymupdf.open(copy)[0].mediabox


def test_unresolved_box_is_left_alone(tmp):
    """PDFium'un sayfa ağacında bulamadığı kutu Letter sayılır; kopya buna göre kesilirse üst satırların kaybı görünmez olurdu."""
    copy = os.path.join(tmp, "kopya.pdf")
    for page in ("/Parent 2 0 R", "/Parent 2 0 R/MediaBox null", "", "/Parent 2 0 R/MediaBox null/CropBox[0 0 595 842]"):
        path = written(os.path.join(tmp, "kutu.pdf"), [
            "<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1/MediaBox[0 0 595 842]>>",
            f"<</Type/Page{page}/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            flow("BT /F1 11 Tf 72 812 Td (ust satir) Tj 0 -112 Td (govde) Tj ET"), HELV])
        with pdfmotor.Document(path) as doc:
            assert not doc.save_visible(copy) and not os.path.exists(copy), page


def test_visible_copy_skips_a_page_that_cannot_be_copied(tmp):
    """Sayfa listesindeki bir girdi sayfa değilse görünen kopya çökmez, öbür sayfalardan çıkarılır."""
    copy = os.path.join(tmp, "kopya.pdf")
    path = written(os.path.join(tmp, "girdi.pdf"), [
        "<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[4 0 R 3 0 R]/Count 2/MediaBox[0 0 595 842]>>",
        "<</Type/Page/Parent 2 0 R/CropBox[0 0 595 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        flow("BT /F1 11 Tf 72 700 Td (govde) Tj ET"), HELV])
    with pdfmotor.Document(path) as doc:
        assert doc.save_visible(copy) and texts(doc.page(2)) == ["govde"]


def test_visible_copy_of_an_encrypted_document(tmp):
    """Parolasız açılan şifreli belgenin görünen kopyası da okunur."""
    doc = pymupdf.open()
    for n in range(3):
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 100), f"sayfa {n} metni")
        page.set_cropbox(pymupdf.Rect(30, 40, 565, 802))
    path, copy = os.path.join(tmp, "sifreli.pdf"), os.path.join(tmp, "kopya.pdf")
    doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="sahip", user_pw="")
    with pdfmotor.Document(path) as doc:
        assert doc.save_visible(copy)
    assert "Encrypt" not in pathlib.Path(copy).read_bytes().decode("latin-1")
    assert all_texts(copy) == {n + 1: [f"sayfa {n} metni"] for n in range(3)}, all_texts(copy)


def test_grids(tmp):
    """Çizgili tablo sayılır; tek çerçeve ya da altı çizili başlık tablo değildir."""
    def table(page):
        for i in range(5):
            page.draw_line((72, 100 + 20 * i), (400, 100 + 20 * i))
            page.draw_line((72 + 82 * i, 100), (72 + 82 * i, 180))
    def frame(page):
        page.draw_rect(pymupdf.Rect(60, 60, 500, 700))
        page.draw_line((72, 90), (300, 90))
    path = drawn(tmp, table)
    with pdfmotor.Document(path) as doc:
        default = doc.page(1)
        assert default.grid_boxes == default.grid_bounds == default.merged_grids == []
        page, = doc.pages(grids=True)
        assert page.grid_bounds == [(72, 100, 400, 180)]
        assert page.grids == 1 and page.grid_boxes == [([72, 154, 236, 318, 400], [100, 120, 140, 160, 180])]
        assert not page.merged_grids
    assert first_page(drawn(tmp, frame), grids=True).grids == 0


def test_horizontal_rules(tmp):
    """Yalnız görünür, düz, kesim alanının içindeki çizgiler adaydır."""
    def rules(page):
        page.draw_line((200, 120), (60, 120))
        page.draw_line((60, 130), (200, 130), color=(1, 1, 1))
        page.draw_line((60, 140), (200, 140), stroke_opacity=0)
        page.draw_line((60, 150), (200, 150), dashes="[3 2] 0")
        page.draw_line((-20, 160), (200, 160))
        page.draw_line((60, 170), (60, 270))
    path = drawn(tmp, rules)
    with pdfmotor.Document(path) as doc:
        assert not doc.page(1).horizontal_rules
        page = doc.page(1, grids=True)
        assert page.horizontal_rules == [(120, 60, 200)] and not page.grids, page.horizontal_rules


def test_table_gaps_opt_in(tmp):
    """Geniş aralıklar istek üzerine işaretlenir, normal metin ve konumlar değişmez."""
    path = raw_pdf(os.path.join(tmp, "ara.pdf"),
                   "60 100 m 260 100 l S 60 120 m 260 120 l S 60 140 m 260 140 l S "
                   "BT /F1 10 Tf 75 110 Td [(12) -650 (34) -650 (56)] TJ ET",
                   "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    with pdfmotor.Document(path) as doc:
        ordinary = doc.page(1, grids=True)
        marked, = doc.pages(grids=True, table_gaps=True)
        assert not any("gaps" in piece for piece in doc.page(1, table_gaps=True).pieces)
    assert not any("gaps" in piece for piece in ordinary.pieces)
    assert [{k: v for k, v in p.items() if k != "gaps"} for p in marked.pieces] == ordinary.pieces
    assert len(marked.pieces) == 1 and len(marked.pieces[0]["gaps"]) == 2, marked.pieces
    for index, offset, left, right in marked.pieces[0]["gaps"]:
        assert index == 0 and offset >= 2 and 5.5 < right - left < 8


def test_grids_outside_the_crop(tmp):
    """Kesim alanının dışında kalan tablo sayılmaz; kenarında kesilen tablonun görünen bölümü sayılır."""
    def table(page):
        for i in range(5):
            page.draw_line((72, 100 + 20 * i), (400, 100 + 20 * i))
            page.draw_line((72 + 82 * i, 100), (72 + 82 * i, 180))
    for top, count in ((300, 0), (130, 1), (90, 1)):
        path = drawn(tmp, table, finish=lambda doc: doc[0].set_cropbox(pymupdf.Rect(0, top, 595, 842)))
        page = first_page(path, grids=True)
        assert page.grids == count, top
        assert page.grid_boxes == ([([72, 154, 236, 318, 400], [10, 30, 50, 70, 90])] if top == 90 else []), top
        assert not page.merged_grids


def test_grid_cell_edges(tmp):
    """Hücreler ayrı kutularla çizilmişse ortak kenar bir kez alınır. Görünmez çizgiler sınır sayılmaz."""
    def cells(p, **style):
        for x in (100, 150):
            for y in (100, 140):
                p.draw_rect(pymupdf.Rect(x, y, x + 50, y + 40), **style)
    path = drawn(tmp, cells, finish=lambda doc: doc[0].set_rotation(90))
    page = first_page(path, grids=True)
    assert page.grid_boxes == [([662, 702, 742], [100, 150, 200])], page.grid_boxes
    for style in ({"color": None, "fill": (0.9, 0.9, 0.9)}, {"stroke_opacity": 0}):
        page = first_page(drawn(tmp, lambda p: cells(p, **style)), grids=True)
        assert page.grids == 1 and not page.grid_boxes and not page.merged_grids


def test_incomplete_grids(tmp):
    """Birleşim ancak çizgi hücre sınırında bittiğinde alınır. grid_boxes yalnız tam ızgaralara ayrılır."""
    def table(p):
        p.draw_rect(pymupdf.Rect(100, 100, 300, 300))
        p.draw_line((100, 200), (300, 200))
        for start, end in segments:
            p.draw_line((200, start), (200, end))
    for segments in (((100, 200),), ((100, 180), (220, 300)), ((90, 300),)):
        page = first_page(drawn(tmp, table), grids=True)
        assert page.grids == 1 and not page.grid_boxes, segments
        assert page.grid_bounds == [(100, min(start for start, _ in segments), 300, 300)]
        expected = [([100, 200, 300], [100, 200, 300], {(1, 0): (1, 2)})] if segments == ((100, 200),) else []
        assert page.merged_grids == expected, (segments, page.merged_grids)


def test_merged_cells_mixed(tmp):
    """Satır ve sütun birleşimleri ayrı ayrı kaydedilir. Kesintili iç çizgide iki parça da kullanılır."""
    def table(p):
        p.draw_rect(pymupdf.Rect(100, 100, 400, 300))
        for y in (150, 200, 250):
            p.draw_line((200 if y == 200 else 100, y), (400, y))
        p.draw_line((200, 150), (200, 300))
        p.draw_line((300, 100), (300, 200))
        p.draw_line((300, 250), (300, 300))
    path = drawn(tmp, table)
    page = first_page(path, grids=True)
    assert page.grids == 1 and page.grid_boxes == []
    spans = {(0, 0): (1, 2), (1, 0): (2, 1), (2, 1): (1, 2)}
    assert page.merged_grids == [([100, 200, 300, 400], [100, 150, 200, 250, 300], spans)], page.merged_grids
    cropped = drawn(tmp, table, finish=lambda doc: doc[0].set_cropbox(pymupdf.Rect(0, 110, 595, 842)))
    page = first_page(cropped, grids=True)
    assert page.grids == 1 and not page.merged_grids and not page.grid_boxes


def test_merged_segmented_edges(tmp):
    """Üç parçalı dış kenarın ortası hiçbir dik çizgiye değmez. Yatay ve dikey biçimleri dene."""
    def table(p):
        for y in (100, 150, 200):
            for x in (100, 200, 300):
                p.draw_line((x, y), (x + 100, y))
        for x in (100, 200, 300, 400):
            p.draw_line((x, 150 if x in (200, 300) else 100), (x, 200))
    page = first_page(drawn(tmp, table), grids=True)
    assert page.merged_grids == [([100, 200, 300, 400], [100, 150, 200], {(0, 0): (1, 3)})], page.merged_grids
    rotated = drawn(tmp, table, finish=lambda doc: doc[0].set_rotation(90))
    page = first_page(rotated, grids=True)
    assert page.merged_grids == [([642, 692, 742], [100, 200, 300, 400], {(0, 1): (3, 1)})], page.merged_grids


def test_merged_rectangles(tmp):
    """Ayrı çizilen kutuların ortak kenarlarını birleştir. Dönüşte sol üst konum da yön değiştirir."""
    def table(p):
        p.draw_rect(pymupdf.Rect(100, 100, 300, 200))
        for x, y in ((300, 100), (300, 150), (100, 200), (200, 200), (300, 200)):
            p.draw_rect(pymupdf.Rect(x, y, x + 100, y + 50))
    page = first_page(drawn(tmp, table), grids=True)
    assert page.merged_grids == [([100, 200, 300, 400], [100, 150, 200, 250], {(0, 0): (2, 2)})], page.merged_grids
    rotated = drawn(tmp, table, finish=lambda doc: doc[0].set_rotation(90))
    page = first_page(rotated, grids=True)
    assert page.merged_grids == [([592, 642, 692, 742], [100, 200, 300, 400], {(0, 1): (2, 2)})], page.merged_grids


def test_merged_grids_in_order(tmp):
    """Ayrı tabloların birleşimleri, nesnelerin yazılma sırasından bağımsızdır."""
    def tables(p):
        for x, y in ((110, 400), (320, 100), (100, 100), (320, 400)):
            p.draw_rect(pymupdf.Rect(x, y, x + 200, y + 100))
            p.draw_line((x, y + 50), (x + 200, y + 50))
            p.draw_line((x + 100, y if (x, y) == (320, 400) else y + 50), (x + 100, y + 100))
    page = first_page(drawn(tmp, tables), grids=True)
    assert page.grids == 4 and page.grid_boxes == [([320, 420, 520], [400, 450, 500])], page.grid_boxes
    assert [(xs[0], ys[0]) for xs, ys, _ in page.merged_grids] == [(100, 100), (320, 100), (110, 400)]


def test_merged_grids_ambiguous(tmp):
    """Eksik çerçeve, L biçimi, kesik çizgi veya görünmez çizgi birleşim sayılmaz."""
    def table(p):
        p.draw_line((100, 100), (300 if issue != "open" else 200, 100))
        p.draw_line((100, 300), (300, 300))
        for x in (100, 300):
            p.draw_line((x, 100), (x, 300))
        p.draw_line((200 if issue == "L" else 100, 200), (300, 200))
        p.draw_line((200, 200), (200, 300))
        if issue == "partial":
            p.draw_line((200, 120), (200, 180))
        elif issue == "short":
            p.draw_line((200, 100), (200, 106))
        elif issue == "dashed":
            p.draw_line((200, 100), (200, 200), dashes="[3 3] 0")
        elif issue == "invisible":
            p.draw_line((200, 100), (200, 200), stroke_opacity=0)
        elif issue == "white":
            p.draw_line((200, 100), (200, 200), color=(1, 1, 1))
    for issue in ("open", "L", "partial", "short", "dashed", "invisible", "white"):
        page = first_page(drawn(tmp, table), grids=True)
        assert page.grids == 1 and not page.grid_boxes and not page.merged_grids, (issue, page.merged_grids)


def test_grid_missing_axis(tmp):
    """Üç sütunu ikiye veya üç satırı ikiye indirmek yerine belirsiz sınırı bildir."""
    def table(p):
        p.draw_rect(pymupdf.Rect(100, 100, 400, 400))
        p.draw_line((100, 200), (400, 200))
        p.draw_line((200, 100), (200, 400))
        p.draw_line((300, 100), (300, 400), **(style if vertical else {}))
        p.draw_line((100, 300), (400, 300), **({} if vertical else style))
    for vertical in (False, True):
        for style in ({"dashes": "[3 3] 0"}, {"stroke_opacity": 0}, {"color": (1, 1, 1)}):
            page = first_page(drawn(tmp, table), grids=True)
            assert page.grids == 1 and not page.grid_boxes and not page.merged_grids, (vertical, style)


def test_nested_merged_grid(tmp):
    """Birleşik hücreye çizilmiş ikinci tablo iki bağımsız tablo gibi sunulmaz."""
    def tables(p):
        p.draw_rect(pymupdf.Rect(100, 100, 300, 300))
        p.draw_line((100, 200), (300, 200))
        p.draw_line((200, 200), (200, 300))
        p.draw_rect(pymupdf.Rect(130, 120, 270, 180))
        p.draw_line((130, 150), (270, 150))
        p.draw_line((200, 120), (200, 180))
    page = first_page(drawn(tmp, tables), grids=True)
    assert page.grids == 2 and not page.grid_boxes and not page.merged_grids


def test_nested_grids(tmp):
    """İç içe iki ızgaraya ayrı ayrı metin atanamaz. Sayfadaki bağımsız üçüncü tablonun sınırları korunur."""
    def draw(p):
        for left, top, size in ((100, 100, 120), (120, 120, 30), (100, 500, 120)):
            p.draw_rect(pymupdf.Rect(left, top, left + size * 2, top + size * 2))
            p.draw_line((left + size, top), (left + size, top + size * 2))
            p.draw_line((left, top + size), (left + size * 2, top + size))
    page = first_page(drawn(tmp, draw), grids=True)
    assert page.grids == 3 and page.grid_boxes == [([100, 220, 340], [500, 620, 740])], page.grid_boxes


def test_names_are_unique():
    """Aynı adlı iki testten yalnız sonuncusu koşar."""
    import ast, collections, glob
    for path in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_*.py")):
        with open(path, encoding="utf-8") as f:
            names = collections.Counter(node.name for node in ast.parse(f.read()).body if isinstance(node, ast.FunctionDef))
        assert not [n for n, count in names.items() if count > 1], (path, names.most_common(3))


def test_bad_files(tmp):
    """Bozuk dosya PdfError verir; sonu eksik dosya işaretlenir."""
    path = os.path.join(tmp, "bozuk.pdf")
    with open(path, "wb") as f:
        f.write(b"pdf degil")
    try:
        pdfmotor.Document(path)
        raise AssertionError("hata bekleniyordu")
    except pdfmotor.PdfError as exc:
        assert exc.reason == "broken"
    good = drawn(tmp, lambda page: page.insert_text((72, 100), "metin"))
    with pdfmotor.Document(good) as doc:
        assert not doc.truncated


def test_last_pdf_record(tmp):
    """Satır sonları ve PDF boşlukları geçerlidir. Yarım bir ek kayıt uyarı gerektirir."""
    path = pathlib.Path(drawn(tmp, lambda p: p.insert_text((72, 100), "metin")))
    complete = path.read_bytes().rstrip()
    for suffix, truncated in ((b"", False), (b"\r\n \t\x00\f", False), (b" " * 2046, False), (b"\n7 0 obj\n", True),
                              (b"\nstartxref\n100\n%%EO", True), (b"\n%yorum %%EOF", True)):
        path.write_bytes(complete + suffix)
        with pdfmotor.Document(path) as doc:
            assert doc.truncated == truncated, suffix


# ---- karşılaştırma ------------------------------------------------------------------------------------------

LINES = [f"{n}. satırda anlatılan olay {n * 37 % 101} sayılı dosyada {n * n} lira olarak geçmektedir" for n in range(300)]


def compared(reference, md, dropped=()):
    by_page = {1: list(dropped)}
    return karsilastir.compare([[(1, "\n".join(reference))]], by_page, karsilastir.clean(md))


def test_compare_script_digits():
    for glyphs in ("⁰¹²³⁴⁵⁶⁷⁸⁹", "₀₁₂₃₄₅₆₇₈₉"):
        assert karsilastir.clean(glyphs) == glyphs
        for n, ch in enumerate(glyphs):
            assert compared([f"A{ch}B"], f"A{n}B")["loss"]
    assert compared(["H₂O"], "H2O")["loss"]
    assert compared(["x²"], "x₂")["loss"]
    assert not compared(["ﬁyat 10² oﬃce I\u0307"], "fiyat 10² office İ")["loss"]
    assert karsilastir.clean("10²", "²") == "10"


def test_compare_products_and_bullets():
    for mark in ("∙", "•"):
        for sep in ("", " ", "\t", "\xa0"):
            expr = f"12{sep}{mark}{sep}500"
            assert compared([expr], "12500")["loss"] == 1
            assert not compared([expr], f"12{mark}500")["loss"]
            assert karsilastir.clean(expr, mark) == "12500"
        assert karsilastir.clean(f"12\n{mark} 500") == "12500"
        assert karsilastir.clean(f"{mark} 2{mark}3{mark}4") == f"2{mark}3{mark}4"


def test_compare_finds_exact_place():
    assert not compared(LINES, "\n".join(LINES))["diffs"]
    r = compared(LINES, "\n".join(LINES).replace("150. satırda anlatılan", "150. satırda anlatlan"))
    assert [(d["miss"], d["extra"]) for d in r["diffs"]] == [("ı", "")], r["diffs"]
    r = compared(LINES, "\n".join(LINES[:100] + LINES[250:]))       # 150 satır silinmiş: tek yer, doğru uzunluk
    assert r["loss"] == len(karsilastir.clean("".join(LINES[100:250]))) and len(r["diffs"]) <= 2, r["loss"]


def test_moved_text_is_not_loss():
    """Yeri değişen parça kayıp sayılmaz; rakamı değişen sayı "yer değiştirme" sayılmaz."""
    r = compared(LINES, "\n".join(LINES[:50] + LINES[51:55] + LINES[50:51] + LINES[55:]))
    assert not r["diffs"] and r["moved"], r["diffs"]
    r = compared(LINES + ["borç 1234 liradır"], "\n".join(LINES + ["borç 4321 liradır"]))
    assert r["loss"], r


def test_swapped_values_are_not_moved():
    """Birbirinin yerine geçmiş iki değer yer değiştirme sayılmaz, bağlamıyla bildirilir."""
    for a, b in (("1.500 lira", "2.500 lira"), ("12.450,75 lira", "8.321,10 lira"), ("davacı lehine", "davalı lehine")):
        ref = LINES + [f"birinci kalem {a} hükmedildi", LINES[7], f"ikinci kalem {b} hükmedildi"]
        md = LINES + [f"birinci kalem {b} hükmedildi", LINES[7], f"ikinci kalem {a} hükmedildi"]
        r = compared(ref, "\n".join(md))
        assert len(r["diffs"]) >= 2 and all(d["shown"][0] and d["shown"][1] for d in r["diffs"]), (r["diffs"], r["moved"])


def test_swapped_values_where_one_contains_the_other():
    """"65" ile "765" yer değiştirince fark yalnız "7"dir; yer değiştirmiş metin sayılıp geçilmez."""
    for a, b in (("65", "765"), ("5.000", "15.000"), ("3", "34")):
        ref = LINES + [f"birinci kalem madde {a} uyarınca", LINES[7], f"ikinci kalem madde {b} uyarınca"]
        md = LINES + [f"birinci kalem madde {b} uyarınca", LINES[7], f"ikinci kalem madde {a} uyarınca"]
        r = compared(ref, "\n".join(md))
        assert r["loss"] == 2 * (len(b) - len(a)) and not r["moved"], (r["diffs"], r["moved"])


def test_moved_number_beside_a_number_is_not_an_exchange():
    """Dipnotun sonundaki sayıya bitişen sayfa numarası yer değiştirmiştir; "65" ile "765" gibi bir takas değildir."""
    ref = LINES[:30] + ["Ankara 2024, sy. 312", "41"] + LINES[30:33] + ["Av. M. E. AYKUL"] + LINES[33:60]
    md = LINES[:30] + ["Ankara 2024, sy. 312"] + LINES[30:33] + ["Av. M. E. AYKUL", "41"] + LINES[33:60]
    r = compared(ref, "\n".join(md))
    assert not r["loss"] and [m["text"] for m in r["moved"]] == ["41"], (r["diffs"], r["moved"])


def test_lost_line_end_hyphen_is_seen():
    """Okuma sırası kipi satır sonu tiresini siler; tire Markdown'da da yoksa tireyi koruyan sıradan anlaşılır."""
    raw = LINES[:20] + ["dosyadaki TCK m. 220-", "221 hükümleri ile sonuca varan karar"] + LINES[20:40]
    layout = LINES[:20] + ["dosyadaki TCK m. 220", "221 hükümleri ile sonuca varan karar"] + LINES[20:40]
    orders = [[(1, "\n".join(raw))], [(1, "\n".join(layout))]]
    good = karsilastir.clean("\n".join(raw))
    for dehyph in (False, True):
        assert not karsilastir.compare(orders, {}, good, dehyph=dehyph)["diffs"]
        r = karsilastir.compare(orders, {}, good.replace("220-221", "220221"), dehyph=dehyph)
        assert [(d["miss"], d["extra"]) for d in r["diffs"]] == [("-", "")] and r["loss"] == 1, r["diffs"]


def test_hyphen_dropped_inside_a_raw_line():
    """Aralığı açılmış satırı okuma sırası kipi böler ve tiresini siler; tire doğru çıktıda fark değildir, silinirse farktır."""
    head = "Karar başlığı sonradan yazılmış"
    raw = [(1, "\n".join(LINES[:20] + ["bakınız https://eur- lex.europa.eu/legal içeriği"] + LINES[20:40] + [head]))]
    layout = [(1, "\n".join([head] + LINES[:20] + ["bakınız https://eur", "lex.europa.eu/legal içeriği"] + LINES[20:40]))]
    good = karsilastir.clean("\n".join([head] + LINES[:20] + ["bakınız https://eur-lex.europa.eu/legal içeriği"] + LINES[20:40]))
    r = karsilastir.compare([raw, layout], {}, good)
    assert not r["diffs"] and not r["moved"] and r["hyphens"] == 1, r
    r = karsilastir.compare([raw, layout], {}, good.replace("eur-lex", "eurlex"))
    assert [(d["miss"], d["extra"]) for d in r["diffs"]] == [("-", "")], r["diffs"]


def test_lost_hyphen_of_repeated_text():
    """Aynı kalıp başka sayfada tiresiyle geçse de, tire belgenin ilk ya da son sözünde olsa da kaybı görünür."""
    def orders(*pages):
        raw = [(n, "\n".join(lines)) for n, lines in enumerate(pages, 1)]
        return [raw, [(n, re.sub("-\n", "\n", text)) for n, text in raw]]
    rule = ["kararın HMK m. 297-", "298 uyarınca gerekçeli olarak yazılması gerekir"]
    pages = [LINES[40 * n:40 * n + 20] + rule + LINES[40 * n + 20:40 * n + 40] for n in range(3)]
    good = karsilastir.clean("".join("".join(p) for p in pages))
    assert not karsilastir.compare(orders(*pages), {}, good)["diffs"]
    for n in range(3):
        parts = good.split("297-298")
        bad = "297-298".join(parts[:n + 1]) + "297298" + "297-298".join(parts[n + 1:])
        r = karsilastir.compare(orders(*pages), {}, bad)
        assert [(d["page"], d["miss"], d["extra"]) for d in r["diffs"]] == [(n + 1, "-", "")], (n, r["diffs"])
    lines = ["m. 5-", "6 hükümleri"] + LINES[:30] + ["bakınız İİK m. 67-", "68/a."]
    good = karsilastir.clean("".join(lines))
    assert not karsilastir.compare(orders(lines), {}, good)["diffs"]
    for old, new in (("m.5-6", "m.56"), ("67-68", "6768")):
        r = karsilastir.compare(orders(lines), {}, good.replace(old, new))
        assert [(d["miss"], d["extra"]) for d in r["diffs"]] == [("-", "")], (old, r["diffs"])


def test_spaced_dash_at_a_line_end_is_not_a_joined_word():
    """--dehyphenate yalnız harfe bitişik tireyi birleştirir; satır sonundaki ara tiresi silinirse farktır."""
    lines = LINES[:20] + ["davalının savunması -", "özellikle tanık beyanları karşısında - yerinde görül-", "memiştir"] + LINES[20:40]
    raw = [(1, "\n".join(lines))]
    layout = [(1, re.sub("-\n", "\n", raw[0][1]))]
    good = karsilastir.clean("".join(lines).replace("görül-", "görül"))
    for orders in ([raw], [raw, layout]):
        assert not karsilastir.compare(orders, {}, good, dehyph=True)["diffs"], len(orders)
        r = karsilastir.compare(orders, {}, good.replace("savunması-", "savunması"), dehyph=True)
        assert [(d["miss"], d["extra"]) for d in r["diffs"]] == [("-", "")], (len(orders), r["diffs"])


def test_page_end_hyphen_glued_to_the_page_number():
    """Okuma sırası kipi sayfa sonundaki tireyi silip sayfa numarasını ona yapıştırır: doğru çıktıda fark yoktur."""
    head, end = "KARAR DERGİSİ 2015-2020", "bu yöndeki İİK m. 110-"
    raw = [(n, "\n".join([head, head] + LINES[30 * n:30 * n + 20] + [end, str(n)])) for n in (1, 2, 3)]
    layout = [(n, "\n".join([head] + LINES[30 * n:30 * n + 20] + [end[:-1] + str(n)])) for n in (1, 2, 3)]
    dropped = {n: [{"t": head, "k": "kenar", "top": True, "p": n}, {"t": str(n), "k": "kenar", "top": False, "p": n}] for n in (1, 2, 3)}
    good = karsilastir.clean("".join("".join(LINES[30 * n:30 * n + 20] + [end]) for n in (1, 2, 3)))
    r = karsilastir.compare([raw, layout], dropped, good)
    assert not r["diffs"], r["diffs"]


def hyphen_orders(*pages):
    """Sayfaların tireyi koruyan sırası ile satır sonu tiresini silen okuma sırası."""
    raw = [(n, "\n".join(lines)) for n, lines in enumerate(pages, 1)]
    return [raw, [(n, re.sub("-(\n|$)", r"\1", text)) for n, text in raw]]


def test_hyphen_after_a_digit_is_not_a_joined_word():
    """--dehyphenate rakamdan sonraki tireyi birleştirmez: yitmiş eksi ya da bent tiresi farktır."""
    lines = LINES[:20] + ["hesap bakiyesi 1.250,00-", "tutarında, TCK m. 142/2-", "h bendi ve yerinde görül-", "memiştir"] + LINES[20:40]
    good = karsilastir.clean("".join(lines).replace("görül-", "görül"))
    for orders in (hyphen_orders(lines)[:1], hyphen_orders(lines)):
        assert not karsilastir.compare(orders, {}, good, dehyph=True)["diffs"], len(orders)
        for old, new in (("1.250,00-", "1.250,00"), ("142/2-h", "142/2h")):
            r = karsilastir.compare(orders, {}, good.replace(old, new), dehyph=True)
            assert [(d["miss"], d["extra"]) for d in r["diffs"]] == [("-", "")], (len(orders), old, r["diffs"])


def test_lost_hyphens_side_by_side():
    """Yan yana yitmiş tireler birbirinin çevresini bozar; ikisi de bildirilir."""
    lines = LINES[:20] + ["2019-", "2020-", "2021 dönemi"] + LINES[20:40] + ["Davalının sunduğu", "-", "-", "belgeler"] + LINES[40:60]
    good = karsilastir.clean("".join(lines))
    assert not karsilastir.compare(hyphen_orders(lines), {}, good)["diffs"]
    r = karsilastir.compare(hyphen_orders(lines), {}, good.replace("2019-2020-", "20192020").replace("--", ""))
    assert "".join(d["miss"] for d in r["diffs"]) == "----" and r["loss"] == 4, r["diffs"]


def test_lost_hyphen_in_foreign_markdown():
    """Başka araç heceleme tiresini birleştirebilir; sayı aralığının ya da tutarın yitmiş tiresi yine farktır."""
    lines = LINES[:20] + ["HMK m. 297-", "298 uyarınca bakiye 1.250,00-", "TL olup yerinde görül-", "memiştir"] + LINES[20:40]
    good = karsilastir.clean("".join(lines).replace("görül-", "görül"))
    for orders in (hyphen_orders(lines)[:1], hyphen_orders(lines)):
        assert not karsilastir.compare(orders, {}, good, foreign=True)["diffs"], len(orders)
    for old, new in (("297-298", "297298"), ("1.250,00-", "1.250,00")):
        r = karsilastir.compare(hyphen_orders(lines), {}, good.replace(old, new), foreign=True)
        assert [(d["miss"], d["extra"]) for d in r["diffs"]] == [("-", "")], (old, r["diffs"])


def test_lost_minus_in_a_table_written_by_columns():
    """Sırası başka olan tabloda da tutarın yitmiş eksisi farktır."""
    rows = [("14.03.2024", "Kasa", "1.250,00"), ("15.03.2024", "Banka", "3.480,10-"), ("16.03.2024", "Alacak", "7.900,55"),
            ("17.03.2024", "Borç", "2.150,75-")]
    orders = hyphen_orders(LINES[:20] + [cell for col in zip(*rows) for cell in col] + LINES[20:40])
    good = karsilastir.clean("".join(LINES[:20] + [cell for row in rows for cell in row] + LINES[20:40]))
    assert not karsilastir.compare(orders, {}, good)["loss"]
    for lost in (("3.480,10-",), ("3.480,10-", "2.150,75-")):
        bad = good
        for text in lost:
            bad = bad.replace(text, text[:-1])
        r = karsilastir.compare(orders, {}, bad)
        assert [d["miss"] for d in r["diffs"] if d["miss"]] == ["-"] * len(lost), (lost, r["diffs"])


def test_hyphens_of_a_reordered_table_are_checked_quickly():
    """Çevresi başka sırada olan her tire için bütün metin baştan taranmaz: süre sayfa sayısıyla orantılıdır."""
    raw, layout = [], []
    for n in range(1, 201):
        cells = [(f"{1000 + i * 7919 % 9000}", f"{i * i % 28 + 1:02d}-{i * i % 11 + 1:02d}-{1950 + i * i % 73}", f"{i * 37 % 900 + 1}.{i % 900 + 100},00")
                 for i in range(40 * n, 40 * n + 40)]
        raw.append((n, "\n".join(LINES[n:n + 6] + [cell for col in zip(*cells) for cell in col])))
        layout.append((n, "\n".join(LINES[n:n + 6] + [" ".join(row) for row in cells])))
    start = time.process_time()
    assert not karsilastir.compare([raw, layout], {}, karsilastir.clean("\n".join(text for _, text in layout)))["loss"]
    assert time.process_time() - start < 5, time.process_time() - start


def test_small_table_written_by_columns():
    """Kısa hücreleri başka sırada okunan tablo kayıp sayılmaz; aynı tabloda değişen tek rakam sayılır."""
    names = "Masa Sandalye Dolap Perde Koltuk Halı Lamba Yazıcı Telefon Fırın Klima Ayna".split()
    counts, prices = (2, 12, 1, 4, 3, 6, 8, 5, 7, 9, 11, 10), (450, 80, 900, 60, 725, 340, 95, 610, 520, 870, 990, 130)
    ref, md = [], []
    for n in range(1, 7):
        rows = [(names[(5 * n + i) % 12], str(counts[(6 * n + i) % 12]), f"{prices[(6 * n + 5 * i) % 12]},00") for i in range(5)]
        ref.append((n, "\n".join(LINES[30 * n:30 * n + 10] + [cell for col in zip(*rows) for cell in col] + LINES[30 * n + 10:30 * n + 30])))
        md += LINES[30 * n:30 * n + 10] + [" ".join(row) for row in rows] + LINES[30 * n + 10:30 * n + 30]
    r = karsilastir.compare([ref], {}, karsilastir.clean("\n".join(md)))
    assert not r["diffs"] and r["moved"], r["diffs"]
    at = next(i for i, ln in enumerate(md) if ln.endswith(" 870,00"))
    for old, new in (("870,00", "880,00"), ("870,00", "780,00")):
        r = karsilastir.compare([ref], {}, karsilastir.clean("\n".join(md[:at] + [md[at].replace(old, new)] + md[at + 1:])))
        assert r["loss"] >= 2, (new, r["diffs"])
    # Okuma sırası Markdown'a uyuyorsa iki hücrenin yer değiştirmesi sıra farkı sayılmaz, bildirilir
    layout = [(n + 1, "\n".join(md[35 * n:35 * n + 35])) for n in range(6)]
    first, second = (ln.split()[-1] for ln in md[at:at + 2])
    swapped = md[:at] + [md[at].replace(first, second), md[at + 1].replace(second, first)] + md[at + 2:]
    assert karsilastir.compare([ref, layout], {}, karsilastir.clean("\n".join(swapped)))["loss"]


def test_paragraph_overwritten_by_its_neighbour():
    """Benzer paragrafla ezilen metin, rastlantı ortaklıkları silinerek küçültülmez."""
    a = "içinde başkanı genel görev sonuç üyesi onama olarak temyiz kararı kurulu"
    b = "ceza bağlar üyesi görev onama başkanı temyiz tebliğ genel yetki dairesi"
    r = compared(LINES + [a, b], "\n".join(LINES + [b, b]))
    assert max(max(len(d["miss"]), len(d["extra"])) for d in r["diffs"]) >= 40, r["diffs"]


def test_hyphen_inside_a_line_is_not_a_joined_word():
    """--dehyphenate yalnız satır sonunda, küçük harften önce tire siler; "3-5 yıl" ile "35 yıl" aynı değildir."""
    ref = [(1, "\n".join(["ceza 3-5", "yıl, dava-", "lının bildirdiği e-posta adresi 2019-", "2020 dönemi"] + LINES))]
    good = karsilastir.clean("ceza 3-5 yıl, davalının bildirdiği e-posta adresi 2019-2020 dönemi" + "\n".join(LINES))
    r = karsilastir.compare([ref], {}, good, dehyph=True)
    assert r["joined"] == 1 and not r["diffs"], r["diffs"]
    r = karsilastir.compare([ref], {}, good.replace("3-5", "35").replace("e-p", "ep").replace("2019-", "2019"), dehyph=True)
    assert r["joined"] == 1 and [d["miss"] for d in r["diffs"]] == ["-"] * 3, r["diffs"]


def test_reading_order_is_not_dragged_along():
    """Bir sayfada yanlış seçilen okuma sırası sonrakileri de bozuyorsa tek sıra bütün belgede denenir."""
    pages = [[f"Karar Numarası: {n}"] + ["II."] * (n == 2) + LINES[20 * n:20 * n + 20] for n in range(8)]
    raw = [(n + 1, "\n".join(p[1:] + p[:1])) for n, p in enumerate(pages)]
    layout = [(n + 1, "\n".join(p)) for n, p in enumerate(pages)]
    r = karsilastir.compare([raw, layout], {}, karsilastir.clean("\n".join("\n".join(p) for p in pages)))
    assert not r["diffs"] and not r["moved"], (r["diffs"], r["moved"])


def test_added_minus_is_not_a_line_end_hyphen():
    """Tutarın önüne eklenen eksi, aynı sözlerin başka yerde eksiyle geçmesine bakılarak hoş görülmez."""
    ref = ["Toplam bedel -100 TL olarak yazildi.", "Toplam bedel 100 TL olarak yazildi."]
    pages = [[(1, "\n".join(ref))], [(1, "\n".join(ref))]]
    good = "\n".join(ref)
    assert not karsilastir.compare(pages, {}, karsilastir.clean(good))["diffs"]
    bad = karsilastir.compare(pages, {}, karsilastir.clean(good.replace("bedel 100", "bedel -100")))
    assert [d["extra"] for d in bad["diffs"]] == ["-"], bad["diffs"]


def test_line_end_hyphen_is_forgiven_once_per_line_end():
    """Okuma sırası kipinde silinen satır sonu tiresi fark değildir; başka bir yere eklenen aynısı farktır."""
    raw = ["Taraflarin satis sozlesme-", "si gecerlidir.", "Ayrica satis sozlesmesi feshedildi."]
    layout = ["Taraflarin satis sozlesmesi gecerlidir.", "Ayrica satis sozlesmesi feshedildi."]
    pages = [[(1, "\n".join(raw))], [(1, "\n".join(layout))]]
    good = "Taraflarin satis sozlesme-si gecerlidir. Ayrica satis sozlesmesi feshedildi."
    assert not karsilastir.compare(pages, {}, karsilastir.clean(good))["diffs"]
    bad = karsilastir.compare(pages, {}, karsilastir.clean(good.replace("sozlesmesi", "sozlesme-si")))
    assert bad["diffs"], bad


def test_header_printed_twice_after_a_short_page_end():
    """Önceki sayfa kısa bir satırla ("IV") bitse de iki kez basılmış üstbilginin kopyası başvurudan çıkar."""
    head = "KARAR DERGİSİ 2015-2020"
    line = {"t": head, "k": "kenar", "top": True}
    pages = [(1, "\n".join([head] + LINES[:20] + ["IV"])), (2, "\n".join([head, head])),
             (3, "\n".join([head] + LINES[20:60]))]
    dropped = {1: [line], 2: [line, {**line, "k": "cift", "top": False}], 3: [line]}
    md = "\n".join(LINES[:20] + ["IV"] + LINES[20:60])
    r = karsilastir.compare([pages], dropped, karsilastir.clean(md))
    assert not r["diffs"], r["diffs"]


def test_dropped_lines_leave_the_reference():
    line = {"t": "KARAR DERGİSİ 12", "k": "kenar", "top": True, "p": 1}
    r = compared([line["t"]] + LINES, "\n".join(LINES), [line])
    assert not r["diffs"] and r["removed"]["kenar"] == 14 and not r["unfound"], r["removed"]
    twice = compared([line["t"]] * 2 + LINES, "\n".join(LINES), [line, {**line, "k": "cift"}])
    assert not twice["diffs"], twice["diffs"]
    again = compared([line["t"]] * 2 + LINES, "\n".join(LINES), [{**line, "k": "cift", "top": False}])
    assert [d["miss"] for d in again["diffs"]] == ["KARARDERGİSİ12"], again["diffs"]      # başlığın ikisi birden gitmez
    title = compared([line["t"]] * 2 + LINES, "\n".join(LINES), [line])    # üstbilgiyle aynı başlık silinmiş
    assert [d["miss"] for d in title["diffs"]] == ["KARARDERGİSİ12"], title["diffs"]
    r = compared(LINES, "\n".join(LINES), [line])
    assert len(r["unfound"]) == 1


def test_document_as_a_library(tmp):
    """Olmayan sayfa ve kapatılmış belge açık hata verir; iş parçacıkları kilitlenmeden aynı metni okur."""
    path = drawn(tmp, lambda page: page.insert_text((72, 100), "Gerekli olan bir satır"), pages=12)
    with pdfmotor.Document(pathlib.Path(path)) as doc:
        for number in (0, -1, 13):
            for method in (doc.page, doc.is_blank):
                try:
                    raise AssertionError(method(number))
                except IndexError as exc:
                    assert "12 sayfa" in str(exc), exc
        assert [page.number for page in doc.pages(11)] == [11, 12] and not list(doc.pages(1, 0))
    doc.close()                         # ikinci kez kapatmak zararsızdır
    for use in (lambda: doc.page(1), lambda: len(doc), lambda: doc.metadata, doc.toc):
        try:
            raise AssertionError(use())
        except ValueError as exc:
            assert "kapatılmış" in str(exc), exc


def test_document_is_not_changed_by_reading(tmp):
    """Okumak belgeyi yalnız bellekte değiştirir: is_blank ve save_visible okumadan önce de sonra da aynı yanıtı verir."""
    def field(page, y):
        w = pymupdf.Widget()
        w.field_type, w.field_name, w.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, "ad", "Ayse"
        w.rect = pymupdf.Rect(150, y, 400, y + 30)
        page.add_widget(w)
        page.set_cropbox(pymupdf.Rect(0, 0, 595, 800))
    for y, drawn_ap, blank in ((400, True, False), (400, False, False), (30, True, True), (30, False, True)):
        path = drawn(tmp, lambda page: field(page, y), finish=lambda doc: drawn_ap or doc.xref_set_key(
            next(doc[0].widgets()).xref, "AP", "null"))
        with pdfmotor.Document(path) as doc:
            for _ in range(2):
                copy = os.path.join(tmp, "gorunen.pdf")
                assert doc.is_blank(1) == blank and doc.save_visible(copy), (y, drawn_ap)
                with pymupdf.open(copy) as new:
                    assert [w.field_value for w in new[0].widgets()] == ["Ayse"] and new[0].mediabox.height == 800
                os.remove(copy)
                assert texts(doc.page(1)) == ["Ayse"]


def test_value_is_not_doubled_after_is_blank(tmp):
    """is_blank sayfayı çizdirince PDFium eksik görünümleri belgeye yazar; sonraki okuma değeri ikinci kez vermez."""
    path, form = os.path.join(tmp, "iki.pdf"), "/AcroForm<</NeedAppearances true/Fields[9 0 R]/DR<</Font<</Helv 3 0 R>>>>>>"
    for note, own in (("/Subtype/FreeText/Contents(Karsi oy)", "Karsi oy"), ("/Subtype/Widget/FT/Tx/T(a)/V(Ankara)", "Ankara"),
                      ("/Subtype/Widget/FT/Ch/Ff 131072/T(c)/V(34)/Opt[[(06)(Bursa)][(34)(Istanbul)]]", "Istanbul")):
        noted_pages(path, [note + "/DA(/Helv 11 Tf 0 g)"])
        with open(path, encoding="latin-1") as f:
            text = f.read()
        with open(path, "w", encoding="latin-1") as f:
            f.write(text.replace("/Type/Catalog", "/Type/Catalog" + form))
        with pdfmotor.Document(path) as doc:
            for _ in range(2):
                assert not doc.is_blank(1) and texts(doc.page(1))[1:] == [own], (own, texts(doc.page(1)))


def test_images_and_tables_inside_a_form_object(tmp):
    """Küçültülerek yerleştirilmiş sayfanın görseli ve tabloları, sayfada göründükleri boyda ve yerdedir."""
    inner = pymupdf.open()
    page = inner.new_page(width=595, height=842)
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 59, 84)), keep_proportion=False)
    for i in range(4):
        page.draw_line((100, 100 + 40 * i), (400, 100 + 40 * i))
        page.draw_line((100 + 100 * i, 100), (100 + 100 * i, 220))

    def four(page):
        for x, y in ((0, 0), (300, 0), (0, 421), (300, 421)):
            page.show_pdf_page(pymupdf.Rect(x, y, x + 297.5, y + 421), inner, 0)
    page = first_page(drawn(tmp, four), grids=True)
    assert page.grids == 4 and [round(share, 2) for share, _ in page.images] == [0.25] * 4, (page.grids, page.images)
    assert len(page.grid_boxes) == 4 and page.grid_boxes[-1] == ([350, 400, 450, 500], [471, 491, 511, 531]), page.grid_boxes
    keys = {key for _, key in page.images}
    assert len(keys) == 1 and isinstance(next(iter(keys))[2], str), keys


def test_cut_off_letter_in_the_title(tmp):
    """Başlık ya da yer imi bir emojinin ortasında kesilmişse öbür bilgiler yine okunur."""
    def finish(doc):
        doc.set_metadata({"title": "x", "author": "Ayşe"})
        doc.set_toc([[1, "Bölüm", 1]])
        doc.xref_set_key(int(doc.xref_get_key(-1, "Info")[1].split()[0]), "Title", "<FEFF0042D83D>")
        doc.xref_set_key(doc.get_outline_xrefs()[0], "Title", "<FEFF0041D83D>")
    with pdfmotor.Document(drawn(tmp, lambda page: page.insert_text((72, 100), "metin"), finish=finish)) as doc:
        assert doc.metadata["title"] == "B\ufffd" and doc.metadata["author"] == "Ayşe", doc.metadata
        assert doc.toc() == [(1, "A\ufffd", 1)], doc.toc()


THREADS = """
import sys, threading, time
sys.path[:0] = [sys.argv[2]]
import pdfmotor
got, inside, peak, assemble = [], [], [], pdfmotor._assemble
raw, close = pdfmotor.c, pdfmotor.c.FPDF_CloseDocument
def slow(call):                         # bu sırada başka iş parçacığı girebiliyor mu?
    def wrapped(*args, **kwargs):
        inside.append(1)
        time.sleep(0.002)
        peak.append(len(inside))
        inside.pop()
        return call(*args, **kwargs)
    return wrapped
pdfmotor._assemble, raw.FPDF_CloseDocument = slow(assemble), slow(close)
def read(closed):
    for _ in range(6):
        doc = pdfmotor.Document(sys.argv[1])
        got.append("".join(s["text"] for page in doc.pages() for p in page.pieces for s in p["spans"]))
        if closed:
            doc.close()
threads = [threading.Thread(target=read, args=(n % 2,)) for n in range(6)]
[t.start() for t in threads]
[t.join() for t in threads]
print(len(got), len(set(got)), len(got[0]) > 1000, max(peak))
"""


def test_threads_take_turns(tmp):
    """PDFium aynı anda iki iş parçacığında çalışınca kilitlenir ya da çöker; motor onları sıraya sokar."""
    def draw(page):
        for i in range(30):
            page.insert_text((72, 90 + 18 * i), f"Satır {i}: dilekçenin gövde metni burada sürer.")
    path = drawn(tmp, draw, pages=12)
    res = subprocess.run([sys.executable, "-c", THREADS, path, os.path.dirname(pdfmotor.__file__)],
                         capture_output=True, text=True, timeout=60)
    assert res.stdout.split() == ["36", "1", "True", "1"], (res.returncode, res.stdout, res.stderr[-500:])


FORK = """
import os, sys, threading
sys.path[:0] = [sys.argv[2]]
import pdfmotor
held, done = threading.Event(), threading.Event()
def hold():
    with pdfmotor._LOCK:
        held.set()
        done.wait(1)
threading.Thread(target=hold).start()
held.wait()
child = os.fork()
if not child:
    os._exit(len(pdfmotor.Document(sys.argv[1])))
print(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))
"""


def test_fork_while_another_thread_reads(tmp):
    """Başka iş parçacığı PDF okurken çatallanan süreç kilitlenmez."""
    if hasattr(os, "fork"):
        path = drawn(tmp, lambda page: page.insert_text((72, 100), "metin"), pages=3)
        res = subprocess.run([sys.executable, "-W", "ignore", "-c", FORK, path, os.path.dirname(pdfmotor.__file__)],
                             capture_output=True, text=True, timeout=20)
        assert res.stdout.strip() == "3", (res.stdout, res.stderr[-500:])


def test_broken_page_is_reported(tmp):
    """Okunamayan sayfa sessizce boş sayılmaz; öbür sayfalar okunur."""
    path = drawn(tmp, lambda page: page.insert_text((72, 100), "Gerekli olan bir satır"), pages=3)
    with pymupdf.open(path) as doc:
        xref = doc[1].xref
    with open(path, "rb") as f:
        data = f.read()
    start = re.search(rb"(?<!\d)%d 0 obj\b" % xref, data).end()
    end = data.index(b"endobj", start)
    with open(path, "wb") as f:         # ikinci sayfanın nesnesi null olur
        f.write(data[:start] + b"\nnull".ljust(end - start - 1) + b"\n" + data[end:])
    with pdfmotor.Document(path) as doc:
        pages = list(doc.pages(grids=True))
        assert not doc.save_visible(os.path.join(tmp, "gorunen.pdf")) and not doc.is_blank(2)
    assert [page.broken for page in pages] == [False, True, False] and not pages[1].pieces and pages[2].pieces
    assert not pages[1].grid_boxes and not pages[1].merged_grids


def test_markdown_is_stripped_without_losing_text():
    md = "---\ntitle: \"x\"\n---\n\n# Baş*lık*\n\n5 \\* 3 = 15 ve madde 5<sup>2</sup> \\[not]\n\n## - KARAR -\n\n- madde\n"
    got = karsilastir.clean(karsilastir.md_plain(md, False, False))
    assert got == "Başlık5*3=15vemadde52[not]-KARAR-madde", got      # başlığın kendi tiresi liste imi değildir


def test_markdown_product_and_emphasis():
    for text in ("12*500", "12 * 500", "12 *500", "12* 500", r"12\*500", r"**12** * *500*", r"*12\*500*"):
        plain = karsilastir.md_plain(text, False, False)
        assert karsilastir.clean(plain) == "12*500", text
        assert compared(["12500"], plain)["loss"] == 1
    for text in ("12*500*", "*12*500", "12**500**", "***12***500", "12 *500*", "*12* 500", "**12***500*"):
        assert karsilastir.clean(karsilastir.md_plain(text, False, False)) == "12500", text
    assert karsilastir.md_plain("12*500\n3*4", False, False) == "12*500\n3*4"


def test_markdown_escaped_page_markers():
    text = r"<!-- s. 1 -->A\<!-- s. 2 -->B\\<!-- s. 3 -->C\\\<!-- s. 4 -->D"
    assert karsilastir.md_plain(text, False, False) == r"A<!-- s. 2 -->B\C\<!-- s. 4 -->D"
    assert karsilastir.md_plain(r"\<sup>1\</sup><sup>2</sup>", False, False) == "<sup>1</sup>2"


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    failed = 0
    for name in [k for k in sorted(globals()) if k.startswith("test_")]:
        test = globals()[name]
        with tempfile.TemporaryDirectory() as tmp:
            try:
                test(tmp) if test.__code__.co_argcount else test()
                print(f"GEÇTİ  {name}")
            except Exception:
                failed += 1
                print(f"KALDI  {name}\n{traceback.format_exc()}")
    sys.exit(1 if failed else 0)
