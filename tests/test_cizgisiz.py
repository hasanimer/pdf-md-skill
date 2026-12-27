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
