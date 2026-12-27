"""Seçili PDF sayfalarını tek tek Tesseract'a verir. Sayfa görüntüsü diske yazılmaz."""
import math, re, shutil, subprocess
from contextlib import closing

import pypdfium2 as pdfium


class OcrError(Exception):
    """İstenen OCR işlemi tamamlanamadı."""


def _run(command, label, image=None):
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


def _pgm(page):
    # A3'e kadar 300 dpi. Büyük sayfalarda gri görüntüyü kenar başına 5000 pikselde sınırla.
    size = page.get_size()
    if not all(math.isfinite(d) and d > 0 for d in size):
        raise ValueError("sayfa boyutu geçersiz")
    dpi = int(min(300, 5000 * 72 / max(size)))
    if dpi < 72:
        raise ValueError("sayfa OCR için çok büyük, önce daha küçük sayfalara böl")
    with closing(page.render(scale=dpi / 72, grayscale=True, limit_image_cache=True)) as bitmap:
        # PdfBitmap.new_native gri görüntüyü satır dolgusu olmadan verir.
        return dpi, f"P5\n{bitmap.width} {bitmap.height}\n255\n".encode("ascii") + bitmap.buffer


def recognize(path, numbers, lang):
    """1'den başlayan sayfa numaraları için sırayla (numara, metin satırları) üretir."""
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
                    dpi, image = _pgm(page)
                text = _run([exe, "stdin", "stdout", "-l", lang, "--dpi", str(dpi)], label, image)
                del image
                yield number, [line.strip() for line in text.splitlines() if line.strip()]
    except (OSError, ValueError, pdfium.PdfiumError) as exc:
        raise OcrError(f"{label}: PDF okunamadı: {exc}") from exc
