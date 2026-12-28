"""Açıkça ayrılmış metin sütunlarını, başlık ve tablo sınırlarını geçmeden sırala."""
from collections import Counter
from math import isfinite
from statistics import median

from cizgisiz import _number, text_grids


def _text(piece):
    return "".join(s["text"] for s in piece["spans"]).strip()


def _valued(pieces, size):
    """Açıklamanın yanında ayrı bir sayı varsa satır düzyazı değil, tablo satırıdır."""
    return len(pieces) > 1 and any(p["size"] >= 0.8 * size and (_text(p).isdecimal() or i and _number(_text(p)))
                                   for i, p in enumerate(pieces))


def _prose(pieces, size):
    text = " ".join(_text(p) for p in pieces)
    return (sum(ch.isalpha() for ch in text) >= 10 and len(text.split()) >= 2
            and sum(ch.isdigit() for ch in text) * 3 < len(text)
            and max(p["x1"] for p in pieces) - min(p["x0"] for p in pieces) >= 5 * size)


def _subrow(row, pieces):
    if len(pieces) == len(row["pieces"]):
        return row
    body = max(pieces, key=lambda p: (bool(_text(p)), p["size"]))
    part = {key: body[key] for key in ("base", "size", "y0", "y1")}
    part["pieces"] = pieces
    return part


def _boxed(row, gutter, size, boxes):
    """Satır, sütun sınırını aşan çizgili bir alanın içinde mi? Yazıya yakın kenar sınırı aşmaz."""
    return any(x0 < gutter - size and x1 > gutter + size and y0 <= row["base"] <= y1
               and any(p["x0"] <= x1 and p["x1"] >= x0 for p in row["pieces"]) for x0, y0, x1, y1 in boxes)


def _split(rows, gutter, size, boxes=()):
    """Bütün satırları kesmeden yalnız iki yanda da yeterli düzyazı olan bölgeleri ayır."""
    groups, left, right, original = [], [], [], []
    score = 0

    def emit():
        nonlocal score
        # Sütunun içindeki tablo satırları ne sütun kanıtıdır ne de sütunu çürütür.
        texts = [[r for r in side if "rows" not in r and not _valued(r["pieces"], size)] for side in (left, right)]
        lines = [[r["base"] for r in side if _prose(r["pieces"], size)] for side in texts]
        if (min(map(len, lines)) >= 3 and min(map(max, lines)) - max(map(min, lines)) >= 2 * size
                and all(2 * len(prose) >= len(side) for prose, side in zip(lines, texts))):
            groups.append((left.copy(), right.copy()))
            score += sum(map(len, lines)) + min(map(len, lines))
        elif original:
            groups.append((original.copy(),))
        left.clear()
        right.clear()
        original.clear()

    for row in rows:
        a = [p for p in row["pieces"] if p["x1"] <= gutter - 0.55 * size]
        b = [p for p in row["pieces"] if p["x0"] >= gutter + 0.55 * size]
        # Sayfanın tamamına yayılan metin, tek başına büyük başlık ve görünmeyen boş satır bölgeyi bitirir.
        if (len(a) + len(b) != len(row["pieces"]) or row.get("twice") or not any(map(_text, row["pieces"]))
                or (not a or not b) and row["size"] > 1.25 * size and "rows" not in row
                or _boxed(row, gutter, size, boxes)):
            emit()
            groups.append(([row],))
            continue
        original.append(row)
        if a:
            left.append(_subrow(row, a))
        if b:
            right.append(_subrow(row, b))
    emit()
    return score, groups


def _regions(rows, boxes=(), limit=4):
    if limit < 2 or len(rows) < 3:
        return [rows], 1
    pieces = [p for row in rows if "rows" not in row for p in row["pieces"] if _text(p)]
    if len(pieces) < 6 or len(pieces) > 5000:
        return [rows], 1
    size = max(1, median(p["size"] for p in pieces))
    # Küçük girintiler veya farklı harflerin yan boşlukları aynı başlangıcı birkaç
    # punto oynatabilir. Bir kümenin sol kenarı her satır için güvenli sınırdır.
    starts = Counter()
    for x in sorted(p["x0"] for p in pieces):
        if not starts or x - start > 0.65 * size:
            start = x
        starts[start] += 1
    # Tek bir satırdaki girinti, liste imi veya sözcük aralığı sütun sınırı sayılmaz.
    best, groups = 0, []
    for x, freq in starts.most_common(16):
        if freq < 3:
            break
        score, parts = _split(rows, x - 0.8 * size, size, boxes)
        if score > best:
            best, groups = score, parts
    if not best:
        return [rows], 1
    output, count = [], 2
    for group in groups:
        if len(group) == 1:
            output.extend(group)
            continue
        remaining = limit
        for i, side in enumerate(group):
            parts, n = _regions(side, boxes, remaining - (1 - i))
            output.extend(parts)
            remaining -= n
        count = max(count, limit - remaining)
    return output, count


def order_columns(rows, tables, boxes=()):
    """Tabloların satır aralığını yerinde güncelle. Her parça tam bir defa yazılır.

    boxes: çizgili alanlar. Sütun sınırını aşan bir alanın satırları bölünmez.
    """
    output, count = [], 0

    def write(region, key=None):
        for row in region:
            index = row.get("table")
            part = row.get("rows", [row])
            if index is not None:
                tables[index] = (len(output), len(output) + len(part), *tables[index][2:])
            output.extend(part if key is None else ({**r, "column": key} for r in part))

    def append(region):
        nonlocal count
        groups, width = _regions(region, boxes)
        # Dördüncü sütun saptanırsa son ikisini birbirine karıştırmak yerine
        # bölümün tamamını özgün sırada bırak.
        if width not in (2, 3):
            write(region)
            return
        count = max(count, width)
        for group in groups:
            write(group, len(output) + 1)

    pieces = [p for row in rows for p in row["pieces"] if _text(p)]
    span = max((p["x1"] for p in pieces), default=0) - min((p["x0"] for p in pieces), default=0)
    region, cursor, lowest = [], 0, None

    def add(row):
        nonlocal lowest
        # Sayfa boyunca boş bir kuşak yeni bir düzeni veya dipnotu ayırabilir.
        # Böyle bir bölgede soldaki kısa dipnot sağ sütunun önüne geçmemeli.
        if region:
            below = row.get("rows", [row])[0]
            if below["base"] - lowest["base"] > 3 * max(lowest["size"], below["size"]):
                append(region.copy())
                region.clear()
        # Yan sütundaki kısa bir şekil etiketi, tablonun kapladığı alanı daraltmaz.
        bottom = row.get("rows", [row])[-1]
        if not region or bottom["base"] >= lowest["base"]:
            lowest = bottom
        region.append(row)

    for i, (start, end, *_) in enumerate(list(tables)):
        for row in rows[cursor:start]:
            add(row)
        group = rows[start:end]
        cells = [p for row in group for p in row["pieces"]]
        table = {**group[0], "pieces": cells, "rows": group, "table": i}
        # Tek sütuna sığan tablo o sütunun sırasında kalır. Geniş tablo sayfayı böler.
        if max(p["x1"] for p in cells) - min(p["x0"] for p in cells) <= span / 2:
            add(table)
        else:
            append(region.copy())
            region.clear()
            write([table])
        cursor = end
    for row in rows[cursor:]:
        add(row)
    append(region)
    return output, count


def ordered_words(words, count):
    """Doğrulama için yalnız Poppler'ın sözcük kutularından bir okuma sırası çıkar."""
    if not words or len(words) > 20000 or type(count) is not int or not 2 <= count <= 3:
        return None
    bands = []
    for word, x, y, right, bottom in sorted(words, key=lambda w: (w[2] + w[4], w[1])):
        if not all(map(isfinite, (x, y, right, bottom))) or x >= right or y >= bottom:
            return None
        size, middle = bottom - y, (y + bottom) / 2
        if not bands or middle - center > 0.3 * min(size, height):
            bands.append([])
            center, height = middle, size
        bands[-1].append((x, right, y, bottom, word))

    rows = []
    for band in bands:
        size = median(bottom - y for _, _, y, bottom, _ in band)
        pieces = []
        for x, right, y, bottom, word in sorted(band):
            if pieces and x < pieces[-1]["x1"] - 0.2 * size:
                return None  # üst üste binen sözcüklerde sıra belirsiz
            if pieces and x - pieces[-1]["x1"] < 1.2 * size:
                pieces[-1]["spans"].append({"text": " " + word})
                pieces[-1]["x1"] = max(pieces[-1]["x1"], right)
            else:
                pieces.append({"base": bottom, "size": size, "y0": y, "y1": bottom,
                               "x0": x, "x1": right, "spans": [{"text": word}]})
        row = {key: pieces[0][key] for key in ("base", "size", "y0", "y1")}
        row["pieces"] = pieces
        rows.append(row)

    tables = [(start, end) for start, end, *_ in text_grids(rows)]
    ordered, width = order_columns(rows, tables)
    if width != count:
        return None
    text = "\n".join(" ".join(_text(p) for p in row["pieces"]) for row in ordered)
    if Counter(text.split()) != Counter(w[0] for w in words):
        return None
    return text
