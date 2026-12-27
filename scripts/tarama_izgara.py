"""Gri sayfa görüntüsünde tek, kesintisiz ve eksenlere paralel bir tablo ara."""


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


def _bands(runs, minimum):
    """En az iki hücreyi aşabilecek uzunluktaki komşu pikseller aynı çizgidir."""
    bands = []
    for at, start, end in runs:
        if end - start + 1 < 2 * minimum:
            continue
        if bands and at <= bands[-1][1] + 1:
            bands[-1][1] = at
        else:
            bands.append([at, at])
    return bands


def _aligned(runs, axis, cross_bands, minimum, tolerance):
    # Yalnız bir hücre boyunca uzanan bir kenar da birleşik hücreye işaret edebilir.
    # Satırın ortasındaki harf gövdelerini bu kısa kenarlarla karıştırma.
    for at, start, end in runs:
        if end - start + 1 < 2 * minimum:
            if axis[0] < at < axis[-1] and any(start <= b + 1 and end >= a - 1 for a, b in cross_bands):
                return False
        elif not (cross_bands[0][0] - tolerance <= start <= cross_bands[0][1] + tolerance
                  and cross_bands[-1][0] - tolerance <= end <= cross_bands[-1][1] + tolerance):
            return False
    return True


def _interrupted(mask, width, xs, ys, xbands, ybands):
    """Sık kesilen bir çizgide hiç uzun parça olmayabilir. İki hücreyi yanlışlıkla birleştirme."""
    for bands, start, stop, step, stride in (
            (xbands, ys[0], ys[-1], 1, width), (ybands, xs[0], xs[-1], width, 1)):
        for (_, end), (begin, _) in zip(bands, bands[1:]):
            for pos in range(end + 1, begin):
                offset = pos * step
                strip = mask[offset + start * stride:offset + stop * stride:stride]
                if strip.count(0) >= 0.8 * (stop - start):
                    return True
    return False


def grid_candidate(pixels, width, height, dpi):
    """8 bit gri piksellerden (xs, ys) sınır merkezlerini çıkar.

    Aday yoksa None, çizgiler belirsiz veya birden çok tablo varsa ([], []) döner.
    """
    minimum = max(8, dpi // 6)  # yaklaşık 12 punto
    thickness = max(3, dpi // 24)
    if width < 2 * minimum or height < 2 * minimum or len(pixels) != width * height:
        return None
    mask = pixels.translate(b"\0" * 160 + b" " * 96)
    rows = _runs((mask[y:y + width] for y in range(0, len(mask), width)), minimum)
    if rows is None:
        return [], []
    ybands = _bands(rows, minimum)
    if len(ybands) < 2:
        return None
    columns = _runs((mask[x::width] for x in range(width)), minimum)
    if columns is None:
        return [], []
    xbands = _bands(columns, minimum)
    if len(xbands) < 2 or max(len(xbands), len(ybands)) < 3:
        return None
    xs, ys = ([(a + b + 1) // 2 for a, b in bands] for bands in (xbands, ybands))
    if (len(xs) - 1) * (len(ys) - 1) > 10000 or any(b - a + 1 > thickness for a, b in xbands + ybands):
        return [], []
    for runs, axis, cross_bands in ((rows, ys, xbands), (columns, xs, ybands)):
        if len(axis) < 3 or any(b - a < minimum for a, b in zip(axis, axis[1:])):
            return [], []
        # Düşük çözünürlüklü taramayı büyütünce ince çizgilerin uçları birkaç piksel kısalabilir.
        if not _aligned(runs, axis, cross_bands, minimum, max(1, dpi // 100)):
            return [], []
    if _interrupted(mask, width, xs, ys, xbands, ybands):
        return [], []
    return xs, ys
