"""Çizgisiz tablolar için metin parçalarının veya OCR sözcüklerinin hizasından sınır çıkar."""
import re
from statistics import median
from typing import NamedTuple

from tarama_izgara import Grid


class _Cell(NamedTuple):
    left: float
    right: float
    text: str

    def anchors(self):
        return self.left, (self.left + self.right) / 2, self.right


class _Row(NamedTuple):
    top: float
    bottom: float
    size: float
    cells: list[_Cell]


def _cells(parts, size):
    """Sözcük aralığı ile sütun aralığını yazı boyuna göre ayır."""
    cells = []
    for left, right, text in sorted(parts):
        if not text.strip():
            continue
        # İki bağımsız tutarı dar bir aralık yüzünden tek değer yapma.
        # Ortak bir sütun boşluğu yoksa _grid tüm adayı geri çevirir.
        if (cells and left - cells[-1].right < 1.3 * size
                and not (_number(cells[-1].text) and _number(text))):
            prev = cells.pop()
            left, right, text = prev.left, max(right, prev.right), prev.text + " " + text
        cells.append(_Cell(left, right, text.strip()))
    return cells


_UNIT = r"(?:[$€₺%]|TL|TRY|USD|EUR)?"
_NUMBER = re.compile(_UNIT + r"[+−(–-]?\d[\d.,/:]*\)?" + _UNIT, re.I)


def _number(text):
    return _NUMBER.fullmatch("".join(text.split()))


def _header(row):
    return 2 <= len(row.cells) <= 24 and all(
        any(ch.isalpha() for ch in cell.text) and not _number(cell.text)
        and len(cell.text.split()) <= 4 and not cell.text.endswith(("?", "!", ":"))
        for cell in row.cells)


def _bounds(intervals, pad):
    dividers = [(a[1] + b[0]) / 2 for a, b in zip(intervals, intervals[1:])]
    return [intervals[0][0] - pad, *dividers, intervals[-1][1] + pad]


def _grid(rows):
    """Her sütun boyunca aynı hizayı ve metnin kesmediği ortak bir boşluğu ara."""
    header = rows[0].cells
    # Yan yana iki tablonun tekrarlanan başlığını tek tablo sayma.
    labels = [c.text.casefold() for c in header]
    if any(labels[i:] == labels[:-i] for i in range(2, len(labels) // 2 + 1)):
        return None
    size = median(row.size for row in rows)
    tolerance = 0.55 * size
    columns = [[c] for c in header]
    anchors = [cell.anchors() for cell in header]
    for row in rows[1:]:
        previous = -1
        for cell in row.cells:
            # Boş hücreden sonra gelen değeri sola kaydırma. İki olası konum da belirsizdir.
            positions = cell.anchors()
            matches = [i for i, points in enumerate(anchors)
                       if any(abs(a - b) <= tolerance for a, b in zip(points, positions))]
            if len(matches) != 1 or matches[0] <= previous:
                return None
            previous = matches[0]
            columns[previous].append(cell)

    numeric = False
    intervals = []
    for column in columns:
        if len(column) < 2 or not any(max(axis) - min(axis) <= tolerance
                                     for axis in zip(*(c.anchors() for c in column))):
            return None
        # Yan yana dizilmiş paragraflar, madde listeleri ve noktalı içindekiler tablo değildir.
        if any(len(c.text.split()) > 5 or ".." in c.text or "…" in c.text
               or c.text.endswith(("?", "!")) for c in column) or any(c.text.endswith(".") for c in column[1:]):
            return None
        if len(column) >= 3 and len(column) * 2 > len(rows) and all(_number(c.text) for c in column[1:]):
            numeric = True
        intervals.append((min(c.left for c in column), max(c.right for c in column)))
    if not numeric or any(b[0] - a[1] < size for a, b in zip(intervals, intervals[1:])):
        return None
    return _bounds(intervals, size / 2), _bounds([(r.top, r.bottom) for r in rows], size / 2)


def _grids(rows):
    result = []
    start = total = 0
    while start + 2 < len(rows):
        head = rows[start]
        if not _header(head):
            start += 1
            continue
        stop = start + 1
        while stop < len(rows):
            prev, row = rows[stop - 1], rows[stop]
            if (not row.cells or row.top <= prev.bottom or row.top - prev.bottom > 4 * head.size
                    or len(row.cells) >= len(head.cells) and _header(row)):
                break
            if len(row.cells) == 1:
                # Açıklaması boş bir tutar tek başına kalabilir. Daha uzaktaki
                # sayfa numarasını ekleme. Sütun hizasını _grid denetler.
                if not _number(row.cells[0].text):
                    break
                if stop > start + 1 and row.top - prev.top > 1.3 * (prev.top - rows[stop - 2].top):
                    break
            stop += 1
        count = (stop - start) * len(head.cells)
        if stop - start >= 3 and count <= 10000:
            grid = _grid(rows[start:stop])
            if grid:
                total += count
                if total > 10000 or len(result) >= 64:
                    return []
                result.append((start, stop, *grid))
        start = stop
    return result


def text_grids(rows, ruled=()):
    """page_rows sırasıyla (ilk satır, bitiş hariç, sütun ve satır sınırları) listesi."""
    lines = []
    for row in rows:
        # Çizgili tablonun kendisi ve yanındaki metin yeni bir aday oluşturmasın.
        if any(y0 <= row["base"] <= y1 for _, y0, _, y1 in ruled):
            lines.append(_Row(row["base"], row["base"], row["size"], []))
            continue
        parts = [(p["x0"], p["x1"], "".join(s["text"] for s in p["spans"])) for p in row["pieces"]]
        # Satırın font kutusu komşusuyla örtüşebilir. ruled_table merkez ve tabanı denetler.
        middle = (row["y0"] + row["y1"]) / 2
        top, bottom = sorted((middle, row["base"]))
        lines.append(_Row(top, bottom, row["size"], _cells(parts, row["size"])))
    return _grids(lines)


def scan_grids(lines, width, height):
    """Tesseract sözcükleri sütun sütun verebilir. Satırları konumlarından yeniden kur."""
    if not lines:
        return []
    groups = []
    for mid, word in sorted(((w[1] + w[3]) / 2, w) for words in lines.values() for w in words):
        if not groups or mid - center > 0.5 * (word[3] - word[1]):
            groups.append([])
            center = mid
        groups[-1].append(word)
    rows = []
    for words in groups:
        size = 1.25 * median(w[3] - w[1] for w in words)
        cells = _cells(((w[0], w[2], w[4]) for w in words), size)
        rows.append(_Row(min(w[1] for w in words), max(w[3] for w in words), size, cells))
    result = []
    for start, stop, xs, ys in _grids(rows):
        xs, ys = list(map(round, xs)), list(map(round, ys))
        xs[0], xs[-1] = max(0, xs[0]), min(width, xs[-1])
        ys[0], ys[-1] = max(0, ys[0]), min(height, ys[-1])
        if all(ys[i] < row.top and row.bottom < ys[i + 1] for i, row in enumerate(rows[start:stop])):
            result.append(Grid(xs, ys))
    return result
