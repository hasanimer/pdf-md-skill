"""Taranmış gri sayfaların kontrastını ve küçük eğimlerini OCR öncesinde düzelt."""
from itertools import accumulate
from math import ceil, radians, tan
import re


def _deskew_angle(dpi, width, height, pixels):
    # Dikey örneklerden yalnız kısa mürekkep izlerinin merkezlerini al.
    # Tüm sayfayı her deneme açısında çevirmek büyük taramalarda pahalıdır.
    columns = []
    count = 0
    for x in range(0, width, ceil(width / 160)):
        ys = [(m.start() + m.end() - 1) // 2
              for m in re.finditer(rb"[\x00-\x8f]+", pixels[x::width])
              if m.end() - m.start() < dpi // 4]
        if ys:
            columns.append((x, ys))
            count += len(ys)
            if count > 20_000:  # Fazla gürültülü görüntü
                return 0.0
    if count < max(80, 2 * len(columns)) or len(columns) < 20 or columns[-1][0] - columns[0][0] < width / 4:
        return 0.0

    def score(angle):
        # Doğru açıda, farklı sütunların izleri aynı satırlarda yoğunlaşır.
        slope = tan(radians(angle))
        margin = ceil(width / 10)
        rows = [0] * (height + 2 * margin + 1)
        for x, ys in columns:
            offset = margin - round(x * slope)
            for y in ys:
                rows[y + offset] += 1
        return sum((a + b) ** 2 for a, b in zip(rows, rows[1:]))

    coarse = max(range(-21, 22), key=lambda n: score(n / 4)) * 25
    angle = max(range(coarse - 24, coarse + 25, 2), key=lambda n: score(n / 100)) / 100
    if 0.2 <= abs(angle) <= 5.03 and score(angle) > score(0) * 1.2:
        return min(5.0, max(-5.0, angle))
    return 0.0


def improve_scan(dpi, width, height, pixels):
    """Saat yönünün tersine uygulanan açıyı derece olarak bildir."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("--enhance-scans için Pillow paketini kurun.") from exc

    if min(width, height) <= 0 or max(width, height) > 5001 or len(pixels) != width * height:
        raise ValueError("Geçersiz tarama boyutu")
    image = Image.frombuffer("L", (width, height), pixels, "raw", "L", 0, 1)
    # Toz zerrelerini ve beyaz kenar boşluklarını uç değer sayma.
    counts = list(accumulate(image.histogram()))
    ink = next(i for i, n in enumerate(counts) if n >= counts[-1] / 1000)
    paper = next(i for i, n in enumerate(counts) if n >= counts[-1] * 0.8)
    stretch = paper >= 128 and 24 <= paper - ink < 190
    if stretch:
        image = image.point(lambda v: (v - ink) * 255 / (paper - ink))
        pixels = image.tobytes()
    angle = _deskew_angle(dpi, width, height, pixels)
    if angle:
        image = image.rotate(angle, Image.Resampling.BILINEAR, expand=True, fillcolor=255)
        # Tamamen beyaz kalan dolguyu atınca farklı eğimdeki sayfaların
        # tablo konumları karşılaştırılabilir. Kenarda iz varsa alanı koru.
        dx, dy = (image.width - width) // 2, (image.height - height) // 2
        margins = ((0, 0, dx, image.height), (dx + width, 0, image.width, image.height),
                   (dx, 0, dx + width, dy), (dx, dy + height, dx + width, image.height))
        if all(image.crop(box).getextrema() in (None, (255, 255)) for box in margins):
            image = image.crop((dx, dy, dx + width, dy + height))
        pixels = image.tobytes()
    info = {"rotation_degrees": angle, "contrast_stretched": stretch}
    return image.width, image.height, pixels, info
