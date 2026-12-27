"""Sayı düzeltmelerini Tesseract sürümüne bağlı kalmadan sabit okumalarla sına."""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sayi_ocr
import yerel_ocr
from tarama_izgara import Grid


def _table(first="13/2", header="Adet", peers=("1369", "1371", "1374")):
    cells = [["Ürün", header], ["Kutu", first]] + [["Kutu", value] for value in peers]
    grid = Grid([0, 100, 200], list(range(0, 50 * (len(cells) + 1), 50)))
    boxes = {(r, 1): (110, y + 10, 170, y + 30) for r, y in enumerate(grid.ys[:-1]) if cells[r][1]}
    return yerel_ocr.ScannedTable(0, len(cells), grid, cells, set(), boxes)


def _read(table, second="1372", digits="1372", word="", *, fix=True):
    extra = []

    def read(bounds, box, timeout, *, mode="line"):
        assert 0 < timeout <= 3
        r = table.grid.ys.index(bounds[1])
        assert box == table.boxes[r, 1]
        if mode == "line":
            return second if r == 1 else table.cells[r][1]
        assert r == 1
        extra.append(mode)
        value = {"digits": digits, "word": word}[mode]
        if isinstance(value, Exception):
            raise value
        return value

    checks = yerel_ocr._check_numbers(read, [table], fix=fix)
    return checks[0], extra


def test_fix_numbers_keeps_evidence(tmp):
    """Yalnız açık seçenek ilk değeri değiştirir. Düşük güven ve iki özgün okuma korunur."""
    for first in ("13/2", "137/2"):
        table = _table(first, header="MİKTAR")
        table.uncertain.add((1, 1))
        original, calls = _read(table, fix=False)
        assert not calls and table.cells[1][1] == first
        assert original == dict(row=2, column=2, status="different", first=first, second="1372")
        result, calls = _read(table)
        assert calls == ["digits"] and table.cells[1][1] == "1372"
        assert result == dict(original, corrected="1372", support="second")
        assert table.uncertain == {(1, 1)}


def test_fix_numbers_word_confirmation(tmp):
    """İki okuma da eğik çizgi içeriyorsa serbest sözcük okuması ayrıca doğrulamalı."""
    for word in ("", "1793", "17/92", yerel_ocr.OcrError("süre"), "1792"):
        table = _table("17/92", header="Quantity")
        check, calls = _read(table, "1/92", "1792", word)
        assert calls == ["digits", "word"]
        if word == "1792":
            assert check["corrected"] == table.cells[1][1] == "1792" and check["support"] == "word"
            assert check["first"] == "17/92" and check["second"] == "1/92"
        else:
            assert "corrected" not in check and "support" not in check and table.cells[1][1] == "17/92"


def test_fix_numbers_requires_agreement(tmp):
    """Farklı rakamlar, eksik okuma veya rakam kısıtının kaldırdığı işaretler kanıt değildir."""
    for second, digits in (("1372", "1342"), ("1382", "1382"), ("1372", "13 72"), ("1372", ""),
                           ("1372", yerel_ocr.OcrError("süre")), ("1373", "1372"), ("-1372", "1372"),
                           ("13/2", "1372"), ("", "1372"), ("1372", "01372"), ("1/32", "1372")):
        table = _table()
        check, calls = _read(table, second, digits, "1372")
        assert "word" not in calls and "corrected" not in check and table.cells[1][1] == "13/2"


def test_fix_numbers_protects_other_formats(tmp):
    """Tarihler, kesirler, kodlar ve diğer işaretler ek okumaya girmemeli."""
    for header in ("Tarih", "Kesir", "Dosya No", "Kod", "Ürün Adedi / Koli", "Tutar", ""):
        table = _table(header=header)
        check, calls = _read(table)
        assert not calls and "corrected" not in check
    for first in ("1372", "13/2/24", "01/2", "-13/2", "1/2", "13,2", "13.2", "K13/2", "13/2 TL"):
        table = _table(first)
        check, calls = _read(table, second="1373" if first == "1372" else "1372")
        assert "corrected" not in check and table.cells[1][1] == first
    for first, digits in (("17/03", "1703"), ("1/12", "1712"), ("5/2026", "572026"), ("2026/3", "202673")):
        table = _table(first, peers=(digits,) * 3)
        check, calls = _read(table, digits, digits)
        assert not calls and "corrected" not in check
    for peers in (("11/2", "13/3", "14/4"), ("1371", "1373", "1374", "1/2"),
                  ("1371", "1373", "1374", "1375", "1376", "1377", "15/2"),
                  ("1000", "1001"), ("1371", "1373", "1374", "5,0"), ("1200", "1300", "14000")):
        table = _table(peers=peers)
        check, calls = _read(table)
        assert not calls and "corrected" not in check


def test_fix_numbers_requires_similar_boxes(tmp):
    """Benzer olmayan yazı boyu, birleşik hücre ve düşük güvenli örneklerde değişiklik yapılmaz."""
    for pos in ((0, 1), (1, 1), (2, 1)):
        table = _table()
        table.grid.spans[pos] = (2, 1)
        check, calls = _read(table)
        assert not calls and "corrected" not in check
    for pos in ((0, 1), (2, 1)):
        table = _table()
        table.uncertain.add(pos)
        check, calls = _read(table)
        assert not calls and "corrected" not in check
    for box in ((110, 60, 160, 80), (110, 60, 170, 85)):
        table = _table()
        table.boxes[1, 1] = box
        check, calls = _read(table)
        assert not calls and "corrected" not in check


def test_fix_numbers_shares_page_budget(tmp):
    """Kısıtlı ve serbest okumalar sayfa sınırını aşamaz."""
    for limit, expected in ((4, []), (5, ["digits"]), (6, ["digits", "word"])):
        table = _table("17/92")
        with patch.object(yerel_ocr, "_MAX_CHECKS", limit):
            check, calls = _read(table, "1/92", "1792", "1792")
        assert calls == expected and ("corrected" in check) == (limit == 6)
    table = _table("17/92")
    check = dict(row=2, column=2, status="different", first="17/92", second="1/92")
    with patch.object(sayi_ocr.time, "monotonic", side_effect=[1, 3]), \
            patch("builtins.print", return_value="1792") as read:
        sayi_ocr.correct_integers([table], [check], read, deadline=2)
    read.assert_called_once_with(table.bounds(1, 1), table.boxes[1, 1], 1)
    assert "corrected" not in check and table.cells[1][1] == "17/92"


def test_fix_numbers_table_isolation(tmp):
    """Aynı konumdaki iki hücrenin sütun bilgisi ve raporu birbirine karışmaz."""
    left, right = _table(header="Tarih"), _table()
    right.uncertain.add((1, 1))

    def read(bounds, box, timeout, *, mode="line"):
        r = right.grid.ys.index(bounds[1])
        return "1372" if r == 1 else right.cells[r][1]

    checks = yerel_ocr._check_numbers(read, [left, right], fix=True)
    assert left.cells[1][1] == "13/2" and right.cells[1][1] == "1372"
    assert [c["table"] for c in checks if "corrected" in c] == [2]


def test_fix_numbers_report_rules(tmp):
    """Özgün verilerle çelişen veya gerekçesi eksik düzeltme kabul edilmez."""
    check, _ = _read(_table())
    assert sayi_ocr.valid_correction(check)
    for key, value in (("row", True), ("row", 1), ("row", "2"), ("first", None), ("first", "1372"),
                       ("second", "1373"), ("corrected", 1372), ("corrected", "01372"), ("support", []),
                       ("status", "match"), ("support", "word")):
        assert not sayi_ocr.valid_correction({**check, key: value})
