"""Sütun sırasını, tablo sınırlarını ve doğrulama için bağımsız sözcük kutularını dene."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pymupdf


_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _columns(page, prefix, starts, y, *, step=0, lines=5):
    # İçerik akışında sağdan sola, satır satır yazılıyor. Beklenen okuma bunun tersi.
    for i in range(lines):
        for j in reversed(range(len(starts))):
            page.insert_text((starts[j] + (i % 3) * 3, y + 17 * i + j * step),
                             f"{prefix}{chr(65 + j)}{i} bu metin burada")
    return [f"{prefix}{chr(65 + j)}{i}" for j in range(len(starts)) for i in range(lines)]


def _convert(pdf, *args):
    out = pdf.parent / "md"
    result = subprocess.run([sys.executable, _SCRIPTS / "pdf2md.py", "convert", pdf, out, *args],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    return ((out / "ornek.md").read_text(encoding="utf-8"),
            json.loads((out / "ornek.rapor.json").read_text(encoding="utf-8")))


def _markers(md):
    return re.findall(r"\b[A-Z]{2}\d\b", md)


def test_columns_indents_and_footnote(tmp):
    """Küçük girintiler sütunu bozmaz. Sol kenardaki dipnot her iki sütundan sonra gelir."""
    pdf = Path(tmp) / "ornek.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((45, 70), "Ortak baslik", fontsize=18)
        expected = _columns(page, "P", [45, 320], 120)
        page.insert_text((45, 765), "Dipnot metni", fontsize=9)
        doc.save(pdf)
    default, info = _convert(pdf)
    assert "column_order" not in info and _markers(default)[:3] == ["PA0", "PB0", "PA1"]
    md, info = _convert(pdf, "--columns")
    assert info["column_order"] == [{"page": 1, "columns": 2}]
    assert _markers(md) == expected and md.index("Ortak baslik") < md.index("PA0") < md.index("PB4") < md.index("Dipnot")
    assert "PA4 bu metin burada\n\nPB0" in md, md


def test_columns_offset_and_headings(tmp):
    """Araya giren büyük başlık ve sayfa boyunca boşluk yeni okuma bölgesi açar."""
    pdf = Path(tmp) / "ornek.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        expected = _columns(page, "P", [45, 300], 110, step=5)
        page.insert_text((45, 205), "Yeni konu", fontsize=16)
        expected += _columns(page, "K", [45, 300], 230, step=5)
        expected += _columns(page, "S", [45, 220, 395], 400, step=4)
        doc.save(pdf)
    md, info = _convert(pdf, "--columns")
    assert info["column_order"] == [{"page": 1, "columns": 3}]
    assert _markers(md) == expected and md.index("PB4") < md.index("Yeni konu") < md.index("KA0"), md


def _mixed_page(pdf, ruled):
    with pymupdf.open() as doc:
        page = doc.new_page()
        expected = _columns(page, "P", [45, 320], 110)
        data = [("Depo", "Adet"), ("Ankara", "125"), ("Izmir", "356")]
        if ruled:
            for x in (35, 290, 550):
                page.draw_line((x, 199), (x, 274))
            for y in (199, 224, 249, 274):
                page.draw_line((35, y), (550, y))
        for i, row in enumerate(data):
            for x, item in zip((45, 320), row):
                page.insert_text((x, 215 + 25 * i), item)
        expected += _columns(page, "S", [45, 220, 395], 295, step=4)
        doc.save(pdf)
    return expected


def test_columns_table_boundaries(tmp):
    """İlk bölümdeki satır sayısı iki katına çıktığında tablonun aralığı da kayar."""
    for ruled in (True, False):
        pdf = Path(tmp) / ("cizgili" if ruled else "cizgisiz") / "ornek.pdf"
        pdf.parent.mkdir()
        expected = _mixed_page(pdf, ruled)
        md, info = _convert(pdf, "--advanced")
        assert info["counts"]["tables"] == 1 and info["column_order"] == [{"page": 1, "columns": 3}], info
        table = "| Depo | Adet |\n| --- | --- |\n| Ankara | 125 |\n| Izmir | 356 |"
        assert md.index("PB4") < md.index(table) < md.index("SA0") and _markers(md) == expected, md
        assert md.count("125") == md.count("356") == 1
        assert info.get("borderless_table_pages", []) == ([] if ruled else [1])


def test_columns_ambiguous(tmp):
    """Kısa, dikeyde kesişmeyen, sayısal ve dört sütunlu bölgeleri tahminen bölme."""
    pdf = Path(tmp) / "ornek.pdf"
    with pymupdf.open() as doc:
        _columns(doc.new_page(), "K", [45, 320], 110, lines=2)
        _columns(doc.new_page(), "Y", [45, 320], 110, step=100)
        _columns(doc.new_page(), "D", [45, 180, 315, 450], 110)
        page = doc.new_page()
        _columns(page, "H", [45, 250], 110)
        for i in range(5):
            page.insert_text((480, 110 + 17 * i), str(i + 235))
        doc.save(pdf)
    default, _ = _convert(pdf)
    md, info = _convert(pdf, "--columns")
    assert info["column_order"] == [] and md == default, md


def test_columns_decimal_table(tmp):
    """Ondalıklı, yüzdeli veya parantezli bir sayı sütunu olan tablo iki metin sütunu değildir."""
    pdf = Path(tmp) / "ornek.pdf"
    values = [("Birinci uzun yontem", "yalniz etiketli veri", v) for v in ("88.3", "%90,4", "(1.250,00)", "-3.5", "91")]
    with pymupdf.open() as doc:
        page = doc.new_page()
        for i, row in enumerate(values):
            for x, item in zip((60, 260, 470), row):
                page.insert_text((x, 110 + 17 * i), item)
        doc.save(pdf)
    default, _ = _convert(pdf)
    md, info = _convert(pdf, "--columns")
    assert info["column_order"] == [] and md == default, md


def test_columns_rotated_and_open_grids(tmp):
    """Kenardaki dikey yazı ile tek sütundaki yarım çizim sıralamayı engellemez. Sınırı aşan çizim bölünmez."""
    for left, right in ((320, 540), (40, 540)):
        pdf = Path(tmp) / str(left) / "ornek.pdf"
        pdf.parent.mkdir()
        with pymupdf.open() as doc:
            page = doc.new_page()
            expected = _columns(page, "P", [45, 330], 122)
            page.insert_text((20, 500), "Kenardaki dikey yazi", rotate=90)
            # Sol dış kenarı eksik olduğu için tabloya çevrilemeyen alan.
            for y in (199, 224, 249, 274):
                page.draw_line((left, y), (right, y))
            for x in ((left + right) / 2 - 20, right):
                page.draw_line((x, 199), (x, 274))
            page.draw_line((left, 199), (left, 224))
            for i in range(3):
                for x, prefix in ((330, "B"), (45, "A")):
                    page.insert_text((x, 215 + 25 * i), f"C{prefix}{i} bu metin burada")
            grid = [f"C{a}{i}" for a in "AB" for i in range(3)] if left > 300 else [
                f"C{a}{i}" for i in range(3) for a in "AB"]
            tail = _columns(page, "S", [45, 330], 292)
            doc.save(pdf)
        md, info = _convert(pdf, "--advanced")
        assert info["column_order"] == [{"page": 1, "columns": 2}] and not info["counts"]["tables"], info
        if left > 300:
            half = lambda names, a: [n for n in names if n[1] == a]
            expected = [n for a in "AB" for part in (expected, grid, tail) for n in half(part, a)]
        else:
            expected += grid + tail
        assert _markers(md) == expected, (_markers(md), md)


def test_columns_table_inside_column(tmp):
    """Tek sütuna sığan çizgili tablo o sütunun metniyle birlikte, yerinde okunur."""
    pdf = Path(tmp) / "ornek.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        _columns(page, "P", [45, 330], 110, lines=12)
        for y in (320, 345, 370):
            page.draw_line((45, y), (250, y))
        for x in (45, 150, 250):
            page.draw_line((x, 320), (x, 370))
        for i, row in enumerate((("Depo", "Adet"), ("Ankara", "125"))):
            for x, item in zip((50, 155), row):
                page.insert_text((x, 337 + 25 * i), item)
        for i in range(6):
            page.insert_text((330, 314 + 17 * i), f"RB{i} bu metin burada")
        for i in range(4):
            page.insert_text((45, 390 + 17 * i), f"SA{i} bu metin burada")
        doc.save(pdf)
    md, info = _convert(pdf, "--advanced")
    table = "| Depo | Adet |\n| --- | --- |\n| Ankara | 125 |"
    assert info["counts"]["tables"] == 1 and info["column_order"] == [{"page": 1, "columns": 2}], info
    assert md.index("PA9") < md.index(table) < md.index("SA0") < md.index("SA3") < md.index("PB0") < md.index("RB5"), md


def test_columns_independent_words(tmp):
    """Konumu belirsiz, örtüşen veya yanlış sayıda sütuna ait sözcükleri doğrulama için kullanma."""
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import ordered_words
    words = []
    for i in range(4):
        y = 100 + 16 * i
        for x, prefix in ((350, "Sagdaki"), (45, "Soldaki")):
            words.extend([(prefix, x, y, x + 36, y + 10), (f"metin{i}", x + 40, y, x + 70, y + 10)])
    assert ordered_words(words, 2).splitlines() == [f"{prefix} metin{i}" for prefix in ("Soldaki", "Sagdaki")
                                                   for i in range(4)]
    assert ordered_words(words, 3) is None and ordered_words([], 2) is None
    for extra in (words[0], ("bos", 60, 150, 60, 170), ("eksik", float("nan"), 120, 505, 140)):
        assert ordered_words(words + [extra], 2) is None


def test_columns_verify_with_table(tmp):
    """Poppler satırları yan yana okusa da tüm sözcükler yerinde olmalı. Silinen metin gizlenemez."""
    if not shutil.which("pdftotext"):
        return
    pdf = Path(tmp) / "ornek.pdf"
    _mixed_page(pdf, False)
    md, _ = _convert(pdf, "--advanced")
    path = pdf.parent / "md" / "ornek.md"
    check = [sys.executable, _SCRIPTS / "pdf2md.py", "verify", path, pdf]
    result = subprocess.run(check, capture_output=True, encoding="utf-8")
    assert result.returncode == 0 and "TAM EŞLEŞME" in result.stdout, result.stdout + result.stderr
    path.write_text(md.replace("PB3 bu metin burada", ""), encoding="utf-8")
    result = subprocess.run(check, capture_output=True, encoding="utf-8")
    assert result.returncode == 1 and "BAŞARISIZ" in result.stdout, result.stdout + result.stderr
