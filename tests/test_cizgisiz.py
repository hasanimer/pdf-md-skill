"""Çizgisiz tablolarda konum, belirsizlik ve veri koruma testleri."""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pymupdf


_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_STOCK = [("Depo", "Stok kodu", "Tutar"), ("Bursa", "A|B", "1.250,40"), ("Ankara", "", "90"),
          ("Van", "C", "5,35")]


def _pdf(tmp, groups):
    path = Path(tmp) / "hiza.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((45, 75), "Liste")
        for index, rows in enumerate(groups):
            for i, row in enumerate(rows):
                for j, item in reversed(list(enumerate(row))):
                    if item:
                        # Tutar sütunu sağa yaslı ve öteki sütunlardan önce basılı.
                        x = 500 - pymupdf.get_text_length(item) if j == 2 else 45 + 195 * j
                        page.insert_text((x, 115 + 25 * i + 210 * index), item)
        page.insert_text((45, 700), "Kontrol edildi.")
        doc.save(path)
    return path


def _convert(path, *args):
    out = path.parent / "sonuc"
    result = subprocess.run([sys.executable, _SCRIPTS / "pdf2md.py", "convert", path, out, *args],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    return ((out / "hiza.md").read_text(encoding="utf-8"),
            json.loads((out / "hiza.rapor.json").read_text(encoding="utf-8")))


def test_borderless_alignment(tmp):
    """Seçenek kapalıyken metin düz kalır. Sağ kenar, kaçış ve ara sütunun boşluğu korunur."""
    pdf = _pdf(tmp, [_STOCK])
    plain, _ = _convert(pdf, "--tables")
    assert "| --- |" not in plain
    md, report = _convert(pdf, "--borderless-tables")
    assert report["counts"]["tables"] == 1 and report["borderless_table_pages"] == [1]
    table = ("| Depo | Stok kodu | Tutar |\n| --- | --- | --- |\n| Bursa | A\\|B | 1.250,40 |\n"
             "| Ankara |  | 90 |\n| Van | C | 5,35 |")
    assert md.index("Liste") < md.index(table) < md.index("Kontrol edildi."), md
    assert md.count("1.250,40") == md.count("90") == md.count("5,35") == 1


def test_borderless_separate_with_filter(tmp):
    """Filtre yalnız tek tabloya değdiğinde diğeri tablodur."""
    pdf = _pdf(tmp, [_STOCK, [("Kalem", "Adet"), ("Dosya", "35"), ("Zarf", "75")]])
    md, report = _convert(pdf, "--borderless-tables", "--join-tables")
    assert report["counts"]["tables"] == 2 and md.index("| Depo |") < md.index("| Kalem |"), md
    md, report = _convert(pdf, "--borderless-tables", "--drop", "Ankara")
    assert report["counts"]["tables"] == 1 and report["table_fallback_pages"] == [1], report
    assert "| Depo |" not in md and "Ankara" not in md and "Bursa" in md and "| Zarf | 75 |" in md


def test_borderless_ambiguous_text(tmp):
    """İki paragraf, içindekiler ve başlıksız sayı listesi düzyazı kalır."""
    pdf = _pdf(tmp, [[("Sol", "Sag"), ("Birinci satir", "Birinci satir"), ("Sonraki satir", "Sonraki satir")],
                     [("Konu", "Sayfa"), ("Giris ..........", "112"), ("Karar ..........", "117")],
                     [("Bursa", "12"), ("Van", "24"), ("Izmir", "36")]])
    plain, _ = _convert(pdf, "--tables")
    md, report = _convert(pdf, "--borderless-tables")
    assert report["counts"]["tables"] == 0 and md == plain, md


def test_borderless_empty_edges(tmp):
    """İlk veya son veri sütunu boş olabilir. Kalan değerler yer değiştirmez."""
    pdf = _pdf(tmp, [[("No.", "Depo", "Bakiye"), ("", "Ankara", "75"), ("12", "Bursa", ""),
                      ("16", "Van", "38")]])
    md, _ = _convert(pdf, "--borderless-tables")
    assert "|  | Ankara | 75 |\n| 12 | Bursa |  |\n| 16 | Van | 38 |" in md, md


def test_borderless_single_amount(tmp):
    """İki sütunlu tabloda açıklaması boş bir tutar ortada da sonda da korunur."""
    pdf = _pdf(tmp, [[("Depo", "Tutar"), ("Ankara", "125"), ("", "74"), ("Bursa", "90"), ("", "21")]])
    md, _ = _convert(pdf, "--advanced")
    assert "| Ankara | 125 |\n|  | 74 |\n| Bursa | 90 |\n|  | 21 |" in md, md


def test_borderless_touching_amounts(tmp):
    """Son satırda iki değerin kutuları çakışırsa önceki satırları tam tablo diye sunma."""
    sys.path.insert(0, str(_SCRIPTS))
    from cizgisiz import scan_grids
    rows = [("Adet", "Tutar"), ("25", "125"), ("12", "74"), ("89831", "18038")]
    lines = {i: [(80, y, 140 if i == 3 else 110, y + 10, a, 95),
                 (139 if i == 3 else 175, y, 205, y + 10, b, 95)]
             for i, (y, (a, b)) in enumerate(zip((25, 60, 95, 130), rows))}
    assert not scan_grids(lines, 300, 180)


def _scan_words():
    # Her sütun ayrı OCR bloğu. Sayı ve birimi aynı hücreye iki sözcük olarak gelmiş.
    labels = ["level page_num block_num par_num line_num word_num left top width height conf text".replace(" ", "\t")]
    for j, column in enumerate(zip(*_STOCK)):
        for i, text in enumerate(column):
            if not text:
                continue
            x, y = 35 + 120 * j, 25 + 48 * i + j
            labels.append(f"5\t1\t{j}\t1\t{i}\t1\t{x}\t{y}\t60\t14\t96\t{text}")
    labels.append("5\t1\t2\t1\t3\t2\t340\t171\t20\t14\t73\tTL")
    return "\n".join(labels)


def _scan(tsv, *, ink=False):
    sys.path.insert(0, str(_SCRIPTS))
    import yerel_ocr
    pixels = bytearray(b"\xff" * (400 * 220))
    if ink:
        pixels[130 * 400 + 160:130 * 400 + 190] = bytes(30)
    with patch.object(yerel_ocr, "_render", return_value=(150, 400, 220, bytes(pixels))), \
            patch.object(yerel_ocr, "_run", side_effect=[tsv, "Yedek metin"]):
        return yerel_ocr._read_page(None, "tesseract", "tur", "s. 1", True, borderless=True)


def test_borderless_scan_columns(tmp):
    """OCR satır numarası farklı olsa da geometrik satır, boşluk ve düşük güven uyarısı korunur."""
    result = _scan(_scan_words())
    assert result.borderless and len(result.tables) == 1
    cells = [list(row) for row in _STOCK]
    cells[-1][-1] += " TL"
    assert result.tables[0].cells == cells and result.tables[0].uncertain == {(3, 2)}


def test_borderless_scan_uncertain(tmp):
    """Hiza kaymışsa, konum yoksa veya sözde boş hücrede mürekkep varsa düz okumaya dön."""
    tsv = _scan_words()
    for page in (_scan(tsv, ink=True), _scan("eksik"), _scan(tsv.replace("\t275\t123\t", "\t230\t123\t"))):
        assert page.lines == ["Yedek metin"] and not page.tables, page


def test_borderless_repeated_headers(tmp):
    """Aynı başlıkla yan yana duran iki çizgisiz tabloyu tahminen birleştirme."""
    sys.path.insert(0, str(_SCRIPTS))
    from cizgisiz import scan_grids
    rows = [row * 2 for row in [("Depo", "Adet"), ("Bursa", "12"), ("Van", "98")]]
    lines = {i: [(x, y, x + 30, y + 10, text, 95) for x, text in zip((40, 100, 250, 310), row)]
             for i, (y, row) in enumerate(zip((25, 60, 95), rows))}
    assert not scan_grids(lines, 400, 140)


def _horizontal(page, x=45, y=95, rows=_STOCK, *, marks=None, offset=0):
    # Başlık ve en alt satır dışında her satıra çizgi gerekmez.
    for step in marks if marks is not None else [0, 1, len(rows)]:
        page.draw_line((x, y + 18 * step), (x + 235, y + 18 * step))
    for i, row in enumerate(rows):
        for j, item in enumerate(row):
            if item:
                shift = offset if i == 2 and j == 2 else 0
                page.insert_text((x + 4 + j * 83 + shift, y + 12 + 18 * i), item, fontsize=9)


def _paper(tmp, *draws):
    path = Path(tmp) / "hiza.pdf"
    with pymupdf.open() as doc:
        for draw in draws:
            page = doc.new_page()
            page.insert_text((45, 65), "Tablo denemesi")
            draw(page)
            page.insert_text((45, 710), "Son kontrol")
        doc.save(path)
    return path


def test_horizontal_beside_prose(tmp):
    """Tablo ile aynı yükseklikteki sağ sütun tabloya katılmaz, tek kez yazılır."""
    import csv
    from openpyxl import load_workbook

    def draw(page):
        _horizontal(page)
        for i in range(7):
            page.insert_text((318, 107 + 18 * i), f"Bagimsiz aciklama satiri {i}", fontsize=9)
    pdf = _paper(tmp, draw)
    plain, report = _convert(pdf, "--tables")
    assert report["counts"]["tables"] == 0 and "horizontal_table_pages" not in report
    md, report = _convert(pdf, "--advanced")
    assert report["horizontal_table_pages"] == [1] and not report["borderless_table_pages"]
    assert report["counts"]["tables"] == 1 and "| Ankara |  | 90 |" in md
    for i in range(7):
        assert md.count(f"Bagimsiz aciklama satiri {i}") == 1, md
    out = pdf.parent / "sonuc"
    with (out / "hiza-tablo-001.csv").open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f)) == list(map(list, _STOCK))
    book = load_workbook(out / "hiza.xlsx")
    assert [tuple(c or "" for c in row) for row in book.active.values] == _STOCK
    book.close()


def test_horizontal_double_heading(tmp):
    """Sayı sütunlarının alt başlıkları, ara çizgi ve eksik değer korunur."""
    rows = [("Model", "Test", "Deney"), ("", "A", "B"), ("Kisa", "0,31", "-"),
            ("Uzun", "0,55", "0,62"), ("Kontrol", "0,99", "0,93")]
    pdf = _paper(tmp, lambda page: _horizontal(page, rows=rows, marks=[0, 2, 3, 5]))
    md, report = _convert(pdf, "--borderless-tables")
    assert report["horizontal_table_pages"] == [1]
    assert "| Model | Test | Deney |\n| --- | --- | --- |\n|  | A | B |\n| Kisa | 0,31 | - |" in md, md
    assert md.count("| Kontrol |") == 1


def test_horizontal_neighbors(tmp):
    """Aynı genişlikte alt alta veya yan yana tabloların hücreleri karışmaz."""
    def draw(page):
        _horizontal(page, 315, rows=[("Yer", "Tane"), ("Izmir", "31"), ("Kars", "42")])
        _horizontal(page)
        _horizontal(page, y=210, rows=[("Yil", "Adet"), ("2023", "20"), ("2024", "30")])
    pdf = _paper(tmp, draw)
    md, report = _convert(pdf, "--advanced")
    assert report["counts"]["tables"] == 3, md
    assert md.index("| Bursa |") < md.index("| Izmir |") < md.index("| 2023 |")
    assert [item["columns"] for item in report["table_exports"]] == [3, 2, 2]


def test_horizontal_ambiguous(tmp):
    """Kayan sütun, çizgiyi kesen veri ve sayısız liste tabloya dönmez."""
    pdf = _paper(tmp, lambda page: _horizontal(page, offset=26),
                 lambda page: _horizontal(page, marks=[0, 1, 2.6, 4]),
                 lambda page: _horizontal(page, rows=[("Ad", "Yer"), ("Ece", "Van"), ("Can", "Bursa")]))
    md, report = _convert(pdf, "--advanced")
    assert report["counts"]["tables"] == 0 and "horizontal_table_pages" not in report, md
    assert md.count("1.250,40") == 2 and "Ece" in md


def test_horizontal_drop(tmp):
    pdf = _paper(tmp, _horizontal)
    md, report = _convert(pdf, "--advanced", "--drop", "Ankara")
    assert "Ankara" not in md and "Bursa" in md and "5,35" in md
    assert report["table_fallback_pages"] == [1] and not report["table_exports"]
    assert "horizontal_table_pages" not in report


def test_horizontal_report(tmp):
    """Çizgili tablo kaydı olmayan sayfalar, bozuk ve yinelenen sayfa numaraları reddedilir."""
    sys.path.insert(0, str(_SCRIPTS))
    from pdf2md import valid_report
    pdf = _paper(tmp, _horizontal, lambda page: None)
    _, report = _convert(pdf, "--advanced")
    assert valid_report(report)
    for bad in ([True], [-1], [2], [1, 1], "1", [[1]]):
        assert not valid_report(dict(report, horizontal_table_pages=bad)), bad


def test_horizontal_mixed_grids(tmp):
    """Yatay çizgili tablonun yanındaki tam ızgarayı ikinci kez çıkarma."""
    def draw(page):
        _horizontal(page)
        for y in (95, 113, 131, 149):
            page.draw_line((315, y), (535, y))
        for x in (315, 425, 535):
            page.draw_line((x, 95), (x, 149))
        for i, row in enumerate([("Urun", "Adet"), ("Defter", "125"), ("Kalem", "17")]):
            for j, value in enumerate(row):
                page.insert_text((325 + 110 * j, 107 + 18 * i), value, fontsize=9)
    pdf = _paper(tmp, draw)
    md, report = _convert(pdf, "--advanced")
    assert report["counts"]["tables"] == 2 and report["horizontal_table_pages"] == [1], md
    assert md.count("Defter") == md.count("Bursa") == 1
    assert not report["table_fallback_pages"] and not report["borderless_table_pages"]


def test_horizontal_crossing(tmp):
    """İki adayın sınırını aşan metin bölünmez veya iki kez yazılmaz."""
    def draw(page):
        _horizontal(page)
        _horizontal(page, 315)
        page.insert_text((248, 125), "SINIRI GECEN YAZI", fontsize=9)
    pdf = _paper(tmp, draw)
    md, report = _convert(pdf, "--advanced")
    assert not report["counts"]["tables"] and md.count("SINIRI GECEN YAZI") == 1, md
    assert md.count("1.250,40") == 2


def test_horizontal_figure_gap(tmp):
    """Sağ sütundaki kısa etiketlerin arasında solda tablo devam ediyorsa bölgeyi kesme."""
    def draw(page):
        _horizontal(page)
        for y, label in [(103, "Sekil A"), (144, "Sekil B")]:
            page.insert_text((320, y), label, fontsize=7)
        for i in range(5):
            for x, word in [(45, "Soldaki"), (320, "Sagdaki")]:
                page.insert_text((x, 177 + 14 * i), f"{word} aciklama metni {i} ve devam eden cumle", fontsize=9)
    pdf = _paper(tmp, draw)
    md, report = _convert(pdf, "--advanced")
    assert report["column_order"] == [{"page": 1, "columns": 2}], md
    assert md.index("| Bursa |") < md.index("Soldaki aciklama metni 4") < md.index("Sekil A") < md.index("Sagdaki"), md


def _scores(page, *, grouped=True, shift=0, heading="Sonuc", caption=True, gap=False):
    def write(x, row, text):
        if text:
            width = pymupdf.get_text_length(text, fontsize=10)
            page.insert_text((x - width / 2, 112 + 16 * row), text, fontsize=10)

    start = 2 if grouped else 1
    for i in (0, start, start + int(caption) + 3):
        page.draw_line((50, 100 + i * 16), (330, 100 + i * 16))
    if grouped:
        write(100, 0, "Model")
        write(213, 0, heading)
        write(273, 0, "Kontrol")
    for x, text in zip([200, 226, 260, 286], ["Alt", "Ust", "Alt", "Ust"]):
        write(x, start - 1, text)
    if caption:
        write(190, start, "Yeni grup")
        start += 1
    for i, name in enumerate(("Bir", "Iki", "Uc")):
        write(100, start + i, name)
        for j, x in enumerate([200, 226, 260, 286]):
            text = f"{10 + 10 * i + j}.5"
            if gap and j == 1 and i == 1:
                continue
            write(x + (shift if j == 2 and i == 1 else 0), start + i, text)


def test_scores_merged_exports(tmp):
    """Dar aralıklı ölçümler, ortak başlık ve boş ara hücre üç biçimde de aynı yerde kalır."""
    import csv
    from openpyxl import load_workbook
    pdf = _paper(tmp, lambda p: _scores(p, gap=True))
    plain, report = _convert(pdf, "--tables")
    assert report["counts"]["tables"] == 0 and "21.5" not in plain
    md, report = _convert(pdf, "--advanced")
    assert report["horizontal_table_pages"] == [1] and report["counts"]["tables"] == 1
    assert '<th colspan="2">Sonuc</th><th colspan="2">Kontrol</th>' in md, md
    assert '<td colspan="5">Yeni grup</td>' in md
    assert "<td>Iki</td><td>20.5</td><td></td><td>22.5</td><td>23.5</td>" in md
    out = pdf.parent / "sonuc"
    book = load_workbook(out / "hiza.xlsx")
    try:
        assert {str(r) for r in book.active.merged_cells.ranges} == {"B1:C1", "D1:E1", "A3:E3"}
        with (out / "hiza-tablo-001.csv").open(encoding="utf-8-sig", newline="") as f:
            csv_rows = list(csv.reader(f))
        assert csv_rows == [[v or "" for v in row] for row in book.active.values]
        assert csv_rows[0] == ["Model", "Sonuc", "", "Kontrol", ""]
        assert csv_rows[4] == ["Iki", "20.5", "", "22.5", "23.5"]
    finally:
        book.close()


def test_scores_group_escape(tmp):
    pdf = _paper(tmp, lambda p: _scores(p, heading="A & B"))
    md, _ = _convert(pdf, "--borderless-tables")
    assert 'colspan="2">A &amp; B</th>' in md, md
    assert md.count("Yeni grup") == 1


def test_scores_repeated_headers(tmp):
    """Ayrı üst başlıkları olmayan tekrarlı başlıklardan tek tablo kurma."""
    pdf = _paper(tmp, lambda p: _scores(p, grouped=False, caption=False))
    md, report = _convert(pdf, "--advanced")
    assert report["counts"]["tables"] == 0 and md.count("32.5") == 1, md


def test_scores_uncertain(tmp):
    """Boşluğa kaymış bir sayı komşu sütuna atanamaz."""
    pdf = _paper(tmp, lambda p: _scores(p, shift=-9))
    md, report = _convert(pdf, "--advanced")
    assert not report["counts"]["tables"] and not report["table_exports"], md
    assert md.count("22.5") == 1


def test_scores_filter(tmp):
    pdf = _paper(tmp, _scores)
    md, report = _convert(pdf, "--advanced", "--drop", "Iki")
    assert "20.5" not in md and md.count("30.5") == 1
    assert report["table_fallback_pages"] == [1] and not report["table_exports"]


def test_scores_ambiguous_group(tmp):
    """Ortak başlık içteki iki veya dört sütuna birden uyuyorsa tahmin etme."""
    def draw(page):
        for y in (100, 132, 164):
            page.draw_line((50, y), (350, y))
        page.insert_text((190, 112), "Grup", fontsize=9)
        for j, x in enumerate((110, 170, 230, 290)):
            for i, value in enumerate(("ABCD"[j], str(j + 1), str(j + 5))):
                page.insert_text((x - 3, 128 + i * 16), value, fontsize=9)
    pdf = _paper(tmp, draw)
    md, report = _convert(pdf, "--advanced")
    assert not report["counts"]["tables"] and "Grup" in md, md


def test_scores_three_lines(tmp):
    """Başlık ortasındaki yöntem adı ve iki ölçümü örten üst başlık ayrı satırlarda korunur."""
    def draw(page):
        for y in (100, 148, 180):
            page.draw_line((45, y), (330, y))
        for x, y, text in [(236, 112, "Sonuc"), (70, 128, "Yontem"), (210, 144, "Alt"), (276, 144, "Ust"),
                           (70, 160, "A"), (210, 160, "10"), (276, 160, "20"),
                           (70, 176, "B"), (210, 176, "30"), (276, 176, "40")]:
            page.insert_text((x, y), text, fontsize=9)
    pdf = _paper(tmp, draw)
    md, report = _convert(pdf, "--advanced")
    assert '<th colspan="2">Sonuc</th>' in md and md.count("Yontem") == 1, md
    assert report["tables"][0]["rows"] == 5


def test_scores_styled_split(tmp):
    """Kesim yazı tipi değişimiyle çakıştığında biçim ve rakamlar kaybolmaz."""
    sys.path.insert(0, str(_SCRIPTS))
    from cizgisiz import split_gaps
    piece = {"x0": 10, "x1": 45, "gaps": [(0, 2, 17, 24), (1, 3, 31, 38)],
             "spans": [{"text": "10", "bold": True}, {"text": " 20 30", "bold": False}]}
    parts = split_gaps(piece)
    assert [(q["x0"], q["x1"], q["spans"][0]["text"].strip()) for q in parts] == [
        (10, 17, "10"), (24, 31, "20"), (38, 45, "30")]
    assert [q["spans"][0]["bold"] for q in parts] == [True, False, False]
    assert piece["spans"][1]["text"] == " 20 30"


def test_scores_narrow_heading(tmp):
    """Ortadaki tek sütuna sığan sözcüğü üç sütuna yayma."""
    sys.path.insert(0, str(_SCRIPTS))
    from cizgisiz import _Cell, _group_span
    assert _group_span(_Cell(143, 157, "Ara"), [100, 150, 200], 0, 5) is None
    assert _group_span(_Cell(99, 201, "Genel toplam"), [100, 150, 200], 0, 5) == (0, 2)


def test_scores_verify_change(tmp):
    """Başlığın kapsadığı sütun sayısı sonradan değiştirilirse doğrulama reddeder."""
    pdf = _paper(tmp, _scores)
    md, _ = _convert(pdf, "--advanced")
    path = pdf.parent / "sonuc" / "hiza.md"
    args = [sys.executable, _SCRIPTS / "pdf2md.py", "verify", path, pdf]
    check = subprocess.run(args, capture_output=True, encoding="utf-8")
    assert check.returncode == 0, check.stdout + check.stderr
    path.write_text(md.replace('colspan="2"', 'colspan="3"', 1), encoding="utf-8")
    check = subprocess.run(args, capture_output=True, encoding="utf-8")
    assert check.returncode != 0 and "Traceback" not in check.stderr
