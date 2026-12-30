"""Excel ve CSV dosyalarını bağımsız okuyucularla denetle."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pymupdf
from openpyxl import load_workbook


_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _export(blocks, mode="both", checks=()):
    sys.path.insert(0, str(_SCRIPTS))
    from tablo_disa_aktar import export_tables
    return export_tables("liste", blocks, mode, {"ocr_number_checks": checks})


def _csv_rows(data):
    assert data.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True))


def _run(*args, ok=True):
    result = subprocess.run([sys.executable, _SCRIPTS / "pdf2md.py", *args], capture_output=True, encoding="utf-8")
    text = result.stdout + result.stderr
    assert (result.returncode == 0) == ok and "Traceback" not in text, text
    return text


def _example(tmp):
    """İki sayfada yinelenen başlık ve her birinde 2×2 birleşik hücre."""
    pdf = Path(tmp) / "liste.pdf"
    with pymupdf.open() as doc:
        for n, top in enumerate((650, 60), 1):
            page = doc.new_page()
            for dy in (0, 30, 60, 90):
                page.draw_line((360 if dy == 60 else 60, top + dy), (510, top + dy))
            for x in (60, 210, 360, 510):
                page.draw_line((x, top), (x, top + (30 if x == 210 else 90)))
            for j, title in enumerate(("Depo", "Kalem", "Kod")):
                page.insert_text((70 + 150 * j, top + 20), title)
            page.insert_text((70, top + 50), f"A|B & <{n}>", fontname="hebo")
            page.insert_text((370, top + 50), f"000{n}")
            page.insert_text((370, top + 80), f"=1+{n}")
        doc.save(pdf)
    return pdf, Path(tmp) / "sonuc"


def test_export_joined_tables(tmp):
    """Aktarım sayfa işaretlerini ayıklar, yinelenen başlığı ve birleşimleri doğru yere taşır."""
    pdf, out = _example(tmp)
    _run("convert", pdf, out, "--advanced")
    report = json.loads((out / "liste.rapor.json").read_text(encoding="utf-8"))
    assert report["table_exports"] == [dict(page=1, last_page=2, rows=5, columns=3, ocr=False,
                                            sheet="Tablo 001", csv="liste-tablo-001.csv")]
    assert set(report["export_sha256"]) == {"liste.xlsx", "liste-tablo-001.csv"}
    for name, digest in report["export_sha256"].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    md = (out / "liste.md").read_text(encoding="utf-8")
    assert md.count("<!-- s. 2 -->") == 1 and md.count("rowspan=") == 2 and "&lt;2&gt;" in md, md
    book = load_workbook(out / "liste.xlsx")
    assert book.sheetnames == ["Tablo 001"]
    sheet = book.active
    assert {str(area) for area in sheet.merged_cells.ranges} == {"A2:B3", "A4:B5"}
    assert list(sheet.values) == [("Depo", "Kalem", "Kod"), ("A|B & <1>", None, "0001"), (None, None, "=1+1"),
                                  ("A|B & <2>", None, "0002"), (None, None, "=1+2")]
    assert _csv_rows((out / "liste-tablo-001.csv").read_bytes()) == [
        ["Depo", "Kalem", "Kod"], ["A|B & <1>", "", "0001"], ["", "", "'=1+1"],
        ["A|B & <2>", "", "0002"], ["", "", "'=1+2"]]
    _run("verify", out / "liste.md", pdf)


def test_export_formula_and_text(tmp):
    """Excel her hücreyi metin olarak okur. CSV formül öneklerini işaretler ve ayraçları korur."""
    safe = ["Şubat", "000123", "-5", "-1,25", "-0.50", "a,b", 'ab"c', "iki\nsatır", "https://example.org", "🧾"]
    formulas = ["=1+1", "+12", "-1+2", "@A1", "  \t=1", "\u2009\ufeff+1", "\u200b=1", "＠A1", "－1+2", "＝1+1"]
    files, _ = _export([dict(page=1, last=1, kind="table", exports=[([safe, formulas], {})])])
    sheet = load_workbook(io.BytesIO(files["liste.xlsx"])).active
    assert list(sheet.values) == [tuple(safe), tuple(formulas)]
    assert all(cell.data_type == "s" and cell.number_format == "@" and not cell.hyperlink
               for row in sheet for cell in row)
    assert _csv_rows(files["liste-tablo-001.csv"]) == [safe, ["'" + value for value in formulas]]


def test_export_ocr_notes(tmp):
    """Aynı sayfadaki farklı tabloların ve birleştirilmiş taramaların notları birbirine karışmaz."""
    rows = [["Adet", "Kod"], ["1372", "001"]]
    layout = {"parts": [{"page": 4, "data_rows": 1}, {"page": 5, "data_rows": 1}]}
    blocks = [dict(page=3, last=3, kind="ocr", exports=[(rows, {}), (rows, {})]),
              dict(page=4, last=5, kind="ocr", exports=[(rows + rows[1:], layout)])]
    checks = [dict(page=3, table=1, row=2, column=1, status="match"),
              dict(page=3, table=2, row=2, column=1, status="skipped"),
              dict(page=4, row=2, column=2, status="unreadable"),
              dict(page=5, row=2, column=1, status="different", first="13/2", second="1372", corrected="1372")]
    files, records = _export(blocks, checks=checks)
    assert sorted(files) == [f"liste-tablo-{n:03}.csv" for n in range(1, 4)] + ["liste.xlsx"]
    book = load_workbook(io.BytesIO(files["liste.xlsx"]))
    assert book.sheetnames == [record["sheet"] for record in records] == ["Tablo 001", "Tablo 002", "Tablo 003"]
    a, b, c = book.worksheets
    assert not a["A2"].comment and "atlandı" in b["A2"].comment.text
    assert not c["A2"].comment and "okunamadı" in c["B2"].comment.text
    assert c["A3"].comment.author == "PDFMotor-MD"
    note = c["A3"].comment.text
    assert "sayfa 5, satır 2" in note and "13/2" in note and "1372" in note and "Düzeltme" in note
    assert c["A3"].value == _csv_rows(files["liste-tablo-003.csv"])[2][0] == "1372"


def test_export_excel_limits(tmp):
    """Excel sınırını aşan UTF-16 metni sessizce kesme. CSV tek başına tam değeri verir."""
    long_cell = "x" * 32766 + "🧾"
    blocks = [dict(page=1, last=1, kind="table", exports=[([["Ad"], [long_cell]], {})])]
    try:
        _export(blocks)
    except ValueError as exc:
        assert "satır 2" in str(exc) and "CSV" in str(exc)
    else:
        raise AssertionError("Excel sınırında sessizce metin kesildi")
    files, _ = _export(blocks, mode="csv")
    assert _csv_rows(files["liste-tablo-001.csv"])[1] == [long_cell]


def test_export_mode_change(tmp):
    """Biçim değişince önceki dosyalar, filtre son tabloyu kaldırınca tüm dışa aktarımlar temizlenir."""
    pdf, out = _example(tmp)
    _run("convert", pdf, out, "--export-tables", "both")
    assert sorted(p.name for p in out.glob("*.csv")) == ["liste-tablo-001.csv", "liste-tablo-002.csv"]
    _run("convert", pdf, out, "--advanced", "--export-tables", "xlsx")
    assert not list(out.glob("*.csv")) and (out / "liste.xlsx").is_file()
    _run("convert", pdf, out, "--export-tables", "csv", "--drop", "000[12]")
    assert not list(out.glob("*.csv")) and not (out / "liste.xlsx").exists()
    report = json.loads((out / "liste.rapor.json").read_text(encoding="utf-8"))
    assert report["table_exports"] == [] and report["export_sha256"] == {}


def test_export_changed_files(tmp):
    """Kişisel veya elle düzenlenmiş tablo dosyalarının üzerine yazma. Değişiklikleri denetimde de bildir."""
    pdf, out = _example(tmp)
    out.mkdir()
    xlsx = out / "liste.xlsx"
    xlsx.write_bytes(b"kisisel")
    _run("convert", pdf, out, "--export-tables", "both", ok=False)
    assert list(out.iterdir()) == [xlsx] and xlsx.read_bytes() == b"kisisel"
    xlsx.rename(out / "kisisel.xlsx")
    _run("convert", pdf, out, "--export-tables", "both")
    for path in (xlsx, out / "liste-tablo-002.csv"):
        original = path.read_bytes()
        path.write_bytes(b"elle duzenleme")
        before = {p.name: p.read_bytes() for p in out.iterdir()}
        assert path.name in _run("verify", out / "liste.md", pdf, ok=False)
        assert path.name in _run("convert", pdf, out, "--tables", ok=False)
        assert before == {p.name: p.read_bytes() for p in out.iterdir()}
        path.write_bytes(original)


def test_export_missing_or_linked_file(tmp):
    """Eksik dosyayı bildir. Bağlantının hedefi özgün içerikle eşleşse bile onu değiştirme."""
    pdf, out = _example(tmp)
    _run("convert", pdf, out, "--advanced")
    md, path = out / "liste.md", out / "liste-tablo-001.csv"
    saved = Path(tmp) / "kopya.csv"
    path.rename(saved)
    assert path.name in _run("verify", md, pdf, ok=False)
    if os.name == "nt":
        return
    path.symlink_to(saved)
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    assert path.name in _run("verify", md, pdf, ok=False)
    for options in (["--advanced"], ["--tables"]):
        assert path.name in _run("convert", pdf, out, *options, ok=False)
        assert path.is_symlink() and before == {p.name: p.read_bytes() for p in out.iterdir()}


def test_export_invalid_manifest(tmp):
    """Bozuk raporla bir dosyayı doğrulama veya eski çıktı sayıp silme."""
    pdf, out = _example(tmp)
    _run("convert", pdf, out, "--advanced")
    path = out / "liste.rapor.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    personal = out / "kisisel.csv"
    personal.write_bytes(b"ozel")
    extra = {**original["export_sha256"], personal.name: hashlib.sha256(personal.read_bytes()).hexdigest()}
    for change in ({"table_exports": []}, {"export_sha256": {}},
                   {"files": sorted([*original["files"], personal.name]), "export_sha256": extra}):
        path.write_text(json.dumps({**original, **change}), encoding="utf-8")
        before = {p.name: p.read_bytes() for p in out.iterdir()}
        assert "rapor bozuk" in _run("verify", out / "liste.md", pdf, ok=False)
        assert "rapor bozuk" in _run("convert", pdf, out, "--tables", ok=False)
        assert before == {p.name: p.read_bytes() for p in out.iterdir()}
