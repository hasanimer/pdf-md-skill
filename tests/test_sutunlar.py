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


def test_columns_indented_gutter(tmp):
    """Sağdaki girinti soldaki uzun satıra yer açar. Gerçek bir dar aralık bölünmez."""
    for indent in (14, 0):
        pdf = Path(tmp) / str(indent) / "ornek.pdf"
        pdf.parent.mkdir()
        with pymupdf.open() as doc:
            page = doc.new_page()
            _columns(page, "P", [45, 320], 110)
            text = "Sol sutunun daha uzun son satiri"
            page.insert_text((309 - pymupdf.get_text_length(text), 195), text)
            page.insert_text((320 + indent, 195), "Sag tarafta yeni paragraf")
            _columns(page, "K", [45, 320], 212)
            doc.save(pdf)
        md, _ = _convert(pdf, "--columns")
        assert md.count(text) == md.count("Sag tarafta") == 1
        if indent:
            assert md.index(text) < md.index("KA4") < md.index("PB0") < md.index("Sag tarafta"), md
        else:
            assert md.index("PB4") < md.index(text) < md.index("Sag tarafta") < md.index("KA0"), md


def _illustration(pdf, caption, right):
    with pymupdf.open() as doc:
        page = doc.new_page()
        x, body = (320, 45) if right else (45, 320)
        for i in range(9):
            y = 110 + i * 15
            page.insert_text((body, y), f"YA{i} Aciklama bu sutunda devam eder")
            if i < 7:
                for j in range(3):
                    page.insert_text((x + j * 55, y), f"X{j}{i}", fontsize=6)
        page.insert_text((x, 218), caption, fontsize=10)
        doc.save(pdf)


def test_columns_numbered_figure(tmp):
    """Şeklin küçük etiketleri ve açıklaması karşı sütunun metnini kesmez."""
    for i, caption in enumerate(("Figure 4. Steps", "Grafik 2. Veri", "Fig. 5 Results")):
        pdf = Path(tmp) / str(i) / "ornek.pdf"
        pdf.parent.mkdir()
        right = i == 1
        _illustration(pdf, caption, right)
        md, info = _convert(pdf, "--columns")
        assert info["column_order"] == [{"page": 1, "columns": 2}], md
        assert sorted(re.findall(r"X\d\d", md)) == [f"X{j}{k}" for j in range(3) for k in range(7)]
        assert _markers(md) == [f"YA{k}" for k in range(9)]
        if right:
            assert md.index("YA8") < md.index("X00") < md.index(caption), md
        else:
            assert md.index("X26") < md.index(caption) < md.index("YA0"), md


def test_columns_no_figure_guess(tmp):
    pdf = Path(tmp) / "ornek.pdf"
    _illustration(pdf, "Figure without a number", False)
    default, _ = _convert(pdf)
    md, info = _convert(pdf, "--columns")
    assert not info["column_order"] and md == default


def test_columns_clipped_frame(tmp):
    """Sayfa dışına taşan beyaz kenarlar sütunları kilitlemez. Gerçek bir yatay sınır korunur."""
    for wide in (False, True):
        pdf = Path(tmp) / str(wide) / "ornek.pdf"
        pdf.parent.mkdir()
        with pymupdf.open() as doc:
            page = doc.new_page()
            for x in (40, 180, 510):
                page.draw_line((x, -20), (x, 240), color=(1, 1, 1))
            for y in (90, 198, 240):
                page.draw_line((40, y), (510, y), color=(1, 1, 1))
            page.draw_line((40, 95), (510 if wide else 180, 95))
            expected = _columns(page, "P", [50, 330], 113)
            doc.save(pdf)
        md, info = _convert(pdf, "--advanced")
        assert not info["counts"]["tables"]
        assert _markers(md) == ([f"P{a}{k}" for k in range(5) for a in "AB"] if wide else expected), md


def _label_pair():
    def piece(x, y, size, text):
        return dict(x0=x, x1=x+5, base=y, size=size, y0=y-size, y1=y+1, spans=[{"text": text}])

    def row(parts):
        return {**{k: parts[0][k] for k in ("base", "size", "y0", "y1")}, "pieces": parts}

    upper = row([piece(x, 110, 10, "E") for x in (50, 80, 110)])
    lower = row([piece(x, 114, 7, str(i)) for i, x in enumerate((55, 85, 115))])
    return upper, lower


def test_columns_label_pairs(tmp):
    """Birleşen şekilden sonra gelen tablo yine doğru satırdan başlar."""
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import order_columns
    upper, lower = _label_pair()
    rows = [upper, lower, *_label_pair()]
    tables = [(2, 4, "depo")]
    out, _ = order_columns(rows, tables, [(40, 90, 130, 150)])
    assert tables == [(1, 3, "depo")] and out[1:] == rows[2:]
    assert [p["spans"][0]["text"] for p in out[0]["pieces"]] == list("E0E1E2")
    assert sorted(id(p) for r in rows for p in r["pieces"]) == sorted(id(p) for r in out for p in r["pieces"])


def test_columns_keep_uncertain_labels(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import order_columns
    for case in ("outside", "partial", "twice", "gap", "overlap", "size", "different"):
        upper, lower = _label_pair()
        boxes = [(40, 90, 130, 150)]
        if case == "outside":
            boxes = []
        elif case == "partial":
            boxes = [(40, 90, 110, 150)]
        elif case == "twice":
            upper["twice"] = ["E"]
        elif case == "gap":
            lower["pieces"][1]["x0"] += 2
        elif case == "overlap":
            lower["pieces"][1]["x0"] -= 2
        elif case == "size":
            lower["pieces"][1]["size"] = 10
        else:
            upper["pieces"][1]["spans"][0]["text"] = "Z"
        rows = [upper, lower]
        assert order_columns(rows, [], boxes) == (rows, 0), case


def test_columns_label_prefix(tmp):
    """İki satırlı açıklamanın ilk parçası içerik akışında en sonda olabilir."""
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import order_columns
    upper, lower = _label_pair()
    for row, word in ((upper, "Position"), (lower, "Embeddings")):
        row["pieces"].append({**row["pieces"][0], "x0": 12, "x1": 42, "spans": [{"text": word}]})
    out, _ = order_columns([upper, lower], [], [(10, 90, 130, 150)])
    assert [[p["spans"][0]["text"] for p in r["pieces"]] for r in out] == [
        ["Position"], ["Embeddings", *"E0E1E2"]]


def test_columns_alone_respects_table(tmp):
    pdf = Path(tmp) / "ornek.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        for x in (40, 280, 530):
            page.draw_line((x, 100), (x, 185))
        for y in range(100, 186, 17):
            page.draw_line((40, y), (530, y))
        _columns(page, "K", [50, 330], 112)
        doc.save(pdf)
    md, info = _convert(pdf, "--columns")
    assert not info["column_order"] and "tables" not in info["counts"]
    assert _markers(md) == [f"K{a}{k}" for k in range(5) for a in "AB"]


def _plot_row(y, *items, size=7):
    return dict(y0=y-size, y1=y+1, base=y, size=size, pieces=[
        dict(x0=x, x1=x+10, y0=y-size, y1=y+1, base=y, size=size, spans=[{"text": t}]) for x, t in items])


def _plot(y=0):
    return [_plot_row(y+100, (40, "30"), (140, "Kuzey")),
            _plot_row(y+120, (40, "20"), (140, "Güney")),
            _plot_row(y+140, (40, "10")),
            _plot_row(y+155, (60, "00"), (100, "01"), (140, "02"), (180, "03")),
            _plot_row(y+166, (110, "Saat"))]


def test_chart_stacked_labels(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import chart_rows, _text
    rows = _plot() + _plot(80) + [_plot_row(266, (40, "Grafik 1. Satışlar"), size=10)]
    for row in rows:
        row["column"] = 3
    out = chart_rows(rows, [], [(56, 90, 190, 240)])
    lines = [" ".join(_text(p) for p in r["pieces"]) for r in out]
    assert lines == ["00 01 02 03", "10", "20", "30", "Saat", "Kuzey", "Güney"] * 2 + ["Grafik 1. Satışlar"]
    assert all(r["column"] == 3 for r in out)
    assert sorted(id(p) for r in rows for p in r["pieces"]) == sorted(id(p) for r in out for p in r["pieces"])


def test_chart_mixed_table_order(tmp):
    """Okuma sırası değişince tablo listesi sayfadaki sıradan farklı olabilir."""
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import chart_rows
    rows = _plot() + [_plot_row(182, (40, "Şekil 1. Süre"))] + _plot()
    tables = [(8, 11, "sağ"), (6, 8, "sol")]
    out = chart_rows(rows, tables, [(55, 90, 189, 150)])
    assert tables == [(10, 13, "sağ"), (8, 10, "sol")]
    assert len(out) == 13 and out[8:] == rows[6:]


def test_chart_uncertain_layout(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import chart_rows
    for case in ("box", "gap", "title", "caption", "duplicate", "column", "table", "missing"):
        rows = _plot() + [_plot_row(180, (40, "Figure 1. Example"))]
        boxes, tables = [(55, 90, 190, 150)], []
        if case == "box":
            boxes = []
        elif case == "gap":
            rows[3]["pieces"][1]["x0"] += 15
        elif case == "title":
            rows[4] = _plot_row(166, (110, "123"))
        elif case == "caption":
            rows[-1] = _plot_row(180, (40, "Tablo 1. Örnek"))
        elif case == "duplicate":
            rows[0]["twice"] = ["30"]
        elif case == "column":
            rows[0]["column"] = 7
        elif case == "table":
            tables = [(0, 5)]
        else:
            rows.pop(2)
        assert chart_rows(rows, tables, boxes) == rows, case


def test_chart_pdf(tmp):
    pdf = Path(tmp) / "ornek.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        for x in (80, 120, 160, 200):
            page.draw_line((x, 90), (x, 160))
        for y in (90, 110, 130, 150, 160):
            page.draw_line((80, y), (200, y))
        for i in range(4):
            page.insert_text((76 + 40*i, 170), str(10+i), fontsize=7)
        for i in range(3):
            page.insert_text((68, 150 - 20*i), str(20+i), fontsize=7)
        page.insert_text((140, 110), "Kuzey", fontsize=7)
        page.insert_text((140, 130), "Guney", fontsize=7)
        page.insert_text((125, 182), "Saat", fontsize=7)
        page.insert_text((60, 204), "Grafik 1. Deneme")
        doc.save(pdf)
    old, _ = _convert(pdf)
    md, info = _convert(pdf, "--columns")
    assert info["chart_pages"] == [1]
    assert old != md and "10 11 12 13\n\n20 21 22\n\nSaat\n\nKuzey\n\nGuney\n\nGrafik 1." in md.replace("# ", ""), md


def test_diagram_parallel_lanes(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import chart_rows, _text
    rows = [_plot_row(70, (55, "Sol"), (110, "Sağ"), size=10),
            _plot_row(85, (55, "Başla"), (110, "Başla"))]
    rows += [_plot_row(100+12*i, (55, "Oku"), (110, "Yaz")) for i in range(9)]
    rows += [_plot_row(215, (20, "Şekil 1. İki süreç"), size=11)]
    out = chart_rows(rows, [], [])
    assert [_text(r["pieces"][0]) for r in out] == [
        "Sol", "Başla", *(["Oku"] * 9), "Sağ", "Başla", *(["Yaz"] * 9), "Şekil 1. İki süreç"]
    rows[4]["pieces"][0]["x0"] += 10
    assert chart_rows(rows, [], []) == rows


def test_diagram_dots(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from sutunlar import order_columns, _text
    rows = [_plot_row(50, (30, "Tek"), (50, "Tek"), (110, "Tek")), _plot_row(53, (80, "..."))]
    out, _ = order_columns(rows, [], [(20, 40, 130, 60)])
    assert len(out) == 1 and [_text(p) for p in out[0]["pieces"]] == ["Tek", "Tek", "...", "Tek"]
    rows[1] = _plot_row(53, (130, "..."))
    assert order_columns(rows, [], [(20, 40, 150, 60)])[0] == rows


def test_figure_prefix_requires_identical_tokens(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from pdf2md import figure_prefix
    words = "A1 A2 A3 A4 B1 B2 B3 B4 C1 C2 C3 C4".split()
    caption = "\nŞekil 3. Bağımsız sıralama denemesi\n"
    raw = " ".join(words) + caption + "Gövde"
    layout = " ".join(reversed(words)) + caption
    assert figure_prefix(raw, layout + "Başka") == layout + "Gövde"
    for bad in (layout.replace("A1", "A2"), layout.replace("A1", ""), layout.replace("A1", "1A"),
                layout.replace("Şekil 3", "Şekil 4"), layout.replace("C3", "C3 C3")):
        assert figure_prefix(raw, bad) is None


def test_figure_layout_rejects_losses(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from pdf2md import clean, compare, exact_layout_pages
    words = [f"Kutu{i:02d}" for i in range(15)]
    raw = " ".join(words) + "\nFigure 2. Examples\nBody text remains unchanged"
    layout = " ".join(reversed(words)) + raw[raw.index("\n"):]
    orders = [[(1, raw)]]
    for edit in (layout, layout.replace("Kutu07", ""), layout.replace("Kutu07", "Kutu08"),
                 layout.replace("unchanged", ""), layout.replace("Kutu02 Kutu01", "Kutu01 Kutu02")):
        b = clean(edit)
        previous = compare(orders, {}, b)
        matched = exact_layout_pages({1: layout}, orders, {}, b, "", False, previous)
        assert bool(matched) == (edit == layout), edit


def test_chart_report_range(tmp):
    sys.path.insert(0, str(_SCRIPTS))
    from pdf2md import valid_page_options

    def valid(pages):
        return valid_page_options({"chart_pages": pages}, lambda n: type(n) is int and 1 <= n <= 4)

    assert valid([1, 3]) and valid([])
    for pages in ([2, 2], [2, 1], [1, True], [5], ["1"], None, 1):
        assert not valid(pages)


def test_chart_verify_numbers(tmp):
    if not shutil.which("pdftotext"):
        return
    pdf = Path(tmp) / "ornek.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        for i in range(5):
            x, y = 85 + 65*i, 100 + 30*i
            page.draw_line((x, 88), (x, 233))
            page.draw_line((78, y), (360, y))
            page.insert_text((x-5, 247), str(10+i), fontsize=9)
            page.insert_text((57, y+3), str(60-10*i), fontsize=9)
        page.insert_text((240, 185), "Kuzey", fontsize=9)
        page.insert_text((240, 210), "Guney", fontsize=9)
        page.insert_text((182, 264), "Saat", fontsize=10)
        page.insert_text((45, 288), "Grafik 1. Saatlik veriler")
        doc.save(pdf)
    md, info = _convert(pdf, "--advanced")
    assert info["chart_pages"] == [1] and "20 30 40 50 60" in md
    path = pdf.parent / "md" / "ornek.md"
    for text in (md, md.replace("30 40", "30 49"), md.replace("Kuzey", ""), md.replace("11 12", "12 11")):
        path.write_text(text, encoding="utf-8")
        result = subprocess.run([sys.executable, _SCRIPTS / "pdf2md.py", "verify", path, pdf],
                                capture_output=True, encoding="utf-8")
        assert ("TAM EŞLEŞME" in result.stdout) == (text == md), result.stdout + result.stderr
        if text != md:
            assert "-bbox (grafik" not in result.stdout and "karakter" in result.stdout
