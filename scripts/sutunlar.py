"""Açıkça ayrılmış metin sütunlarını, başlık ve tablo sınırlarını geçmeden sırala."""
import re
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


_CAPTION = re.compile(r"^(?:şekil|grafik|figure|fig\.?|chart)\s+\d+\b", re.I)


def _figure(side, opposite, size):
    """Karşı sütun boyunca uzanan küçük etiketlerin altında numaralı açıklama ara."""
    if len(side) < 5 or len(opposite) < 6:
        return False
    labels = []
    for row in side:
        pieces = row["pieces"]
        if "rows" in row:
            labels.clear()
        elif row["size"] <= 0.75 * size and all(len(_text(p)) <= 28 for p in pieces):
            labels.append(row["base"])
        else:
            if (len(labels) >= 4 and labels[-1] - labels[0] >= 3 * size
                    and row["base"] - labels[-1] <= 3 * size
                    and _CAPTION.match(" ".join(_text(p) for p in sorted(pieces, key=lambda p: p["x0"])))
                    and sum(labels[0] - size <= y <= row["base"] for y in opposite) >= 4):
                return True
            labels.clear()
    return False


def _split(rows, gutter, size, boxes=()):
    """Bütün satırları kesmeden yalnız iki yanda da yeterli düzyazı olan bölgeleri ayır."""
    groups, left, right, original = [], [], [], []
    score = 0

    def emit():
        nonlocal score
        # Sütunun içindeki tablo satırları ne sütun kanıtıdır ne de sütunu çürütür.
        texts = [[r for r in side if "rows" not in r and not _valued(r["pieces"], size)] for side in (left, right)]
        lines = [[r["base"] for r in side if _prose(r["pieces"], size)] for side in texts]
        figure = _figure(left, lines[1], size) or _figure(right, lines[0], size)
        if figure or (min(map(len, lines)) >= 3 and min(map(max, lines)) - max(map(min, lines)) >= 2 * size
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
        # Sağ sütun girintiliyse sol satır olağan sınırı az aşabilir.
        # İki metin arasında yine tam bir sütun aralığı kalmalı.
        if b and len(a) + len(b) < len(row["pieces"]) and "rows" not in row:
            edge = min(gutter, min(p["x0"] for p in b) - 1.1 * size)
            if edge > gutter - 0.55 * size:
                a = [p for p in row["pieces"] if p["x1"] <= edge]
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
    # Bir şeklin çok sayıdaki küçük etiketi gövde puntosunu düşürmesin.
    body = [p["size"] for p in pieces if len(_text(p)) >= 16]
    if len(body) >= 8 and (body_size := median(body)) > 1.25 * size:
        size = body_size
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


def _label_rows(upper, lower, boxes):
    """Aynı çizim içinde E E E / 1 2 3 gibi ayrılmış etiketler yan yana mı?"""
    if ("rows" in upper or "rows" in lower or upper.get("twice") or lower.get("twice")
            or not 0 < lower["base"] - upper["base"] <= 0.65 * upper["size"]):
        return None
    pieces = sorted(upper["pieces"] + lower["pieces"], key=lambda p: p["x0"])
    right = max(p["x1"] for p in pieces)
    if not any(x0 - 1 <= pieces[0]["x0"] and right <= x1 + 1
               and y0 <= upper["base"] <= lower["base"] <= y1 for x0, y0, x1, y1 in boxes):
        return None
    # Tekrarlanan kısa şekil etiketlerinin arasına basılmış üç nokta.
    if (len(upper["pieces"]) >= 3 and all(_text(p) in ("...", "…") for p in lower["pieces"])
            and len({_text(p) for p in upper["pieces"]}) == 1
            and 1 <= len(_text(pieces[0])) <= 8 and _text(pieces[0]).isalpha()
            and pieces[-1] in upper["pieces"]
            and all(b["x0"] > a["x1"] for a, b in zip(pieces, pieces[1:]))):
        return [{**upper, "pieces": pieces}]
    if min(len(upper["pieces"]), len(lower["pieces"])) < 2:
        return None
    # İlk sütunda iki satıra yayılmış bir açıklama bulunabilir.
    top = {id(p) for p in upper["pieces"]}
    prefix = []
    if (abs(pieces[0]["x0"] - pieces[1]["x0"]) <= 1
            and all(_text(p).isalpha() for p in pieces[:2])
            and pieces[0]["x1"] > pieces[1]["x0"] + 1 and id(pieces[0]) in top
            and id(pieces[1]) not in top and pieces[0]["x1"] < pieces[2]["x0"]):
        prefix = [_subrow(upper, pieces[:1])]
        pieces = pieces[1:]
    if any(len(_text(p)) > 12 or len(_text(p).split()) > 1 for p in pieces):
        return None
    matches, across = Counter(), set()
    for a, b in zip(pieces, pieces[1:]):
        gap = b["x0"] - a["x1"]
        if gap < -0.12 * a["size"]:
            return None
        if (a["size"] > 0 and gap <= 0.12 * a["size"]
                and 0.45 <= b["size"] / a["size"] <= 0.8
                and 0.2 <= (b["base"] - a["base"]) / a["size"] <= 0.55
                and len(_text(a)) == 1 and _text(a).isalpha() and _text(b)):
            matches[_text(a)] += 1
            if id(a) in top and id(b) not in top:
                across.add(_text(a))
    if not any(matches[ch] >= 3 for ch in across) or 4 * sum(matches.values()) < len(pieces):
        return None
    return prefix + [{**upper, "pieces": pieces}]


def _even(points, size):
    steps = [b - a for a, b in zip(points, points[1:])]
    return min(steps) >= 1.5 * size and max(steps) <= 1.12 * min(steps)


def _ticks(row):
    pieces = sorted((p for p in row["pieces"] if _text(p)), key=lambda p: p["x0"])
    if (4 <= len(pieces) <= 30 and row["size"] > 0 and all(_number(_text(p)) for p in pieces)
            and _even([(p["x0"] + p["x1"]) / 2 for p in pieces], row["size"])):
        return pieces
    return None


def _chart(rows, end, boxes):
    """Numaralı açıklamanın üstünde, eksen yazısı ve iki düzenli sayı dizisi ara."""
    axis, title = rows[end - 2:end]
    ticks = _ticks(axis)
    names = [p for p in title["pieces"] if _text(p)]
    size = axis["size"]
    if (not ticks or not names or title.get("column") != axis.get("column")
            or rows[end].get("column") != axis.get("column")
            or not 0 < title["base"] - axis["base"] <= 2.5 * size
            or not any(ch.isalpha() for p in names for ch in _text(p))
            or min(p["x0"] for p in names) < ticks[0]["x0"]
            or max(p["x1"] for p in names) > ticks[-1]["x1"] + size):
        return None

    left, right = ticks[0]["x0"], ticks[-1]["x1"]
    vertical, labels = [], []
    start = end - 2
    while start > max(0, end - 60):
        row = rows[start - 1]
        if (row.get("column") != axis.get("column") or row["size"] > 1.2 * size
                or not 0 < rows[start]["base"] - row["base"] <= 5 * size):
            break
        # Üstteki grafiğin x ekseni başlığı, alttakinin seri adı değildir.
        if len(vertical) >= 3 and start >= 2 and _ticks(rows[start - 2]):
            break
        values, rest = [], []
        for p in row["pieces"]:
            if _number(_text(p)) and left - 7 * size <= p["x1"] <= left + size:
                values.append(p)
            else:
                rest.append(p)
        if (len(values) > 1 or any(_text(p) and (p["x0"] < left + size or p["x1"] > right + size)
                                  for p in rest)):
            break
        if rest and not any(ch.isalpha() for p in rest for ch in _text(p)):
            if not values or any(map(_text, rest)):
                break
            values.extend(rest)  # boşluk parçaları da özgün satırda kalır
            rest = []
        if values:
            vertical.append(_subrow(row, values))
        if rest:
            labels.append(_subrow(row, rest))
        start -= 1

    if len(vertical) < 3 or not labels or any(r.get("twice") for r in rows[start:end]):
        return None
    edges = [r["pieces"][0]["x1"] for r in vertical]
    top, bottom = vertical[-1]["base"], vertical[0]["base"]
    if (max(edges) - min(edges) > 0.4 * size or not _even([-r["base"] for r in vertical], size)
            or not any(x0 - size <= left and right <= x1 + 2 * size and y0 - size <= top
                       and bottom <= y1 + size and axis["base"] <= y1 + 2 * size
                       for x0, y0, x1, y1 in boxes)):
        return None
    # Dikey eksen aşağıdan yukarıya, seri adları yukarıdan aşağıya okunur.
    result = [dict(axis, chart="x"), *(dict(r, chart="y") for r in vertical),
              dict(title, chart="title"), *(dict(r, chart="label") for r in reversed(labels))]
    if "column" in axis:
        for r in result:
            r["column"] = axis["column"]
    return start, result


def _diagram(rows, end):
    """Numaralı şeklin içinde, başlıkları ve başlangıç etiketleri hizalı akışları ayır."""
    caption = rows[end]

    def center(p):
        return (p["x0"] + p["x1"]) / 2

    start = end
    while start > max(0, end - 150):
        row = rows[start - 1]
        if (row.get("column") != caption.get("column") or row.get("twice")
                or row["size"] > 0.7 * caption["size"]
                or not 0 < rows[start]["base"] - row["base"] <= 5 * row["size"]):
            break
        start -= 1
    if start == 0 or end - start < 10 or rows[start]["size"] <= 0:
        return None
    header = rows[start - 1]
    heads = sorted(header["pieces"], key=center)
    size = rows[start]["size"]
    if (len(heads) not in (2, 3) or header.get("twice") or header.get("column") != caption.get("column")
            or header["size"] < 1.25 * size or not 0 < rows[start]["base"] - header["base"] <= 4 * size
            or len(rows[start]["pieces"]) != len(heads)
            or len(set(map(_text, rows[start]["pieces"]))) != 1
            or not _text(rows[start]["pieces"][0]).isalpha()
            or any(b["x0"] - a["x1"] < 2 * size for a, b in zip(heads, heads[1:]))):
        return None
    lanes = [[p] for p in heads]
    side = []
    for row in rows[start:end]:
        for p in row["pieces"]:
            if not any(ch.isalpha() for ch in _text(p)) or len(_text(p)) > 32:
                return None
            if p["x1"] < heads[0]["x0"] - size:
                side.append(p)
                continue
            candidates = [i for i, head in enumerate(heads) if abs(center(head) - center(p)) <= 0.6 * size]
            if len(candidates) != 1:
                return None
            lanes[candidates[0]].append(p)
    if (any(len(lane) < 9 or _text(lane[1]) != _text(rows[start]["pieces"][0])
            or max(Counter(map(_text, lane)).values()) < 3 for lane in lanes)
            or side and max(map(center, side)) - min(map(center, side)) > size):
        return None
    result = []
    for lane in ([side] if side else []) + lanes:
        lane.sort(key=lambda p: p["base"])
        if any(b["base"] - a["base"] < 0.5 * size for a, b in zip(lane, lane[1:])):
            return None
        for p in lane:
            part = {k: p[k] for k in ("y0", "y1", "size", "base")}
            result.append(dict(part, pieces=[p], chart="label", column=caption.get("column")))
    return start - 1, result


def chart_rows(rows, tables, boxes):
    """Tablolara dokunmadan, üst üste çizilmiş grafikleri de ayrı ayrı işle."""
    output = []

    def append(section):
        cursor = 0
        for i, row in enumerate(section):
            if not _CAPTION.match(" ".join(map(_text, row["pieces"]))):
                continue
            end, charts = i, []
            while boxes and end >= cursor + 5:
                if not 0 < section[end]["base"] - section[end - 1]["base"] <= 4 * row["size"]:
                    break
                chart = _chart(section, end, boxes)
                if not chart or chart[0] < cursor:
                    break
                end, group = chart
                charts.append(group)
            if not charts and (diagram := _diagram(section, i)) and diagram[0] >= cursor:
                end, group = diagram
                charts.append(group)
            output.extend(section[cursor:end])
            for group in reversed(charts):
                output.extend(group)
            cursor = i
        output.extend(section[cursor:])

    cursor = 0
    for i, (start, end, *data) in sorted(enumerate(tables), key=lambda pair: pair[1][0]):
        append(rows[cursor:start])
        tables[i] = (len(output), len(output) + end - start, *data)
        output.extend(rows[start:end])
        cursor = end
    append(rows[cursor:])
    return output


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
            elif boxes and (joined := _label_rows(region[-1], row, boxes)):
                region[-1:] = joined
                if row["base"] >= lowest["base"]:
                    lowest = row
                return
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


def ordered_words(words, count, *, chart_boxes=None):
    """Poppler sözcüklerini sırala. Grafik varsa çizim sınırlarını da PDF’ten al."""
    if not words or len(words) > 20000 or type(count) is not int or not 1 <= count <= 3:
        return None
    if count == 1 and chart_boxes is None:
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
    if (width or 1) != count:
        return None
    if chart_boxes is not None:
        ordered = chart_rows(ordered, tables, chart_boxes)
        if not any("chart" in row for row in ordered):
            return None
    text = "\n".join(" ".join(_text(p) for p in row["pieces"]) for row in ordered)
    if Counter(text.split()) != Counter(w[0] for w in words):
        return None
    return text
