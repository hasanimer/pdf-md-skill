"""Gri sayfa görüntüsünde eksenlere paralel, çizgili tabloları ara."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field


@dataclass
class Grid:
    xs: list[int]
    ys: list[int]
    # Yalnız birleşik hücreler. (satır, sütun) sıfırdan başlar ve sol üst köşedir.
    spans: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)


def _runs(lines, minimum):
    """Uzun koyu parçaları piksel piksel Python'da dolaşmadan bul."""
    needle = b"\0" * minimum
    runs = []
    for at, line in enumerate(lines):
        start = line.find(needle)
        while start >= 0:
            end = line.find(b" ", start)
            if end < 0:
                end = len(line)
            runs.append((at, start, end - 1))
            if len(runs) > 4000:  # Koyu fotoğraf veya çok karmaşık çizim
                return None
            start = line.find(needle, end + 1)
    return runs


def _components(rows, columns, tolerance):
    """Yalnız kesişen çizgileri grupla. Yan yana tablolarda aynı yükseklikte iki çizgi olabilir."""
    runs = rows, columns
    positions = [[at for at, _, _ in group] for group in runs]
    visited = set(), set()
    for index in range(len(rows)):
        if index in visited[0]:
            continue
        group = [], []
        queue = [(0, index)]
        visited[0].add(index)
        while queue:
            axis, i = queue.pop()
            at, start, end = runs[axis][i]
            group[axis].append((at, start, end))
            other = 1 - axis
            lo = bisect_left(positions[other], start - tolerance)
            hi = bisect_right(positions[other], end + tolerance)
            for j in range(lo, hi):
                if j in visited[other]:
                    continue
                _, a, b = runs[other][j]
                if a - tolerance <= at <= b + tolerance:
                    visited[other].add(j)
                    queue.append((other, j))
        if group[1]:
            yield sorted(group[0]), sorted(group[1])


def _bands(runs):
    """Komşu pikseller aynı çizginin kalınlığıdır."""
    bands = []
    for at, _, _ in runs:
        if bands and at <= bands[-1][1] + 1:
            bands[-1][1] = at
        else:
            bands.append([at, at])
    return bands


def _edges(runs, bands, cross, tolerance):
    """Her çizginin hangi hücre kenarlarını baştan sona kapladığını bul."""
    axis = {p: i for i, (a, b) in enumerate(bands) for p in range(a, b + 1)}
    ends = {p: i for i, (a, b) in enumerate(cross) for p in range(a - tolerance, b + tolerance + 1)}
    edges = [[False] * (len(cross) - 1) for _ in bands]
    for at, start, end in runs:
        # Bir kenar yalnız başka bir çizginin üzerinde başlayıp bitebilir.
        if start not in ends or end not in ends or ends[start] >= ends[end]:
            return None
        for i in range(ends[start], ends[end]):
            edges[axis[at]][i] = True
    if not all(edges[0]) or not all(edges[-1]):
        return None
    return edges


def _broken(mask, step, stride, bands, cross, edges, other, tolerance):
    """Çizginin ortası silinmiş ve uçlar _runs eşiğinin altında kalmış olabilir."""
    for j, ((a, b), line) in enumerate(zip(bands, edges)):
        for i, present in enumerate(line):
            if present:
                continue
            # Birleşik hücrede yazı ekseni kesebilir. Uçlarda yalnız gerçek
            # kenarlara dayanan izleri ara, hücre içindeki sanal kesişime bakma.
            start, stop = cross[i][1] + 1, cross[i + 1][0]
            for p in range(a, b + 1):
                offset = p * step
                strip = mask[offset + start * stride:offset + stop * stride:stride]
                if (strip.count(0) >= 0.65 * len(strip)
                        or (other[i][j] and b"\0" in strip[tolerance:2 * tolerance])
                        or (other[i + 1][j] and b"\0" in strip[-2 * tolerance:-tolerance])):
                    return True
    return False


def _spans(horizontal, vertical):
    """Sol üst köşeden sağa ve aşağı ilerle. Her birleşim tam ve içi bölünmemiş bir dikdörtgen olmalı."""
    spans, used = {}, set()
    for r in range(len(horizontal) - 1):
        for c in range(len(vertical) - 1):
            if (r, c) in used:
                continue
            right, bottom = c + 1, r + 1
            while not vertical[right][r]:
                right += 1
            while not horizontal[bottom][c]:
                bottom += 1
            for y in range(r, bottom):
                for x in range(c, right):
                    if (horizontal[y][x] != (y == r) or horizontal[y + 1][x] != (y + 1 == bottom)
                            or vertical[x][y] != (x == c) or vertical[x + 1][y] != (x + 1 == right)):
                        return None
                    used.add((y, x))
            if right > c + 1 or bottom > r + 1:
                spans[r, c] = bottom - r, right - c
    return spans


def _interrupted(mask, width, xbands, ybands):
    """Tek satırda kalan kopuk çizgi bile başka bir sütuna işaret edebilir."""
    for bands, cross, step, stride in ((xbands, ybands, 1, width), (ybands, xbands, width, 1)):
        intervals = [(a + 1, b, b" " * max(3, (b - a) // 4 + 1))
                     for (_, a), (b, _) in zip(cross, cross[1:])]
        for (_, end), (begin, _) in zip(bands, bands[1:]):
            for pos in range(end + 1, begin):
                offset = pos * step
                previous = False
                for start, stop, gap in intervals:
                    strip = mask[offset + start * stride:offset + stop * stride:stride]
                    ink = strip.count(0)
                    if ink >= 0.8 * len(strip):
                        return True
                    # Kısa kesik çizgiler _runs eşiğini hiç aşmaz. İki komşu aralık
                    # boyunca iz sürüyorsa ayrı sütunları tek hücreymiş gibi yazma.
                    dashed = ink >= 0.15 * len(strip) and gap not in strip and strip.count(b"\0 ") >= 2
                    if previous and dashed:
                        return True
                    previous = dashed
    return False


def grid_candidates(pixels, width, height, dpi):
    """Aday yoksa None, sınırlar belirsizse [], aksi halde okuma sırasıyla Grid listesi döner."""
    minimum = max(8, dpi // 6)  # yaklaşık 12 punto
    thickness = max(3, dpi // 24)
    tolerance = max(1, dpi // 100)
    if width < 2 * minimum or height < 2 * minimum or len(pixels) != width * height:
        return None
    mask = pixels.translate(b"\0" * 160 + b" " * 96)
    rows = _runs((mask[y:y + width] for y in range(0, len(mask), width)), minimum)
    if rows is None:
        return []
    if len(_bands(rows)) < 2:
        return None
    columns = _runs((mask[x::width] for x in range(width)), minimum)
    if columns is None:
        return []
    grids, total = [], 0
    for horizontal, vertical in _components(rows, columns, tolerance):
        xbands, ybands = _bands(vertical), _bands(horizontal)
        if min(len(xbands), len(ybands)) < 2 or max(len(xbands), len(ybands)) < 3:
            continue
        xs, ys = ([(a + b + 1) // 2 for a, b in bands] for bands in (xbands, ybands))
        total += (len(xs) - 1) * (len(ys) - 1)
        if total > 10000 or len(grids) >= 64 or any(b - a + 1 > thickness for a, b in xbands + ybands):
            return []
        if any(len(axis) < 3 or any(b - a < minimum for a, b in zip(axis, axis[1:])) for axis in (xs, ys)):
            return []
        if any(xs[0] <= g.xs[-1] and g.xs[0] <= xs[-1] and ys[0] <= g.ys[-1] and g.ys[0] <= ys[-1]
               for g in grids):
            return []
        h = _edges(horizontal, ybands, xbands, tolerance)
        v = _edges(vertical, xbands, ybands, tolerance)
        if h is None or v is None:
            return []
        spans = _spans(h, v)
        if (spans is None or _broken(mask, width, 1, ybands, xbands, h, v, tolerance)
                or _broken(mask, 1, width, xbands, ybands, v, h, tolerance)
                or _interrupted(mask, width, xbands, ybands)):
            return []
        grids.append(Grid(xs, ys, spans))
    # Tarama üst kenarları birkaç piksel kaydırabilir. Her sırayı ilk tabloya
    # göre kur ki art arda küçük kaymalar ayrı sıraları birleştirmesin.
    grids.sort(key=lambda g: g.ys[0])
    ordered = []
    start = 0
    while start < len(grids):
        stop = start + 1
        while stop < len(grids) and grids[stop].ys[0] - grids[start].ys[0] <= max(5, thickness):
            stop += 1
        ordered.extend(sorted(grids[start:stop], key=lambda g: g.xs[0]))
        start = stop
    return ordered or None


def grid_candidate(pixels, width, height, dpi):
    """Eski tek ve birleşimsiz tablo arayüzü."""
    grids = grid_candidates(pixels, width, height, dpi)
    if grids is None:
        return None
    if len(grids) != 1 or grids[0].spans:
        return [], []
    return grids[0].xs, grids[0].ys
