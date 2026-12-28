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


def _aligned(cells, tolerance):
    return any(max(v) - min(v) <= tolerance for v in zip(*(c.anchors() for c in cells)))


def _repeated(header):
    labels = [c.text.casefold() for c in header]
    return any(labels[i:] == labels[:-i] for i in range(2, len(labels) // 2 + 1))


def _grid(rows, *, ruled=False, header_rows=1):
    """Her sütun boyunca aynı hizayı ve metnin kesmediği ortak bir boşluğu ara."""
    header = rows[0].cells
    # Yan yana iki tablonun tekrarlanan başlığını tek tablo sayma.
    if _repeated(header):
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
        if not values or not _aligned(column, tolerance):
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


def split_gaps(piece):
    """Gerçek harf sınırlarında kes. Rakam sayısından sütun genişliği tahmin etme."""
    if not piece.get("gaps"):
        return [piece]
    spans = piece["spans"]
    start = offset = 0
    left = piece["x0"]
    parts = []
    last = len(spans) - 1, len(spans[-1]["text"]), piece["x1"], None
    for end, stop, right, following in [*piece["gaps"], last]:
        if right <= left:
            return [piece]
        section = []
        for index in range(start, end + 1):
            span = spans[index]
            text = span["text"][offset if index == start else 0:stop if index == end else None]
            if text:
                section.append({**span, "text": text})
        if not any(s["text"].strip() for s in section):
            return [piece]
        parts.append({**piece, "gaps": [], "x0": left, "x1": right, "spans": section})
        start, offset, left = end, stop, following
    return parts


def _group_span(cell, centers, first, tol):
    """Kısa başlık ortalanır, geniş başlık kapsadığı değerlerin üzerine taşabilir."""
    hits = []
    for a in range(first, len(centers)):
        for b in range(a + 1, len(centers)):
            if ((a > first and centers[a - 1] >= cell.left)
                    or (b + 1 < len(centers) and centers[b + 1] <= cell.right)):
                continue
            covers = cell.left <= centers[a] and centers[b] <= cell.right
            if abs((centers[a] + centers[b]) / 2 - cell.anchors()[1]) <= (2 * tol if covers else tol):
                hits.append((a, b))
    if len(hits) != 1:
        return None
    a, b = hits[0]
    # Tek bir alt sütunun üstüne de sığan kısa başlık ortak olmayabilir.
    if any(abs(cell.anchors()[1] - centers[j]) <= tol
           and centers[j - 1] < cell.left and cell.right < centers[j + 1] for j in range(a + 1, b)):
        return None
    return a, b


def _measurements(data, width, tol):
    """En az iki tam satırdan konumları al. Boşluk varsa sonraki değer sola kaymasın."""
    complete = [row for row in data if len(row) == width]
    if len(complete) < 2:
        return None
    label = int(not _number(complete[0][0].text) and complete[0][0].text not in ("-", "–", "—"))
    if width - label < 2:
        return None
    # İlk sütun yöntem adıysa girinti olabilir. Başka bir sütunla çakışamaz.
    values = [[] for _ in range(width)]
    anchors = [cell.anchors() for cell in complete[0]]
    for cells in data:
        if label:
            name = cells[0].text
            if (not any(ch.isalpha() for ch in name) or len(name.split()) > 9 or ".." in name
                    or "…" in name or name.endswith(("?", "!")) or len(cells) < 2):
                return None
            values[0].append(cells[0])
        previous = label - 1
        for cell in cells[label:]:
            if (cell.text not in ("-", "–", "—") and not _number(cell.text)) or re.search(r"\d\s+\d", cell.text):
                return None
            hits = [j for j in range(label, width)
                    if any(abs(a - b) <= tol for a, b in zip(anchors[j], cell.anchors()))]
            if len(hits) != 1 or hits[0] <= previous:
                return None
            previous = hits[0]
            values[previous].append(cell)
    for column in values[label:]:
        if (sum(bool(_number(c.text)) for c in column) < 2
                or not _aligned(column, tol)):
            return None
    return values, label


def _score_columns(lines, head, separators, left, right):
    """Ölçüm sütunlarını önce veriden bul. Üst başlıkları bundan sonra yerleştir."""
    size = median(row.size for row in lines)
    tol = 0.5 * size
    data, captions = [], []
    for i in range(head, len(lines)):
        cells = lines[i].cells
        if (len(cells) == 1 and i in separators and i + 1 < len(lines) and i + 1 not in separators
                and not _number(cells[0].text) and any(ch.isalpha() for ch in cells[0].text)
                and len(cells[0].text.split()) <= 9):
            captions.append(i)
        else:
            data.append(cells)
    if len(data) < 2 or any(len(r.cells) > 24 for r in lines[:head]) or _repeated(lines[0].cells):
        return None
    width = max(map(len, data))
    if not 2 <= width <= 24 or width * len(lines) > 10000:
        return None
    result = _measurements(data, width, tol)
    if not result:
        return None
    values, label = result
    # En ayrıntılı başlık, sayısal sütunların her birine ayrı ayrı oturmalı.
    intervals = [col.copy() for col in values]
    centers = [median(c.anchors()[1] for c in col) for col in values]
    spans, groups, named = {}, [], False
    for i, row in enumerate(lines[:head]):
        cells = row.cells
        if any(not any(ch.isalpha() for ch in c.text) or _number(c.text)
               or len(c.text.split()) > 5 or c.text.endswith(("?", "!", ":")) for c in cells):
            return None
        if label and cells[0].right <= min(c.left for c in values[1]) - tol:
            intervals[0].append(cells[0])
            cells = cells[1:]
        if not cells:
            continue
        if len(cells) == width - label:
            for j, cell in enumerate(cells, label):
                if not _aligned([cell, *values[j]], tol):
                    return None
                intervals[j].append(cell)
            named = True
            continue
        if named:
            return None
        # Bir ortak başlığın iki olası aralığı varsa ikisini de reddet.
        previous = label - 1
        for cell in cells:
            hit = _group_span(cell, centers, label, tol)
            if not hit or hit[0] <= previous:
                return None
            a, previous = hit
            spans[i, a] = (1, previous - a + 1)
            groups.append((cell, a, previous))
    if not named or (not spans and any(_repeated(row.cells) for row in lines[:head])):
        return None
    bounds = [(min(c.left for c in col), max(c.right for c in col)) for col in intervals]
    for i in captions:
        cell = lines[i].cells[0]
        if abs(cell.anchors()[1] - (left + right) / 2) <= tol:
            spans[i, 0] = (1, width)
        elif not label or abs(cell.left - bounds[0][0]) > tol or cell.right > bounds[1][0] - tol:
            return None
        else:
            bounds[0] = (min(bounds[0][0], cell.left), max(bounds[0][1], cell.right))
    if any(b[0] - a[1] < 0.55 * size for a, b in zip(bounds, bounds[1:])):
        return None
    xs = _bounds(bounds, size / 2)
    # Bir başlık komşu sütunda başlıyorsa ruled_table onu başka hücreye atayabilir.
    for cell, a, b in groups:
        if (a and cell.left < xs[a]) or (b + 1 < width and cell.right > xs[b + 1]):
            return None
    return xs, spans


def horizontal_grid(rows, left, right, marks, *, scores=False):
    """Çizgiler satır gruplarını ayırabilir. Her veri satırını kendi tabanından bul."""
    if not 3 <= len(rows) <= 5000:
        return None
    lines = []
    for row in rows:
        parts = [(p["x0"], p["x1"], "".join(s["text"] for s in p["spans"])) for p in row["pieces"]]
        cells = _cells(parts, row["size"], gap=0.55 if scores else 0.65)
        middle = (row["y0"] + row["y1"]) / 2
        if not cells or cells[0].left < left - 0.5 or cells[-1].right > right + 0.5:
            return None
        lines.append(_Row(min(middle, row["base"]), max(middle, row["base"]), row["size"], cells))
    if not scores and (not _header(lines[0]) or len(rows) * len(lines[0].cells) > 10000):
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
    if scores:
        # Üst başlık ile alt başlık arasında da çizgi olabilir.
        if head == 1 and 2 in separators and _header(lines[1]):
            head = 2
        if head > 3:
            return None
        grid = _score_columns(lines, head, separators, left, right)
        if not grid:
            return None
        xs, spans = grid
        ys = _bounds([(r.top, r.bottom) for r in lines], lines[0].size / 2)
    else:
        spans = {}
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
    return xs, ys, spans
