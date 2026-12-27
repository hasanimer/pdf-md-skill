"""Seçili PDF sayfalarını tek tek Tesseract'a verir. Sayfa görüntüsü diske yazılmaz."""
import bisect, math, re, shutil, subprocess, time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from functools import partial

import pypdfium2 as pdfium

from pdfmotor import _grid_cells
from tarama_izgara import Grid, grid_candidates


class OcrError(Exception):
    """İstenen OCR işlemi tamamlanamadı."""


@dataclass
class ScannedTable:
    start: int  # Düz metinde [start, end) satırları
    end: int
    grid: Grid
    cells: list[list[str | None]]  # None birleşik hücrenin devamı, "" gerçek boş hücre
    uncertain: set[tuple[int, int]]
    boxes: dict[tuple[int, int], tuple[int, int, int, int]]
    header_lines: set[int] = field(default_factory=set)

    def bounds(self, r, c):
        height, width = self.grid.spans.get((r, c), (1, 1))
        xs, ys = self.grid.xs, self.grid.ys
        return xs[c], ys[r], xs[c + width], ys[r + height]


@dataclass
class PageText:
    lines: list[str]
    candidate: bool = False
    tables: tuple[ScannedTable, ...] = ()
    # Satır filtrelerinden sonra yalnız korunan tablolarla çağrılır.
    read_numbers: Callable[[list[ScannedTable]], tuple[dict, ...]] | None = None
    # Sayfalar arası hizayı karşılaştırmak için görüntüyü saklamadan boyutunu taşı.
    raster: tuple[int, int, int] | None = None  # genişlik, yükseklik (piksel), dpi
    borderless: bool = False
    enhancement: dict | None = None


def _run(command, label, image=None, *, timeout=None):
    if timeout is None:
        timeout = 10 if image is None else 90
    try:
        result = subprocess.run(command, input=image, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise OcrError(f"{label}: Tesseract {timeout} saniyede tamamlanamadı.") from exc
    except OSError as exc:
        raise OcrError(f"{label}: Tesseract çalıştırılamadı: {exc}") from exc
    # Birden çok dilde, dillerden biri yüklenemese bile işlem başarılı dönebilir.
    if b"Failed loading language" in result.stderr:
        raise OcrError(f"{label}: Tesseract dil paketini yükleyemedi. İstenen dil paketlerini denetle.")
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[:300]
        raise OcrError(f"{label}: Tesseract hatası ({result.returncode}) {detail}".rstrip())
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OcrError(f"{label}: Tesseract çıktısı UTF-8 olarak okunamadı.") from exc


def _tesseract(lang):
    if not isinstance(lang, str) or not all(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", code)
                                            for code in lang.split("+")):
        raise OcrError("OCR dili geçersiz. Örnek dil kodları: tur, eng, tur+eng.")
    exe = shutil.which("tesseract")
    if not exe:
        raise OcrError("Tesseract bulunamadı. Tesseract'ı kur ve PATH'e ekle.")
    available = set(_run([exe, "--list-langs"], "OCR dilleri").splitlines())
    missing = [code for code in lang.split("+") if code not in available]
    if missing:
        raise OcrError(f"Tesseract dil paketi eksik: {', '.join(missing)}. "
                       "Dil paketini kur veya 'tesseract --list-langs' ile yüklü dilleri denetle.")
    return exe


def _render(page):
    # A3'e kadar 300 dpi. Büyük sayfalarda gri görüntüyü kenar başına 5000 pikselde sınırla.
    size = page.get_size()
    if not all(math.isfinite(d) and d > 0 for d in size):
        raise ValueError("sayfa boyutu geçersiz")
    dpi = int(min(300, 5000 * 72 / max(size)))
    if dpi < 72:
        raise ValueError("sayfa OCR için çok büyük, önce daha küçük sayfalara böl")
    with closing(page.render(scale=dpi / 72, grayscale=True, limit_image_cache=True)) as bitmap:
        # PdfBitmap.new_native gri görüntüyü satır dolgusu olmadan verir.
        return dpi, bitmap.width, bitmap.height, bytes(bitmap.buffer)


def _has_ink(pixels, width, dpi, left, top, right, bottom):
    """Tesseract'ın atladığı dolu hücreyi boş diye göstermemek için kenarların içine bak."""
    pad = max(3, dpi // 30)
    dark = 0
    for y in range(top + pad, bottom - pad):
        strip = pixels[y * width + left + pad:y * width + right - pad]
        dark += strip.translate(_INK).count(1)
        if dark >= max(4, (dpi // 60) ** 2):
            return True
    return False


_INK = bytes([1] * 160 + [0] * 96)
_HEADER = "level page_num block_num par_num line_num word_num left top width height conf text".split()


_MAX_CHECKS = 64
_CHECK_SECONDS = 10


def _cell_image(pixels, width, dpi, bounds, box):
    """İlk OCR'ın atladığı ayrı eksi işareti gibi izleri de ikinci okumaya kat."""
    x1, y1, x2, y2 = bounds
    left, top, right, bottom = box
    # Izgara çizgisinin yarı kalınlığını dışarıda bırak, tanınan sözcükleri kesme.
    edge = max(2, dpi // 48 + 1)
    x1, y1 = min(left, x1 + edge), min(top, y1 + edge)
    x2, y2 = max(right, x2 - edge + 1), max(bottom, y2 - edge + 1)
    for y in range(y1, y2):
        row = pixels[y * width + x1:y * width + x2].translate(_INK)
        start = row.find(b"\x01")
        if start >= 0:
            left, right = min(left, x1 + start), max(right, x1 + row.rfind(b"\x01") + 1)
            top, bottom = min(top, y), max(bottom, y + 1)
    pad = max(3, dpi // 20)
    left, top = max(left - pad, x1), max(top - pad, y1)
    right, bottom = min(right + pad, x2), min(bottom + pad, y2)
    crop = b"".join(pixels[y * width + left:y * width + right] for y in range(top, bottom))
    return f"P5\n{right - left} {bottom - top}\n255\n".encode("ascii") + crop


def _check_numbers(read_cell, tables, *, fix=False):
    """Önce ikinci okumaları tamamla. Ek kontroller de aynı sayfa bütçesini paylaşır."""
    deadline = time.monotonic() + _CHECK_SECONDS
    targets = sorted(((r, c) not in table.uncertain, index, r, c)
                     for index, table in enumerate(tables) for r, c in table.boxes
                     if any(ch.isdigit() for ch in table.cells[r][c]))
    checks = []
    for i, (_, index, r, c) in enumerate(targets):
        table = tables[index]
        check = {"row": r + 1, "column": c + 1, "status": "skipped"}
        if len(tables) > 1:
            check["table"] = index + 1
        checks.append(check)
        remaining = deadline - time.monotonic()
        if i >= _MAX_CHECKS or remaining <= 0:
            continue
        try:
            second = " ".join(read_cell(table.bounds(r, c), table.boxes[r, c], min(3, remaining)).split())
        except OcrError:
            second = ""
        first = " ".join(table.cells[r][c].split())
        if not second:
            check["status"] = "unreadable"
        elif first == second:
            check["status"] = "match"
        else:
            check.update(status="different", first=first, second=second)
    if fix and len(targets) < _MAX_CHECKS:
        from sayi_ocr import correct_integers

        budget = _MAX_CHECKS - len(targets)

        def read_digits(bounds, box, timeout, *, word=False):
            nonlocal budget
            timeout = min(timeout, deadline - time.monotonic(), 3)
            if not budget or timeout <= 0:
                return ""
            budget -= 1
            try:
                return read_cell(bounds, box, timeout, mode="word" if word else "digits").strip()
            except OcrError:
                return ""

        correct_integers(tables, checks, read_digits, deadline)
    return tuple(sorted(checks, key=lambda check: (check.get("table", 1), check["row"], check["column"])))


def _words(tsv, width, height):
    rows = iter(tsv.splitlines())
    if next(rows, "").split("\t") != _HEADER:
        return None
    lines = {}
    for row in rows:
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] not in ("1", "2", "3", "4", "5"):
            return None
        word = fields[11].strip()
        if fields[0] != "5" or not word:  # Tesseract çizgiler için boş sözcükler de döndürür.
            continue
        try:
            x, y, w, h = map(int, fields[6:10])
            confidence = float(fields[10])
        except ValueError:
            return None
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= height and 0 <= confidence <= 100):
            return None
        lines.setdefault(tuple(fields[1:5]), []).append((x, y, x + w, y + h, word, confidence))

    return lines


def _fill_table(grid, lines, start, pixels, width, dpi, check_numbers):
    """Birleşik hücreyi kapsadığı tüm konumlardan sol üst köşesine eşle."""
    xs, ys = grid.xs, grid.ys
    cells, owners = _grid_cells(len(ys) - 1, len(xs) - 1, grid.spans)
    table = ScannedTable(start, start + len(lines), grid, cells, set(), {})
    for index, words in enumerate(lines, start):
        for x, y, right, bottom, word, confidence in words:
            pos = bisect.bisect_right(ys, y) - 1, bisect.bisect_right(xs, x) - 1
            r, c = owners.get(pos, pos)
            x1, y1, x2, y2 = table.bounds(r, c)
            if not (x1 < x and y1 < y and right < x2 and bottom < y2):
                return None
            cells[r][c] = (cells[r][c] + " " + word).strip()
            if r == 0:
                table.header_lines.add(index)
            if check_numbers:
                left, top, x2, y2 = table.boxes.get((r, c), (x, y, right, bottom))
                table.boxes[r, c] = min(left, x), min(top, y), max(x2, right), max(y2, bottom)
            if confidence < 80:
                table.uncertain.add((r, c))
    if not any(cells[0]) or not any(any(row) for row in cells[1:]) or sum(map(any, zip(*cells))) < 2:
        return None
    for r, row in enumerate(cells):
        for c, cell in enumerate(row):
            if cell == "" and _has_ink(pixels, width, dpi, *table.bounds(r, c)):
                return None
    return table


def _region(word, grids):
    """Çift indisler tablo dışı metin, tek indisler tablo. Yan yana tablolar tek OCR satırı olabilir."""
    x, y, right, bottom = word[:4]
    above = 0
    beside = False
    for index, grid in enumerate(grids):
        if grid.ys[-1] <= y:
            above += 1
        elif grid.ys[0] < bottom:
            if grid.xs[0] < x and right < grid.xs[-1] and grid.ys[0] < y and bottom < grid.ys[-1]:
                return 2 * index + 1
            beside = True
    # Sınırda veya tablonun yanında kalan metnin sırasını tahmin etme.
    return None if beside else 2 * above


def _positioned(tsv, grids, pixels, width, dpi, *, read_cell=None, fix=False):
    lines = _words(tsv, width, len(pixels) // width)
    if not lines:
        return None
    regions = [{} for _ in range(2 * len(grids) + 1)]
    for key, words in lines.items():
        for word in words:
            index = _region(word, grids)
            if index is None:
                return None
            regions[index].setdefault(key, []).append(word)

    text, tables = [], []
    for index, region in enumerate(regions):
        groups = region.values()
        if index % 2:
            table = _fill_table(grids[index // 2], groups, len(text), pixels, width, dpi, read_cell is not None)
            if table is None:
                return None
            tables.append(table)
        elif 0 < index < len(regions) - 1:
            # İki tablo arasında alt tablonun başlığı üst tablonun notundan önce okunmuş olabilir.
            groups = sorted(groups, key=lambda words: min(w[1] for w in words))
        text.extend(" ".join(word[4] for word in words) for words in groups)
    checks = partial(_check_numbers, read_cell, fix=fix) if read_cell is not None else None
    return PageText(text, True, tuple(tables), checks, (width, len(pixels) // width, dpi))


def _read_page(page, exe, lang, label, tables, *, check_numbers=False, fix=False, enhance=False, borderless=False):
    dpi, width, height, pixels = _render(page)
    enhancement = None
    if enhance:
        from tarama_duzelt import improve_scan
        width, height, pixels, enhancement = improve_scan(dpi, width, height, pixels)
    deskewed = bool(enhancement and enhancement["rotation_degrees"])
    grids = grid_candidates(pixels, width, height, dpi, deskewed=deskewed) if tables else None
    image = f"P5\n{width} {height}\n255\n".encode("ascii") + pixels
    command = [exe, "stdin", "stdout", "-l", lang, "--dpi", str(dpi)]
    infer = borderless and grids is None
    if grids or infer:
        # Dil verisinin yanında ayrıca bir configs/tsv dosyası gerekmesin.
        tsv = _run(command + ["-c", "tessedit_create_tsv=1"], label, image)
        if infer:
            from cizgisiz import scan_grids
            words = _words(tsv, width, height)
            grids = (scan_grids(words, width, height) or None) if words else None
    if grids:
        def read_cell(bounds, box, timeout, *, mode="line"):
            pgm = _cell_image(pixels, width, dpi, bounds, box)
            options = ["--psm", {"line": "6", "digits": "7", "word": "8"}[mode]]
            if mode == "digits":
                options.extend(["-c", "tessedit_char_whitelist=0123456789"])
            return _run(command + options, label, pgm, timeout=timeout)

        positioned = _positioned(tsv, grids, pixels, width, dpi, read_cell=read_cell if check_numbers else None, fix=fix)
        if positioned is not None:
            positioned.borderless = infer
            positioned.enhancement = enhancement
            return positioned
    text = _run(command, label, image)
    return PageText([line.strip() for line in text.splitlines() if line.strip()], candidate=grids is not None,
                    enhancement=enhancement)


def recognize(path, numbers, lang, *, tables=False, check_numbers=False, fix=False, enhance=False, borderless=False):
    """1'den başlayan sayfa numaraları için sırayla (numara, PageText) üretir."""
    if not numbers:
        return
    exe = _tesseract(lang)
    label = "OCR"
    try:
        with closing(pdfium.PdfDocument(path)) as doc:
            for number in numbers:
                label = f"OCR s. {number}"
                if not 1 <= number <= len(doc):
                    raise ValueError("sayfa numarası belgenin dışında")
                with closing(doc[number - 1]) as page:
                    result = _read_page(page, exe, lang, label, tables, check_numbers=check_numbers,
                                        fix=fix, enhance=enhance, borderless=borderless)
                yield number, result
    except (OSError, ValueError, pdfium.PdfiumError) as exc:
        raise OcrError(f"{label}: PDF okunamadı: {exc}") from exc
