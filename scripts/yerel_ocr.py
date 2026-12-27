"""Seçili PDF sayfalarını tek tek Tesseract'a verir. Sayfa görüntüsü diske yazılmaz."""
import bisect, math, re, shutil, subprocess, time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from functools import partial

import pypdfium2 as pdfium


class OcrError(Exception):
    """İstenen OCR işlemi tamamlanamadı."""


@dataclass
class PageText:
    lines: list[str]
    candidate: bool = False
    # Düz metindeki [başlangıç, bitiş) satırları, hücreleri ve elle bakılacak (satır, sütun) çiftleri.
    table: tuple[int, int, list[list[str]]] | None = None
    uncertain: tuple[tuple[int, int], ...] = ()
    # Satır filtrelerinden sonra tablo korunursa çağrılır.
    read_numbers: Callable[[], tuple[dict, ...]] | None = None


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


def _check_numbers(cells, boxes, uncertain, read_cell):
    """Sayı içeren hücreleri tekrar oku. İkinci okuma da yanılabilir, ilk metni değiştirme."""
    deadline = time.monotonic() + _CHECK_SECONDS
    targets = [(r, c) for r, c in boxes if any(ch.isdigit() for ch in cells[r][c])]
    targets.sort(key=lambda rc: ((rc[0] + 1, rc[1] + 1) not in uncertain, rc))
    checks = []
    for i, (r, c) in enumerate(targets):
        check = {"row": r + 1, "column": c + 1, "status": "skipped"}
        checks.append(check)
        remaining = deadline - time.monotonic()
        if i >= _MAX_CHECKS or remaining <= 0:
            continue
        try:
            second = " ".join(read_cell(r, c, boxes[r, c], min(3, remaining)).split())
        except OcrError:
            second = ""
        first = " ".join(cells[r][c].split())
        if not second:
            check["status"] = "unreadable"
        elif first == second:
            check["status"] = "match"
        else:
            check.update(status="different", first=first, second=second)
    return tuple(sorted(checks, key=lambda check: (check["row"], check["column"])))


def _positioned(tsv, xs, ys, pixels, width, dpi, *, read_cell=None):
    """Tesseract sözcüklerini tam sığdıkları hücreye yerleştir. Belirsizlikte düz OCR'a dön."""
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
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= len(pixels) // width and 0 <= confidence <= 100):
            return None
        lines.setdefault(tuple(fields[1:5]), []).append((x, y, x + w, y + h, word, confidence))

    before, inside, after, uncertain = [], [], [], set()
    cells = [[""] * (len(xs) - 1) for _ in range(len(ys) - 1)]
    boxes = {}
    for words in lines.values():
        text = " ".join(word[4] for word in words)
        if all(word[3] <= ys[0] for word in words):
            before.append(text)
        elif all(word[1] >= ys[-1] for word in words):
            after.append(text)
        else:
            inside.append(text)
            for x, y, right, bottom, word, confidence in words:
                r, c = bisect.bisect_left(ys, y) - 1, bisect.bisect_left(xs, x) - 1
                if not (0 <= r < len(ys) - 1 and 0 <= c < len(xs) - 1 and
                        right < xs[c + 1] and bottom < ys[r + 1]):
                    return None
                cells[r][c] = (cells[r][c] + " " + word).strip()
                if read_cell is not None:
                    left, top, x2, y2 = boxes.get((r, c), (x, y, right, bottom))
                    boxes[r, c] = min(left, x), min(top, y), max(x2, right), max(y2, bottom)
                if confidence < 80:
                    uncertain.add((r + 1, c + 1))
    if not any(cells[0]) or not any(any(row) for row in cells[1:]) or sum(map(any, zip(*cells))) < 2:
        return None
    for r, row in enumerate(cells):
        for c, cell in enumerate(row):
            if not cell and _has_ink(pixels, width, dpi, xs[c], ys[r], xs[c + 1], ys[r + 1]):
                return None
    checks = partial(_check_numbers, cells, boxes, uncertain, read_cell) if read_cell is not None else None
    return PageText(before + inside + after, True, (len(before), len(before) + len(inside), cells),
                    tuple(sorted(uncertain)), checks)


def _read_page(page, exe, lang, label, tables, *, check_numbers=False):
    dpi, width, height, pixels = _render(page)
    grid = None
    if tables:
        from tarama_izgara import grid_candidate
        grid = grid_candidate(pixels, width, height, dpi)
    image = f"P5\n{width} {height}\n255\n".encode("ascii") + pixels
    command = [exe, "stdin", "stdout", "-l", lang, "--dpi", str(dpi)]
    if grid and grid[0]:
        xs, ys = grid

        def read_cell(r, c, box, timeout):
            bounds = xs[c], ys[r], xs[c + 1], ys[r + 1]
            pgm = _cell_image(pixels, width, dpi, bounds, box)
            return _run(command + ["--psm", "6"], label, pgm, timeout=timeout)

        # Dil verisinin yanında ayrıca bir configs/tsv dosyası gerekmesin.
        tsv = _run(command + ["-c", "tessedit_create_tsv=1"], label, image)
        positioned = _positioned(tsv, xs, ys, pixels, width, dpi, read_cell=read_cell if check_numbers else None)
        if positioned is not None:
            return positioned
    text = _run(command, label, image)
    return PageText([line.strip() for line in text.splitlines() if line.strip()], candidate=grid is not None)


def recognize(path, numbers, lang, *, tables=False, check_numbers=False):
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
                    result = _read_page(page, exe, lang, label, tables, check_numbers=check_numbers)
                yield number, result
    except (OSError, ValueError, pdfium.PdfiumError) as exc:
        raise OcrError(f"{label}: PDF okunamadı: {exc}") from exc
