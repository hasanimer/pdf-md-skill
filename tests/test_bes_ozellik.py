"""Tek --advanced komutunda yalnız Tesseract'ın yanıtlarını sabitle."""
import csv
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pymupdf
from openpyxl import load_workbook
from PIL import Image, ImageDraw

from test_sutunlar import _columns, _markers


def test_advanced_mixed_document(tmp):
    """İki sütunun ardından gelen soluk, eğik, çizgisiz tabloda sayı üç çıktıda da düzeltilir."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import pdf2md, yerel_ocr

    source, out = Path(tmp) / "karma.pdf", Path(tmp) / "sonuc"
    rows = [("Depo", "Adet"), ("Bursa", "1372"), ("Ankara", "1373"), ("Van", "1374"), ("Ege", "1375")]
    # Yazı izlerini sabit kutularla çiz. PDF görüntüleme, eğim ve kontrast düzeltme gerçekten çalışır.
    image = Image.new("L", (800, 600), 240)
    draw = ImageDraw.Draw(image)
    words = ["level page_num block_num par_num line_num word_num left top width height conf text".replace(" ", "\t")]
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            x, y = 120 + 360 * c, 120 + 70 * r
            draw.rectangle((x, y, x + 114, y + 19), 180)
            first = "13/2" if value == "1372" else value
            words.append(f"5\t1\t1\t1\t{r + 1}\t{c + 1}\t{x}\t{y}\t115\t20\t96\t{first}")
    scan = io.BytesIO()
    image.rotate(2, Image.Resampling.BICUBIC, fillcolor=240).save(scan, "PNG")
    with pymupdf.open() as doc:
        order = _columns(doc.new_page(), "P", [45, 320], 110)
        page = doc.new_page(width=192, height=144)  # 300 dpi'da 800 × 600
        page.insert_image(page.rect, stream=scan.getvalue())
        doc.save(source)

    answers = ["\n".join(words), "1372", "1373", "1374", "1375", "1372"]
    with patch.object(sys, "argv", ["pdf2md", "convert", str(source), str(out), "--advanced"]), \
            patch.object(yerel_ocr, "_tesseract", return_value="tesseract"), \
            patch.object(yerel_ocr, "_run", side_effect=answers):
        pdf2md.main()

    report = json.loads((out / "karma.rapor.json").read_text(encoding="utf-8"))
    assert report["column_order"] == [{"page": 1, "columns": 2}]
    assert report["borderless_table_pages"] == report["ocr_table_pages"] == [2]
    enhancement, = report["scan_enhancements"]
    assert enhancement["contrast_stretched"] and abs(enhancement["rotation_degrees"] + 2) < 0.2
    assert report["ocr_number_checks"][0] == dict(page=2, row=2, column=2, status="different",
                                                   first="13/2", second="1372", corrected="1372", support="second")
    md = (out / "karma.md").read_text(encoding="utf-8")
    assert _markers(md) == order and md.index(order[-1]) < md.index("<!-- s. 2 -->") < md.index("| Depo |")
    assert "13/2" not in md and all(md.count(f"| {a} | {b} |") == 1 for a, b in rows)
    with (out / "karma-tablo-001.csv").open(encoding="utf-8-sig", newline="") as stream:
        assert list(map(tuple, csv.reader(stream))) == rows
    sheet = load_workbook(out / "karma.xlsx").active
    assert list(sheet.values) == rows
    assert "13/2" in sheet["B2"].comment.text and "1372" in sheet["B2"].comment.text
