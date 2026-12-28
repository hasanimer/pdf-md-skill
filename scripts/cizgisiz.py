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


def _cells(parts, size, gap=1.3):
    """Sözcük aralığı ile sütun aralığını yazı boyuna göre ayır."""
    cells = []
    for left, right, text in sorted(parts):
        if not text.strip():
            continue
        # İki bağımsız tutarı dar bir aralık yüzünden tek değer yapma.
        # Ortak bir sütun boşluğu yoksa _grid tüm adayı geri çevirir.
        if (cells and left - cells[-1].right < gap * size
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


def _grid(rows, *, ruled=False, header_rows=1):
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
    data = [[] for _ in header]
    for index, row in enumerate(rows[1:], 1):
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
            if index >= header_rows:
                data[previous].append(cell)

    numeric = False
    intervals = []
    for column, values in zip(columns, data):
        if not values or not any(max(axis) - min(axis) <= tolerance
                                 for axis in zip(*(c.anchors() for c in column))):
            return None
        # Yan yana dizilmiş paragraflar, madde listeleri ve noktalı içindekiler tablo değildir.
        if any(len(c.text.split()) > (9 if ruled else 5) or ".." in c.text or "…" in c.text
               or c.text.endswith(("?", "!")) for c in column) or any(c.text.endswith(".") for c in column[1:]):
            return None
        if ruled and any(re.search(r"\d\s+\d", c.text) for c in values):
            return None  # tek parçada iki ayrı sayı olabilir
        numbers = [c for c in values if not ruled or c.text not in ("-", "–", "—")]
        if len(numbers) >= 2 and len(column) * 2 > len(rows) and all(_number(c.text) for c in numbers):
            numeric = True
        intervals.append((min(c.left for c in column), max(c.right for c in column)))
    gap = (0.55 if ruled else 1) * size
    if not numeric or any(b[0] - a[1] < gap for a, b in zip(intervals, intervals[1:])):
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


def horizontal_bands(rules, boxes, pieces):
    """Üst, başlık altı ve alt çizgisi aynı genişlikte olan bağımsız alanlar."""
    groups = []
    for y, left, right in sorted(rules, key=lambda r: r[0]):
        if right - left < 50:
            continue
        for x0, x1, marks in groups:
            if abs(left - x0) <= 1 and abs(right - x1) <= 1:
                if y - marks[-1] > 3:
                    marks.append(y)
                break
        else:
            groups.append((left, right, [y]))
    groups = [group for group in groups if len(group[2]) >= 3]
    if len(groups) > 64:
        return []
    bands = []
    for a, b, marks in groups:
        # Arada boş bir şerit varsa aynı genişlikteki iki tabloyu birleştirme.
        bases = sorted(p["base"] for p in pieces if a <= p["x0"] < b)
        start = cursor = 0
        for i, y in enumerate(marks):
            while cursor < len(bases) and bases[cursor] <= y:
                cursor += 1
            if i + 1 == len(marks) or cursor == len(bases) or bases[cursor] >= marks[i + 1]:
                if i - start >= 2:
                    bands.append((a, b, marks[start:i + 1]))
                start = i + 1
    if len(bands) > 64:
        return []
    result = []
    for a, b, marks in bands:
        top, bottom = marks[0], marks[-1]
        if any(a < x1 and b > x0 and top < y1 and bottom > y0 for x0, y0, x1, y1 in boxes):
            continue
        if any(other is not marks and a < x1 and b > x0 and top < other[-1] and bottom > other[0]
               for x0, x1, other in bands):
            continue
        result.append((a, b, marks))
    return sorted(result, key=lambda band: (band[2][0], band[0]))


def horizontal_grid(rows, left, right, marks):
    """Çizgiler satır gruplarını ayırabilir. Her veri satırını kendi tabanından bul."""
    if not 3 <= len(rows) <= 5000:
        return None
    lines = []
    for row in rows:
        parts = [(p["x0"], p["x1"], "".join(s["text"] for s in p["spans"])) for p in row["pieces"]]
        cells = _cells(parts, row["size"], gap=0.65)
        middle = (row["y0"] + row["y1"]) / 2
        if not cells or cells[0].left < left - 0.5 or cells[-1].right > right + 0.5:
            return None
        lines.append(_Row(min(middle, row["base"]), max(middle, row["base"]), row["size"], cells))
    if not _header(lines[0]) or len(rows) * len(lines[0].cells) > 10000:
        return None
    if any(b.top <= a.bottom or b.top - a.bottom > 3 * a.size for a, b in zip(lines, lines[1:])):
        return None
    # Her çizgi bir satır aralığında olmalı. Satırın içinden geçen çizgi güvenilir değil.
    separators = {}
    i = 1
    for y in marks[1:-1]:
        while i < len(lines) and lines[i].top <= y:
            i += 1
        if i == len(lines) or y <= lines[i - 1].bottom or i in separators:
            return None
        separators[i] = y
    if (lines[0].top <= marks[0] or lines[-1].bottom >= marks[-1]
            or lines[0].top - marks[0] > 2 * lines[0].size or marks[-1] - lines[-1].bottom > 2 * lines[-1].size):
        return None
    head = min(separators)
    if head > 2 or len(lines) - head < 2:
        return None
    if any(len(row.cells) < 2 or not any(_number(c.text) or c.text in ("-", "–", "—") for c in row.cells)
           for row in lines[head:]):
        return None
    grid = _grid(lines, ruled=True, header_rows=head)
    if not grid:
        return None
    xs, ys = grid
    xs[0], xs[-1] = min(left, min(row.cells[0].left for row in lines)), right
    ys[0], ys[-1] = marks[0], marks[-1]
    for i, y in separators.items():
        ys[i] = y
    # İkinci başlık satırını ayrı tut. Sütunlara eklemek kaynak metnin sırasını değiştirir.
    return xs, ys
