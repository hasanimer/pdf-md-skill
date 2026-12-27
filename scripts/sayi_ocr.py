"""İsteğe bağlı, yalnız ölçüleri ve okumaları uyuşan adet sütunlarında sayı düzeltmesi."""
import re
import time
from statistics import median


_HEADINGS = {"adet", "miktar", "tane", "qty", "quantity", "count", "units"}
_INTEGER = re.compile(r"[1-9][0-9]{3,11}")
_SLASH = re.compile(r"([1-9][0-9]{0,10})/([0-9]{1,11})")
_DATE = re.compile(r"(?:[1-9]|[12][0-9]|3[01])/(?:0[1-9]|1[0-2]|(?:19|20)[0-9]{2})"
                   r"|(?:19|20)[0-9]{2}/(?:0?[1-9]|1[0-2])")


def _compatible(text, digits):
    """OCR'ın ürettiği sayıyı denetle. Eğik çizgiden sayı türetme."""
    match = _SLASH.fullmatch(text)
    if not match or _DATE.fullmatch(text):
        return False
    left, right = match.groups()
    return digits == left + "7" + right or (left.endswith("7") and digits == left + right)


def valid_correction(check):
    """Raporda iki özgün okumayı ve düzeltmenin hangi okumayla doğrulandığını koru."""
    row, first, second = check.get("row"), check.get("first"), check.get("second")
    digits, support = check.get("corrected"), check.get("support")
    if (check.get("status") != "different" or type(row) is not int or row < 2
            or not all(isinstance(value, str) for value in (first, second, digits))
            or first == second or not _INTEGER.fullmatch(digits) or not _compatible(first, digits)):
        return False
    return ((support == "second" and second == digits)
            or (support == "word" and _compatible(second, digits)))


def _column_size(table, r, c, candidates):
    """Tek tip adet sütununda en az üç güvenilir örneğin yazı boyutunu karşılaştır."""
    header = (table.cells[0][c] or "").strip().replace("İ", "i").lower()
    if header not in _HEADINGS or (0, c) in table.uncertain or (0, c) in table.grid.spans:
        return None
    widths, heights, sizes = [], [], set()
    integers = count = 0
    for i, row in enumerate(table.cells[1:], 1):
        value = row[c]
        if value is None or (i, c) in table.grid.spans:
            return None
        if not value:
            continue
        count += 1
        if _INTEGER.fullmatch(value):
            integers += 1
            sizes.add(len(value))
            if (i, c) not in table.uncertain:
                x, y, right, bottom = table.boxes[i, c]
                widths.append(right - x)
                heights.append(bottom - y)
        elif (i, c) not in candidates:
            # İki okumada da aynen görülen kesir varsa sütun yalnız tamsayı içermeyebilir.
            return None
    if len(widths) < 3 or len(sizes) != 1 or 4 * integers < 3 * count:
        return None
    # Gerçek bir kesir çizgisi çoğu yazı tipinde kutunun enini veya boyunu değiştirir.
    x, y, right, bottom = table.boxes[r, c]
    width, height = median(widths), median(heights)
    if abs(right - x - width) > 0.08 * width or abs(bottom - y - height) > 0.08 * height:
        return None
    return sizes.pop()


def correct_integers(tables, checks, read_digits, deadline):
    """Yalnız iki hücre okuması aynı tamsayıyı verdiğinde ilk sayfa okumasını düzelt."""
    candidates = [set() for _ in tables]
    for check in checks:
        if check["status"] != "different" or check["row"] < 2:
            continue
        first, second = check["first"], check["second"]
        if not _SLASH.fullmatch(first) or _DATE.fullmatch(first):
            continue
        if (_INTEGER.fullmatch(second) and _compatible(first, second)) or _SLASH.fullmatch(second):
            candidates[check.get("table", 1) - 1].add((check["row"] - 1, check["column"] - 1))

    changes = []
    for check in checks:
        index = check.get("table", 1) - 1
        table = tables[index]
        r, c = check["row"] - 1, check["column"] - 1
        if (r, c) not in candidates[index] or table.cells[r][c] != check["first"]:
            continue
        size = _column_size(table, r, c, candidates[index])
        if not size:
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        bounds, box = table.bounds(r, c), table.boxes[r, c]
        digits = read_digits(bounds, box, min(3, remaining))
        support = "second" if check["second"] == digits else "word"
        if len(digits) != size or not valid_correction(dict(check, corrected=digits, support=support)):
            continue
        if support == "word":
            # İkinci okumada da çizgi varsa serbest sözcük okuması ayrıca doğrulamalı.
            remaining = deadline - time.monotonic()
            if remaining <= 0 or read_digits(bounds, box, min(3, remaining), word=True) != digits:
                continue
        changes.append((table, r, c, check, digits, support))

    # Bir düzeltme aynı sütunda başka bir değişiklik için kanıt sayılmasın.
    for table, r, c, check, digits, support in changes:
        table.cells[r][c] = digits
        check.update(corrected=digits, support=support)
