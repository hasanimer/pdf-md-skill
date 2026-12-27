"""OCR ön işlemini küçük, tekrarlanabilir görüntülerle denetle."""
from pathlib import Path
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tarama_duzelt import improve_scan
from tarama_izgara import grid_candidates


def _table(ink=0, paper=255):
    image = Image.new("L", (800, 600), paper)
    draw = ImageDraw.Draw(image)
    for x in (100, 300, 500, 700):
        draw.line((x, 100, x, 500), ink, 4)
    for y in (100, 200, 300, 400, 500):
        draw.line((100, y, 700, y), ink, 4)
    return image


def test_enhance_normal_and_blank(tmp):
    """Düz taramayı veya mürekkep izi olmayan kâğıdı değiştirme."""
    for image in (_table(), Image.new("L", (350, 500), 230)):
        pixels = image.tobytes()
        w, h, result, info = improve_scan(150, *image.size, pixels)
        assert (w, h) == image.size and result == pixels
        assert info == {"contrast_stretched": False, "rotation_degrees": 0.0}


def test_enhance_low_contrast(tmp):
    image = _table(180, 240)
    pixels = image.tobytes()
    assert grid_candidates(pixels, *image.size, 150) is None
    w, h, result, info = improve_scan(150, *image.size, pixels)
    assert info == {"contrast_stretched": True, "rotation_degrees": 0.0}
    assert result == _table().tobytes()
    assert grid_candidates(result, w, h, 150)


def test_enhance_skew_both_directions(tmp):
    """Soluk ve eğik ızgarada satır ve sütunlar geri kazanılmalı."""
    for angle in (1.75, -2.6):
        image = _table(180, 240).rotate(angle, Image.Resampling.BICUBIC, fillcolor=240)
        w, h, result, info = improve_scan(150, *image.size, image.tobytes())
        assert (w, h) == image.size and info["contrast_stretched"]
        assert abs(angle + info["rotation_degrees"]) < 0.1
        grid, = grid_candidates(result, w, h, 150, deskewed=True)
        assert (len(grid.xs), len(grid.ys), grid.spans) == (4, 5, {})


def test_enhance_preserve_corners(tmp):
    """Dönüşte sayfa dışına taşan mürekkep izi için alanı genişlet."""
    for angle in (3, -3):
        image = _table().rotate(angle, fillcolor=255)
        ImageDraw.Draw(image).rectangle((0, 0, 10, 10), 0)
        w, h, result, info = improve_scan(150, *image.size, image.tobytes())
        assert w > image.width and h > image.height and len(result) == w * h
        assert abs(info["rotation_degrees"] + angle) < 0.1
        # Sol üst iz saat yönünde üst kenarı, ters yönde sol kenarı aşar.
        dx, dy = (w - image.width) // 2, (h - image.height) // 2
        right, bottom = (100, dy) if angle > 0 else (dx, 100)
        assert sum(result[y * w:y * w + right].count(0) for y in range(bottom)) >= 80


def test_enhance_ambiguous(tmp):
    """Aşırı eğim, tek çizgi ve yoğun gürültüde güvenilmez dönüş yapma."""
    line = Image.new("L", (800, 600), 255)
    ImageDraw.Draw(line).line((0, 100, 799, 140), 0, 2)
    noise = Image.frombytes("L", (800, 600), (bytes(800) + b"\xff" * 800) * 300)
    for image in (_table().rotate(9, fillcolor=255), line, noise):
        result = improve_scan(150, *image.size, image.tobytes())
        assert result[2] == image.tobytes() and result[3]["rotation_degrees"] == 0


def test_enhance_grid_shadow(tmp):
    """Yalnız düzeltilen görüntüde tam bir kenarın bitişiğindeki gölgeyi kabul et."""
    image = _table()
    # Gölge üst çizgiye değmeli ve mevcut dikey çizginin dışında kalmalı.
    x = next(x for x in range(300, 500) if image.getpixel((x, 150)) == 255)
    ImageDraw.Draw(image).line((x, 100, x, 175), 0)
    pixels = image.tobytes()
    assert grid_candidates(pixels, *image.size, 150) == []
    grid, = grid_candidates(pixels, *image.size, 150, deskewed=True)
    assert (len(grid.xs), len(grid.ys), grid.spans) == (4, 5, {})


def test_enhance_broken_grid(tmp):
    """Kısmi, soluk ve kesik ayraçlar dönüşten sonra da birleşim sayılmaz."""
    for gap, step in ((24, 100), (3, 10)):
        image = _table(180, 240)
        draw = ImageDraw.Draw(image)
        for y in range(230, 289, step):
            draw.rectangle((295, y, 305, y + gap), 240)
        for angle in (0, -2.6):
            skewed = image.rotate(angle, Image.Resampling.BICUBIC, fillcolor=240)
            w, h, result, _ = improve_scan(150, *skewed.size, skewed.tobytes())
            assert grid_candidates(result, w, h, 150, deskewed=True) == []


def test_enhance_invalid_input(tmp):
    """Geçersiz veya görüntüleyicinin sınırını aşan boyutları reddet."""
    for w, h, data in ((200, 100, b"abc"), (5002, 1, bytes(5002)), (0, 0, b"")):
        try:
            improve_scan(150, w, h, data)
        except ValueError:
            continue
        raise AssertionError("Geçersiz tarama kabul edildi.")
