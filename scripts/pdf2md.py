# /// script
# requires-python = ">=3.10"
# dependencies = ["pypdfium2>=5,!=5.5.0,<6", "Pillow>=10.4,<13", "XlsxWriter>=3.2,<4"]
# ///
"""PDF'leri yapısal Markdown'a çevirir. Taranmış sayfalar için convert --ocr kullanılabilir.

Alt komutlar:
  probe   girdi.pdf [...]                yapıyı raporlar, başlık eşlemesi önerir
  convert girdi.pdf cikti_klasoru [...]  Markdown üretir (+ rapor JSON'u)
  verify  cikti.md girdi.pdf             çıktıyı bağımsız bir metin çıkarımıyla karşılaştırır

Çalıştırma: uv run pdf2md.py <alt komut> ...
"""
import argparse, collections, concurrent.futures, difflib, html, itertools, json, os, re, shutil, statistics, subprocess, sys, tempfile
import bisect, hashlib, unicodedata
from functools import partial

from karsilastir import BULLET_CHARS, LIGATURES, SCRIPT_DIGITS, clean, compare, is_pua, md_plain, restore_colons, strip_dropped
from pdfmotor import Document, PdfError, _grid_cells, has_eof

SYMBOL_FONTS = ("opensymbol", "symbol", "wingdings", "webdings", "zapfdingbats", "dingbats")
OMISSION = re.compile(r"^[\[(]?\s*(…|\.{3,})\s*[\])]?$")   # tek başına duran atlama işareti
TOC_LINE = re.compile(r"(\.{4,}|…{2,}|(\. ){4,}|_{4,})[\s\u200b.…]*(\d+|[ivxlcdm]+)[\s\u200b]*$", re.I)
TOC_MARKS = ("....", "……", ". . . . ", "____")      # TOC_LINE bunlardan biri olmadan eşleşmez; aramak desenden çok ucuzdur
TOC_HEAD = re.compile(r"(i\u0307?çindekiler|contents|tableofcontents)")
LIST_HEAD = re.compile(r"(tablo|şekil|çizelge|grafik|resim|harita|table|figure|ek(ler)?(listesi)?$)")
PAGE_NO = re.compile(r"^(sayfa|page|s\.|p\.)?\s*[-–—]?\s*\d+\s*([/|]\s*\d+)?\s*[-–—]?$", re.I)
SENT_END = re.compile(r"[.:;!?…]['\"”’)\]]?$")
SMALL = 0.9             # gövdeden bu kadar punto küçük satır dipnot sayılır
NOTE_NO = re.compile(r"\(?(\d{1,4})\)?\s?\D")
LIST_NO = re.compile(r"(\(?\d{1,3}[.)]|\(\d{1,3}\)|\(?[a-zçğıöşü]\)|[-–])\s", re.I)
DECIMAL_NO = re.compile(r"(\d{1,2}(?:\.\d{1,2})*)(?:\.?\s+\S|\.(?=[^\W\d_]))")
OWN_NO = re.compile(r"(MADDE|Madde)\s+\d|\(?(\d{1,3}|[^\W\d_]|[IVX]+)[.)]\s")      # numarası olan satır yeni başlıktır
HEAD_NO = re.compile(r"\W*((GEÇİCİ|EK|Geçici|Ek)\s+)?(MADDE|KARAR|KISIM|BÖLÜM|KİTAP|EK|OLAY|SORU|Madde|Karar|Kısım|Bölüm|Kitap|Ek|Olay|Soru)"
                     r"(\s+(NO|No)\b)?\W*\d+(\s*/\s*\w{1,3})?\W*$")   # sayfa numarası değil
CASE_NO = re.compile(r"\b(E|K|Esas|Karar)\b\D{0,8}\d{4}\s*/\s*\d+")
ARTICLE = re.compile(r"(MADDE|Madde)\s+\d")
ARTICLE_TEXT = re.compile(r"((GEÇİCİ|MUVAKKAT|EK)\s+)?MADDE\s*\d*\s*\.?\s*[-–—]\s*[^\W_]")     # metni aynı satırda başlayan madde
# Kanun dergisinin üstbilgisi: "No. 245 — 464 — 11 . 6 . 1963", "1844 — 56 — 20 . 2 . 1975", "No. 4748 — 616 — 5. VI. 1945"
GAZETTE = re.compile(r"(No\W{1,3})?\d{1,5}\s*[-–—]\s*(\d{1,5})\s*[-–—]\s*\d{1,2}\s*[.,]\s*(?:\d{1,2}|[IVX](?:\s?[IVX]){0,3})\s*[.,]\s*(?:1[89]|20)\d\d\W*$")
UNIT = re.compile(r"(?:\w+ )?\w+(?:NC[İIUÜ]|nc[iıuü]) (KİTAP|KISIM|BÖLÜM|AYI?RIM|Kitap|Kısım|Bölüm|Ayı?rım)\W*(?:\(\d+\)\W*)*$")
RTL = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff](?:[^\w\n]*[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff])*")
SUPERSCRIPT = re.compile(r"(?=.*[\d*∗†‡])[\d*∗†‡,()\s]{1,9}$")
BAND = 0.12             # sayfanın üst ve alt kuşağı (üstbilgi/altbilgi aranır)
WIDE_BAND = 0.2         # metin alanı dar sayfada altbilgi bu kuşağa da girer
MAX_TABLE_CELLS = 10000  # HTML tablosu yazılırken ve raporu okunurken aynı sınır
CELL_STYLE = re.compile(r"</?(?:strong|em|sup)>")


def size_key(size):
    return round(size * 2) / 2


def fmt_key(key):
    return f"{key[0]:g}{'b' if key[1] else ''}"


def parse_key(text):
    text = text.strip().lower()
    return (size_key(float(text.rstrip("b"))), text.endswith("b"))


def style_of(line):
    return line["size"], line["allbold"]


def squash(text):
    return re.sub(r"[\W_]+", "", norm_title(text))


def norm_title(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip().casefold()


def die(message):
    sys.exit("HATA: " + message)


# ---------------------------------------------------------------- satır çıkarma

def page_rows(pieces):
    """Sayfadaki parçaları görsel satırlara toplar. Dönen: (satırlar, çok sütun mu).

    Motor, büyük boşlukta ya da taban çizgisi değişince yeni parça başlatır. Parçalar taban
    çizgisine göre yeniden birleşir; üst ve alt simgeler (küçük punto, kaymış taban çizgisi)
    ait oldukları satıra katılır.
    """
    pieces, lines = sorted(pieces, key=lambda p: (p["base"], p["x0"])), []
    for p in pieces:
        home = next((row for row in reversed(lines[-6:]) if abs(row["base"] - p["base"]) <= 0.3 * min(row["size"], p["size"])), None)
        if home is None:
            lines.append({"y0": p["y0"], "y1": p["y1"], "base": p["base"], "size": p["size"], "pieces": [p]})
            continue
        words = "".join(s["text"] for s in p["spans"])
        if any(abs(q["x0"] - p["x0"]) < 1.5 and abs(q["base"] - p["base"]) < 1
               and "".join(s["text"] for s in q["spans"]) == words for q in home["pieces"]):
            home.setdefault("twice", []).append(words)      # kalın görünsün diye üst üste ikinci kez basılmış
            continue
        home["pieces"].append(p)
        # Simgenin ardındaki kalkık boşluk gövde puntosunda olabilir: satırın ölçüsünü görünen metin belirler
        ink, had = bool(words.strip()), any(s["text"].strip() for q in home["pieces"][:-1] for s in q["spans"])
        if (ink, p["size"]) > (had, home["size"]):
            home.update(base=p["base"], size=p["size"], y0=p["y0"], y1=p["y1"])

    def holds(big, small):
        """Üst/alt simge satırının içinde durur. Satıra dikeyde yalnız kısmen değen ve yatayda metnin üstüne binen
        parça ayrı bir satırdır (ör. sayfa sonunda kesilmiş satırdan artan dipnot işareti ile altındaki altbilgi)."""
        shared = min(big["y1"], small["y1"]) - max(big["y0"], small["y0"])
        if any(len("".join(s["text"] for s in p["spans"]).strip()) > 12 and min(q["x1"], p["x1"]) - max(q["x0"], p["x0"]) > 2
               for q in big["pieces"] for p in small["pieces"]):
            return False
        return small["size"] <= 0.8 * big["size"] and abs(big["base"] - small["base"]) <= 0.6 * big["size"] and shared > 0 \
            and (shared >= 0.8 * min(big["y1"] - big["y0"], small["y1"] - small["y0"])
                 or not any(min(q["x1"], p["x1"]) - max(q["x0"], p["x0"]) > 2 for q in big["pieces"] for p in small["pieces"]))

    rows = []
    for row in sorted(lines, key=lambda r: -r["size"]):     # büyükten küçüğe: simgenin simgesi de satırını bulur
        homes = [big for big in rows if abs(big["base"] - row["base"]) <= big["size"] and holds(big, row)]
        if homes:                       # simge iki satırın arasındaysa yakın olanınındır
            min(homes, key=lambda big: abs(big["base"] - row["base"]))["pieces"] += row["pieces"]
        else:
            rows.append(row)
    rows.sort(key=lambda r: r["base"])
    split = 0
    for row in rows:
        ps = sorted(row["pieces"], key=lambda p: p["x0"])
        for a, b in zip(ps, ps[1:]):
            if b["x0"] - a["x1"] > max(12, 1.5 * row["size"]) \
                    and len("".join(s["text"] for s in a["spans"]).strip()) >= 12 \
                    and len("".join(s["text"] for s in b["spans"]).strip()) >= 12:
                split += 1
                break
    multicol = split >= max(4, 0.3 * len(rows)) or has_gutter(pieces)
    return rows, multicol


def has_gutter(pieces):
    """Taban çizgileri hizalanmayan iki sütun: satırlar yan yana gelmez ama sayfayı bir oluk böler.

    Geniş parçaların bir öbeği oluğun tümüyle solunda, bir öbeği tümüyle sağında kalır, oluğu
    kesen parça yok gibidir ve iki öbek dikeyde aynı aralığı paylaşır.
    """
    wide = [p for p in pieces if len("".join(s["text"] for s in p["spans"]).strip()) >= 12]
    need = max(8, 0.3 * len(wide))
    if len(wide) < 2 * need:
        return False
    size = statistics.median(p["size"] for p in wide)
    for g in sorted({round(p["x0"]) for p in wide})[1:]:
        right = [p for p in wide if p["x0"] >= g - 1]
        left = [p for p in wide if p["x1"] <= g - 6]
        if len(right) < need or len(left) < need or len(wide) - len(left) - len(right) > 0.05 * len(wide):
            continue
        shared = min(max(p["y1"] for p in left), max(p["y1"] for p in right)) \
            - max(min(p["y0"] for p in left), min(p["y0"] for p in right))
        if shared > 8 * size:
            return True
    return False


def read_rtl(spans):
    """Satır soldan sağa toplandığı için Arapça ve İbranice alıntının harfleri terstir; okunma sırasına çevrilir."""
    text = RTL.sub(lambda m: m.group()[::-1], "".join(s["text"] for s in spans))
    for s in spans:
        s["text"], text = text[:len(s["text"])], text[len(s["text"]):]


def build_line(row, pageno, page_h, cell=False):
    spans, x1, bullet, text_x0 = [], None, False, None
    for p in sorted(row["pieces"], key=lambda p: p["x0"]):
        kept = []
        # Dipnot işareti: satırın üstünde duran küçük rakam ya da yıldız. İşaretlenmezse önündeki sayıya
        # yapışır ("madde 5³" -> "madde 53").
        sup = p["size"] <= 0.8 * row["size"] and row["base"] - p["base"] >= 0.15 * row["size"] \
            and bool(SUPERSCRIPT.match("".join(s["text"] for s in p["spans"]).strip()))
        for s in p["spans"]:
            text = s["text"].translate(LIGATURES)
            symbol = any(f in s["font"].lower() for f in SYMBOL_FONTS)
            if not cell and symbol and not spans and not kept and len(text.strip()) <= 2:
                bullet = bullet or bool(text.strip())      # satır başındaki simge = madde imi
                continue
            if text:
                kept.append({**s, "text": text, "sup": sup})
        if not kept:
            continue
        if spans and p["x0"] - x1 > 1.2 and not spans[-1]["text"].endswith(" ") \
                and not kept[0]["text"].startswith(" "):
            spans.append({**spans[-1], "text": " ", "sup": False})
        if text_x0 is None:
            text_x0 = p["x0"]
        spans += kept
        x1 = p["x1"]
    text = "".join(s["text"] for s in spans)
    stripped = text.lstrip()
    if not cell and stripped and (stripped[0] in BULLET_CHARS or is_pua(stripped[0])) \
            and (len(stripped) == 1 or stripped[1] in " \t "):
        bullet = True
        cut = len(text) - len(stripped) + 1
        for s in spans:
            take = min(cut, len(s["text"]))
            s["text"], cut = s["text"][take:], cut - take
        spans = [s for s in spans if s["text"]]
        text = "".join(s["text"] for s in spans)
    soft = text.rstrip().endswith("\xad")       # satır sonu yumuşak tire: sözcük sürüyor
    for s in spans:
        s["text"] = s["text"].replace("\xad", "")
    spans = [s for s in spans if s["text"]]
    if RTL.search(text):
        read_rtl(spans)
    text = "".join(s["text"] for s in spans)
    visible = [s for s in spans if s["text"].strip()]
    line = {"page": pageno, "y0": row["y0"], "y1": row["y1"], "base": row["base"], "bullet": bullet,
            "spans": spans, "text": text.strip(), "soft": soft, "twice": row.get("twice", ()),
            "ends_space": text.endswith((" ", " ")) and not soft,
            "rel_y": ((row["y0"] + row["y1"]) / 2) / page_h if page_h else 0.5}
    if "chart" in row:
        line.update(chart=row["chart"], in_grid=True)
    if visible:
        sizes = collections.Counter()
        for s in visible:
            sizes[size_key(s["size"])] += len(s["text"].strip())
        line["size"] = sizes.most_common(1)[0][0]
        line["allbold"] = all(s["bold"] for s in visible)
        line["x0"], line["x1"] = text_x0, x1
    return line


def table_regions(page):
    """Tablo sınırları ve varsa hücre düzeni. Aynı hizadaki tablolar soldan sağa okunur."""
    def overlap(a, b):
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

    grids = [(xs, ys, {}) for xs, ys in page.grid_boxes] + page.merged_grids
    regions = [((xs[0], ys[0], xs[-1], ys[-1]), (xs, ys, spans)) for xs, ys, spans in grids]
    if 0 < len(grids) < page.grids:
        # Bozuk bir tablo da yanındaki sağlam tablodan ayrı, kendi yerinde okunmalı.
        # Birbiriyle çakışan adaylara veya iç içe bölgelere metin atama.
        for box in page.grid_bounds:
            if any(overlap(box, b) for b, _ in regions):
                continue
            if not any(b is not box and overlap(box, b) for b in page.grid_bounds):
                regions.append((box, None))
    regions.sort(key=lambda item: item[0][1])
    ordered = []
    start = 0
    while start < len(regions):
        top = regions[start][0][1]
        stop = start + 1
        while stop < len(regions) and regions[stop][0][1] <= top + 3:
            stop += 1
        ordered.extend((top, box, grid) for box, grid in sorted(regions[start:stop], key=lambda item: item[0][0]))
        start = stop
    return ordered


def horizontal_tables(page, bands, export=False):
    """Yalnız doğrulanmış alanların parçalarını normal metin akışından ayır."""
    from cizgisiz import horizontal_grid, split_gaps
    result, total, used = [], 0, set()
    for left, right, marks in bands:
        top, bottom = marks[0], marks[-1]
        pieces = [p for p in page.pieces if top <= p["base"] <= bottom
                  and p["x1"] >= left and p["x0"] <= right]
        if not pieces:
            continue
        local, _ = page_rows(pieces)
        grid = horizontal_grid(local, left, right, marks)
        if not grid:
            # Dar aralıklar yalnız sayısal sütunlar birbirini doğruluyorsa kullanılır.
            local = [{**row, "pieces": [q for p in row["pieces"] for q in split_gaps(p)]} for row in local]
            grid = horizontal_grid(local, left, right, marks, scores=True)
        if not grid:
            continue
        xs, ys, spans = grid
        total += (len(xs) - 1) * (len(ys) - 1)
        if total > MAX_TABLE_CELLS:
            return []
        table = ruled_table(page, local, xs, ys, spans, export=export)
        if table:
            if any(id(p) in used for p in pieces):
                return []
            used.update(map(id, pieces))
            local[0]["horizontal"] = True
            result.append(((left, top, right, bottom), local, table, pieces))
    return result


def table_rows(page, join_tables=False, *, export=False, horizontal=()):
    """Görsel satırları oluşturmadan önce yan yana tabloların parçalarını ayır."""
    blocks = [(box[1], local, table) for box, local, table, _ in horizontal]
    used = {id(p) for _, _, _, pieces in horizontal for p in pieces}
    regions = table_regions(page)
    groups, outside, blocked = [[] for _ in regions], [], set()
    for piece in page.pieces:
        if id(piece) in used:
            continue
        mid = (piece["y0"] + piece["y1"]) / 2
        low, high = sorted((mid, piece["base"]))
        hits = [i for i, (_, (x0, y0, x1, y1), _) in enumerate(regions)
                if low <= y1 and high >= y0 and piece["x0"] <= x1 and piece["x1"] >= x0]
        if len(hits) == 1:
            groups[hits[0]].append(piece)
        else:
            outside.append(piece)
            if hits and any(s["text"].strip() for s in piece["spans"]):
                blocked.update(hits)       # iki tabloyu kesen metni bölme, iki kez de yazma

    uncertain = False
    for i, ((top, _, grid), pieces) in enumerate(zip(regions, groups)):
        if i in blocked:
            outside.extend(pieces)
        elif pieces:
            local, columns = page_rows(pieces)
            table = ruled_table(page, local, *grid, join_tables=join_tables, export=export) if grid else None
            uncertain |= columns and table is None
            blocks.append((top, local, table))
    if horizontal:
        # Aynı üst kenardaki farklı tablo türlerinde de soldan sağa sırala.
        blocks.sort(key=lambda block: (block[0], min(p["x0"] for p in block[1][0]["pieces"])))
    plain, multicol = page_rows(outside)
    blocks.extend((row["base"], [row], None) for row in plain)
    rows, tables = [], []
    for _, group, table in sorted(blocks, key=lambda block: block[0]):
        if table:
            tables.append((len(rows), len(rows) + len(group), *table))
        rows.extend(group)
    return rows, multicol or uncertain, tables


def read_pages(path, first, last, tables=False, join_tables=False, *, borderless=False, columns=False, export=False):
    """Sayfaların satırları ve özellikleri: [(satırlar, {no, rotated, multicol, images, hidden})]."""
    out = []
    with Document(path) as doc:
        for page in doc.pages(first, last, grids=tables or columns, table_gaps=borderless):
            info = {"no": page.number, "rotated": page.rotated, "images": page.images,
                    "hidden": page.hidden, "broken": page.broken}
            bands, horizontal = [], []
            if borderless and not page.broken and not page.rotated and len(page.horizontal_rules) >= 3:
                from cizgisiz import horizontal_bands
                bands = horizontal_bands(page.horizontal_rules, page.grid_bounds, page.pieces)
                horizontal = horizontal_tables(page, bands, export)
            boxes = page.grid_bounds + [box for box, *_ in horizontal] if tables else []
            if boxes:
                info["grids"] = len(boxes)
                rows, info["multicol"], info["tables"] = table_rows(page, join_tables, export=export,
                                                                   horizontal=horizontal)
            else:
                rows, info["multicol"] = page_rows(page.pieces)
            # Eksik çizgileri çizgisiz tablo sayma. Sağlam çizgili tabloların
            # önünde veya arkasındaki bağımsız listeleri de aynı geçişte işle.
            clear = not page.broken and not page.rotated and len(info.get("tables", ())) == len(boxes)
            if borderless and rows and clear:
                from cizgisiz import text_grids
                found = info.setdefault("tables", [])
                # Çizgiyi kesen veya hizasız bir satırı ikinci kez çizgisiz tablo diye kabul etme.
                protected = page.grid_bounds + [(a, ys[0], b, ys[-1]) for a, b, ys in bands]
                for start, end, xs, ys in text_grids(rows, protected):
                    table = ruled_table(page, rows[start:end], xs, ys, {}, export=export)
                    if table:
                        rows[start]["borderless"] = True
                        found.append((start, end, *table))
                if len(found) > len(boxes):
                    found.sort(key=lambda t: t[0])
                    info["grids"] = len(found)
            if columns and rows and not page.broken:
                # Tamamlanamayan bir çizim veya kenardaki dikey yazı sütunların ayrılmasını engellemez.
                from sutunlar import chart_rows, order_columns
                barriers = page.column_barriers + [box for box, *_ in horizontal]
                rows, count = order_columns(rows, info.setdefault("tables", []), barriers)
                rows = chart_rows(rows, info["tables"], barriers)
                info["chart"] = any("chart" in row for row in rows)
                if count:
                    info["columns"] = count
            lines = [build_line(r, page.number, page.height) for r in rows]
            if info.get("columns"):
                for ln, row in zip(lines, rows):
                    if "column" in row:
                        ln["column"] = (page.number, row["column"])
            if borderless:
                for start, end, *_ in info.get("tables", ()):
                    kind = "horizontal" if rows[start].get("horizontal") else "borderless"
                    if not rows[start].get(kind):
                        continue
                    lines[start][kind] = True
                    for ln in lines[start:end]:
                        ln["in_grid"] = True
            if page.grids:
                for ln in lines:
                    # Aynı yükseklikteki not da ayrı satır oldu. Tek başına kalan tutarı sayfa numarası sanma.
                    if ln["text"] and any(y0 <= ln["base"] <= y1 for _, y0, _, y1 in page.grid_bounds):
                        ln["in_grid"] = True
            out.append((lines, info))
    return out


def extract(path, first, last, tables=False, join_tables=False, **options):
    span, workers = last - first + 1, min(8, os.cpu_count() or 1)
    if span < 150 or workers < 2:
        return read_pages(path, first, last, tables, join_tables, **options)
    starts = range(first, last + 1, 50)         # uzun belge: sayfalar çekirdeklere dağıtılır
    with concurrent.futures.ProcessPoolExecutor(workers) as pool:
        parts = pool.map(partial(read_pages, **options), itertools.repeat(path), starts, (min(s + 49, last) for s in starts),
                         itertools.repeat(tables), itertools.repeat(join_tables))
        return [page for part in parts for page in part]


def image_only(doc, info, own):
    """Metni olmayan sayfalar: (taranmış ya da görsel, boş). own: sayfanın üst/altbilgi dışındaki karakter sayısı.

    Taranmış sayfada damga, sayfa numarası ya da kısa bir not metin olarak durabilir. Metin sayfalarında da
    geçen görsel antetli kâğıdın zeminidir, tarama değildir."""
    paper = {key for page in info if own[page["no"]] >= 150 for _, key in page["images"] if key is not None}
    scanned, blank = [], []
    for page in info:
        number = page["no"]
        # Tek tük görünmez harf, sayfanın OCR katmanının okunabilir olduğunu göstermez.
        if own[number] >= 150 or page["broken"] or page["hidden"] > 0.5 and own[number] >= 10:
            continue
        if max((share for share, key in page["images"] if key not in paper), default=0) >= 0.6:
            scanned.append(number)
        elif (not own[number] or own[number] < 5 and page["images"]) and not page["rotated"]:
            (blank if doc.is_blank(number, BAND) else scanned).append(number)
    return scanned, blank


# ---------------------------------------------------------------- üst/altbilgi, içindekiler

def furniture_key(text):
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", text)).strip()


def text_area(pages):
    """Metnin çoğu sayfada başladığı ve bittiği yükseklik (sayfaya oran). Dergide kenar boşluğu geniştir."""
    spans = [[ln["rel_y"] for ln in lines if ln["text"]] for lines in pages]
    tops, ends = sorted(min(y) for y in spans if y), sorted(max(y) for y in spans if y)
    return (tops[len(tops) // 4], ends[-1 - len(ends) // 4]) if tops else (0, 1)


def edge_blocks(lines, leading, body_size, area=(0, 1)):
    """Sayfanın üst ve alt kuşağında, gövdeden boşlukla ayrılmış satır öbekleri."""
    rows = [ln for ln in lines if ln["text"]]
    need = 0.6 * leading if leading else 6
    # Dar metin alanı iki kenar kuşağını da en çok WIDE_BAND'e genişletebilir.
    # Tek satırlık sayfalarda ortadaki numaralı metni üstbilgi sanıp tamamını atma.
    out, top, end = [], min(WIDE_BAND, max(BAND, area[0] + 0.02)), max(1 - WIDE_BAND, min(1 - BAND, area[1] - 0.02))
    for seq, in_band in ((rows, lambda ln: ln["rel_y"] < top), (rows[::-1], lambda ln: ln["rel_y"] > end)):
        block = []
        for i, ln in enumerate(seq[:4]):
            if not in_band(ln):
                break
            block.append(ln)
            nxt = seq[i + 1] if i + 1 < len(seq) else None
            gap = None if nxt is None else (max(nxt["y0"], ln["y0"]) - min(nxt["y1"], ln["y1"]))
            # Dar kenar boşluklu sayfada (tarayıcı çıktısı) üstbilgi gövdeye yapışıktır; onu
            # gövdeden boşluk değil punto ayırır. Yalnız gövdeden küçük puntolu satır için
            # geçerlidir: başlığının üstündeki iri bölüm numarası üstbilgi değildir, puntoları
            # farklı iki satırlık üstbilgi de bölünmez.
            glued = nxt is not None and abs(nxt["size"] - body_size) <= 0.4 and ln["size"] < body_size - 0.4
            if nxt is None or gap > need or glued:
                out += block
                break
    return out


def follows_page(lns):
    """Satırda sayfayla birlikte artan bir sayı var mı? (sayfa numarası)"""
    offsets = collections.Counter(d for ln in lns for d in {int(n) - ln["page"] for n in re.findall(r"\d{1,6}", ln["text"])})
    return max(offsets.values(), default=0) >= 0.8 * len(lns)


def own_numbers(lns):
    """Satırdaki sayılardan biri ne sabit ne de sayfayla ilerliyor mu? Karar ve madde numarası böyledir: içeriktir."""
    if len({ln["text"] for ln in lns}) > 1 and any(CASE_NO.search(ln["text"]) for ln in lns):
        return True
    rows = sorted((ln["page"], [int(n) for n in re.findall(r"\d+", ln["text"])]) for ln in lns)
    for col in range(min((len(v) for _, v in rows), default=0)):
        steps = [(q - p, w[col] - v[col]) for (p, v), (q, w) in zip(rows, rows[1:]) if q > p and w[col] != v[col]]
        if len(steps) >= max(min(3, len(rows) - 1), 0.15 * len(rows)) and sum(dv in (dp, 2 * dp) for dp, dv in steps) < 0.6 * len(steps):
            return True
    return False


def page_numbers(pages, body):
    """Sayfa ucunda tek başına duran ve sayfayla birlikte artan numara: "12", "- 12 -", "Sayfa 12/90", "iv", "XII".

    Dipnota ya da gövdeye yapışık dursa da sayfa numarasıdır; boşluğa bakılmaz."""
    values, found = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}, collections.defaultdict(set)
    for lines in pages:
        rows = [ln for ln in lines if ln["text"]]
        for ln in rows[:2] + rows[-2:]:
            text = ln["text"].strip("-–— ").lower()
            roman = re.fullmatch(r"[ivxlc]+", text)
            if ln["size"] > (1.3 * body[0] if roman and ln["rel_y"] > 0.5 else body[0] + 0.4):
                continue                # iri numara bölüm numarasıdır
            if roman:
                nums = [values[ch] for ch in text]
                number = sum(-a if a < b else a for a, b in zip(nums, nums[1:] + [0]))
                found["roma", ln["page"] - number].add(id(ln))
            elif PAGE_NO.match(ln["text"]) and not BAND <= ln["rel_y"] <= 1 - WIDE_BAND:
                found["sayı", ln["page"] - int(re.search(r"\d+", text).group())].add(id(ln))
    page_of = {id(ln): ln["page"] for lines in pages for ln in lines}
    arabic = set().union(*(ids for (kind, _), ids in found.items() if kind == "sayı" and len(ids) >= max(3, 0.1 * len(pages))))
    numbered = {page_of[i] for i in arabic}     # sayfasında zaten numara olan Roma rakamı bölüm başlığıdır
    return arabic.union(*(ids for (kind, _), ids in found.items()
                          if kind == "roma" and len(ids) >= 3 and not numbered & {page_of[i] for i in ids}))


def loose_number(ln, shifts):
    """Tek başına duran sayı sayfa numarası olamaz mı? Sayfadan çok büyükse ve ötekilerle birlikte ilerlemiyorsa yıldır
    ya da dosya numarasıdır ("2021", "2021/1457"). shifts: sayı ile sayfa arasındaki farkların sayımı."""
    shift = int(re.search(r"\d+", ln["text"]).group()) - ln["page"]
    return shift >= 1000 and shifts[shift] < 2


def gazette_headers(pages):
    """Kanun dergisinin sayfa başındaki "No. 245 — 464 — 11 . 6 . 1963" satırları.

    OCR bu satırı her sayfada başka bozar ("JTo. 245 — 466", "No. 7443 235 2. III. 1960"), yinelenen kalıp oluşmaz. Örneği,
    doğru okunmuş ve numarası sayfayla ilerleyen satırlar verir; öteki sayfaların ilk satırı, o sayfada beklenen metne
    benziyorsa ve aynı yükseklikteyse üstbilgidir. Örnek yoksa hiçbir satır atılmaz."""
    heads = [ln for lines in pages if (ln := next((ln for ln in lines if ln["text"]), None)) and ln["rel_y"] < BAND]
    read = [(ln, m) for ln in heads if (m := GAZETTE.match(ln["text"]))]
    # İlk sayfada yalnız numara vardır: "— 463 —"
    alone = {id(ln): int(re.search(r"\d+", ln["text"]).group()) - ln["page"] for ln in heads if PAGE_NO.match(ln["text"])}
    votes = collections.Counter([int(m[2]) - ln["page"] for ln, m in read] + list(alone.values()))
    named = {int(m[2]) - ln["page"] for ln, m in read if m[1]}
    shift = max((int(m[2]) - ln["page"] for ln, m in read), key=lambda d: (votes[d], d in named), default=None)
    if shift is None or votes[shift] < 2 and shift not in named:
        return set()
    samples = [(ln, m) for ln, m in read if int(m[2]) - ln["page"] == shift]
    low, high = min(ln["rel_y"] for ln, _ in samples) - 0.04, max(ln["rel_y"] for ln, _ in samples) + 0.04

    def like(ln):
        text = "".join(ln["text"].split())
        wanted = {"".join((m.string[:m.start(2)] + str(ln["page"] + shift) + m.string[m.end(2):]).split()) for _, m in samples}
        return len(text) <= 40 and low <= ln["rel_y"] <= high and re.search(r"\d", text) \
            and max(difflib.SequenceMatcher(None, text, want, False).ratio() for want in wanted) >= 0.5
    return {id(ln) for ln in heads if alone.get(id(ln)) == shift or like(ln)}


def find_furniture(pages, body, leading, keep_rx):
    """Yinelenen üstbilgi/altbilgi satırları. Dönen: (atılacak satır kimlikleri, şüpheli kalıp -> satırlar)."""
    npages, on_page = len(pages), {lines[0]["page"]: collections.Counter(squash(ln["text"]) for ln in lines) for lines in pages if lines}
    seen, area = collections.defaultdict(list), text_area(pages) if len(pages) >= 3 else (0, 1)
    small_top, starts = collections.defaultdict(set), {}
    for lines in pages:
        edge = edge_blocks(lines, leading, body[0], area)
        for ln in edge:
            if len(ln["text"]) < 200 and not any(rx.search(ln["text"]) for rx in keep_rx):
                seen[furniture_key(ln["text"]), BAND <= ln["rel_y"] <= 1 - BAND].append(ln)
                if ln["rel_y"] < BAND and ln["size"] < body[0] - 0.4:
                    small_top[style_of(ln)].add(ln["page"])
        first = next((ln for ln in lines if ln["text"]), None)
        if first and all(first is not ln for ln in edge):
            starts[first["page"]] = first["base"]       # üstbilgisi olmayan sayfada gövdenin başladığı yer
    drop, suspects = page_numbers(pages, body), collections.defaultdict(list)
    numbered = {ln["page"] for lines in pages for ln in lines if id(ln) in drop}
    shifts = collections.Counter(int(re.search(r"\d+", ln["text"]).group()) - ln["page"]
                                 for lns in seen.values() for ln in lns if PAGE_NO.match(ln["text"]))
    gazette = gazette_headers(pages)
    if npages < 3:
        return gazette | {id(ln) for lns in seen.values() for ln in lns
                          if PAGE_NO.match(ln["text"]) and not loose_number(ln, shifts)}, suspects
    drop |= gazette
    for (key, inner), lns in seen.items():
        if not (lns := [ln for ln in lns if id(ln) not in gazette]):
            continue
        on = {ln["page"] for ln in lns}
        count, top = len(on), not inner and lns[0]["rel_y"] < 0.5
        # Bölümün ya da yazarın adı: her biri az sayfada geçer, ama çoğu sayfanın tepesinde aynı küçük biçimle durur
        chapter = top and lns[0]["size"] < body[0] - 0.4 and len(small_top[style_of(lns[0])]) >= max(3, 0.3 * npages)
        if count < (3 if chapter else max(3, 0.3 * npages)):
            if count >= max(3, 0.15 * npages) and not inner or chapter:
                suspects[key] += lns
            continue
        # Atılmayıp şüpheli gösterilenler: sayfa başına düşen numaralı başlık ("KARAR 7"), sayfadan sayfaya
        # değişen künye ("E. 2019/7 K. 2020/9") ve olağan kuşağın dışında yinelenen satır ("Başkan Üye Üye").
        varies = len({ln["text"] for ln in lns}) > 1 and not all(PAGE_NO.match(ln["text"]) for ln in lns)
        heading_like = [ln for ln in lns if ln["size"] > body[0] + 0.4 or (ln["allbold"] and not body[1])]
        # Üstbilgi gövdenin üstünde durur. Onsuz sayfaların gövdesi de aynı yükseklikte başlıyorsa satır, yeni sayfadan
        # başlayan bölümün ilk satırıdır ("T.C.", "YARGITAY").
        bare = [y <= statistics.median(ln["base"] for ln in lns) + 2 for page, y in starts.items() if page not in on] if top else []
        if len(bare) >= max(2, 0.1 * npages) and sum(bare) > len(bare) / 2 \
                or inner and (not follows_page(lns) or varies and sum(ln["page"] in numbered for ln in lns) > len(lns) / 2) \
                or varies and len(heading_like) > len(lns) / 2 and lns[0]["rel_y"] < 0.5 \
                or varies and (own_numbers(lns) or lns[0]["rel_y"] < 0.5
                               # "Vaka 3": sayfaların kendi numarası varsa satırdaki sayı sayfanın değildir
                               and (all(HEAD_NO.match(ln["text"]) for ln in lns) or sum(p in numbered for p in on) > count / 2)
                               # sayfadan sayfaya değişir; numara yeni kanunda baştan başlayabilir
                               and sum(a["text"] != b["text"] for a, b in zip(lns, lns[1:])) >= 0.75 * (len(lns) - 1)
                               # aynı sayfada başlığın kendisi de varsa üstteki satır onu yineleyen üstbilgidir
                               and not all(on_page[ln["page"]][squash(ln["text"])] > 1 for ln in lns)):
            suspects[key] += lns
            continue
        drop |= {id(ln) for ln in lns if not (PAGE_NO.match(ln["text"]) and loose_number(ln, shifts))}
    return drop, suspects


def find_toc_lines(pages, npages):
    """İçindekiler satırları: noktalı satır yoğun sayfalarda. Sayfanın çoğu içindekilerse aradaki satırlar da."""
    drop, runs = set(), []
    for lines in pages:
        rows = [ln for ln in lines if ln["text"]]
        at = [i for i, ln in enumerate(rows) if any(x in ln["text"] for x in TOC_MARKS) and TOC_LINE.search(ln["text"])]
        if len(at) < 5:
            continue
        if runs and runs[-1][-1][0][0]["page"] == rows[0]["page"] - 1:
            runs[-1].append((rows, at))
        else:
            runs.append([(rows, at)])

    def not_toc(run, heads=False):
        # Sayfa numarası azalmaz ve sayfa sayısını aşmaz; ücret ya da miktar listesi ve dizin içindekiler değildir.
        found = [(i, int(n)) for rows, at in run for i in at if (n := TOC_LINE.search(rows[i]["text"]).group(3)).isdigit()]
        # Tablo, şekil ve ek listesi sayfa numarasını baştan başlatır; adsız ara başlık ("MOBİLYA") miktar listesindedir
        steps = [b >= a for (i, a), (j, b) in zip(found, found[1:]) if b >= a or not heads
                 or not any(LIST_HEAD.match(squash(rows[k]["text"])) for rows, _ in run for k in range(i + 1, j))]
        nums = [n for _, n in found]
        return nums and (sum(steps) < 0.6 * len(steps) or max(nums) - min(nums) > 2 * npages)

    for run in runs:
        if not_toc(run):
            continue
        for k, (rows, at) in enumerate(run):
            if not_toc([(rows, at)], True):       # içindekilerin hemen ardından gelen miktar listesi
                continue
            if len(at) >= 0.5 * len(rows):
                # Son noktalı satırdan sonrası gövdedir. İlk sayfada öncesi de öyledir: atılma "İÇİNDEKİLER" satırından başlar.
                start = 0 if k else next((i for i in range(at[0]) if TOC_HEAD.match(squash(rows[i]["text"]))), at[0])
                number = [i for i in range(max(at[-1] + 1, len(rows) - 1), len(rows)) if PAGE_NO.match(rows[i]["text"])
                          or re.fullmatch(r"[-–— ]*[ivxlc]+[-–— ]*", rows[i]["text"], re.I)]      # sayfanın kendi numarası
                at = [*range(start, at[-1] + 1), *number]
            else:       # iki girdinin arasında kalan bir iki satır, sarılmış girdinin başıdır
                at = at + [k for i, j in zip(at, at[1:]) if j - i <= 3 for k in range(i + 1, j)]
            drop |= {id(rows[i]) for i in at}
    return drop


# ---------------------------------------------------------------- yapı çıkarımı

def body_key_of(lines):
    """Gövdenin yazı stili: metnin çoğununki. Dipnotu metninden uzun belgede çoğunluk dipnotundur; gövde, sayfaları
    onunla biten iri stildir."""
    chars, ends = collections.Counter(), collections.defaultdict(dict)
    for ln in lines:
        if ln["text"]:
            chars[style_of(ln)] += len(ln["text"])
            ends[style_of(ln)][ln["page"]] = max(ln["base"], ends[style_of(ln)].get(ln["page"], 0))
    if not chars:
        return 11.0, False
    body = chars.most_common(1)[0][0]
    for key, count in chars.most_common():
        both = ends[key].keys() & ends[body].keys()
        if key[0] >= body[0] + SMALL and not key[1] and count > 0.2 * chars[body] and len(both) >= max(3, 0.5 * len(ends[body])) \
                and sum(ends[key][p] < ends[body][p] for p in both) > 0.8 * len(both):
            return key
    return body


def heading_map(lines, toc, body, overrides):
    """Yazı stili -> başlık düzeyi. Yer imleri varsa onlarla kalibre edilir."""
    stats = collections.defaultdict(lambda: {"n": 0, "sample": ""})
    for ln in lines:
        if not ln["text"]:
            continue
        key = (ln["size"], ln["allbold"])
        if key == body or len(ln["text"]) > 200:
            continue
        if ln["size"] > body[0] + 0.4 or (ln["allbold"] and abs(ln["size"] - body[0]) <= 0.4):
            stats[key]["n"] += 1
            stats[key]["sample"] = stats[key]["sample"] or f"s.{ln['page']}: {ln['text'][:60]}"
    by_page = collections.defaultdict(list)
    for ln in lines:
        if ln["text"]:
            by_page[ln["page"]].append(ln)
    # Başka puntoyla dizilmiş bölümün düz yazısı başlık değildir: satırları uzun öbekler hâlinde akar
    flow = collections.Counter()
    for rows in by_page.values():
        for key, run in itertools.groupby(rows, style_of):
            flow[key] += n if (n := len(list(run))) >= 5 else 0
    prose = {key for key in stats if not key[1] and stats[key]["n"] >= 20 and flow[key] > 0.8 * stats[key]["n"]}
    votes = collections.defaultdict(collections.Counter)
    for level, title, page in toc:
        want = norm_title(title)
        for ln in by_page.get(page, []):
            have = norm_title(ln["text"])
            if have and (have == want or (len(have) > 8 and want.startswith(have))):
                votes[(ln["size"], ln["allbold"])][level] += 1
                break
    # Yüzlerce satırlık bir stili tek bir yer imi bağlayamaz
    anchored = {k: c.most_common(1)[0][0] for k, c in votes.items()
                if k in stats and sum(c.values()) >= min(3, 0.2 * stats[k]["n"])}
    mapping, last, free = {}, 0, 0
    for key in sorted(stats, key=lambda k: (-k[0], not k[1])):
        if key in anchored:
            last, free = anchored[key], 0
            mapping[key] = last
        elif key in prose:
            mapping[key] = 0
        else:
            free += 1
            mapping[key] = min(6, last + free)
    for key, level in overrides.items():
        mapping[key] = level
        stats.setdefault(key, {"n": 0, "sample": ""})
    return mapping, stats, anchored


def found_levels(rows):
    """"51 (h3–h5)": satır sayısı ve düzeyleri."""
    levels = sorted({ln["lv"] for ln in rows})
    return f"{len(rows)} (h{levels[0]}" + (f"–h{levels[-1]})" if len(levels) > 1 else ")") if levels else ""


def title_lines(on_page, title):
    """Sayfada yer imi başlığını oluşturan satırlar, geçtiği her yer için. Başlık birkaç satıra sarılmış olabilir."""
    want = squash(title)
    # LaTeX yer iminde bölüm numarası olmaz: ikinci deneme satırdaki numarayı saymaz
    for i, number in itertools.product(range(len(on_page)), (r"$^", r"^\s*(\d+(\.\d+)*|[IVX]+|\w)[.)]?\s+")):
        got, j = "", i
        while j < len(on_page) and "mark" not in on_page[j] and len(got) < len(want):
            more = squash(re.sub(number, "", on_page[j]["text"]) if j == i else on_page[j]["text"])
            if not more or not want.startswith(got + more):
                break
            got, j = got + more, j + 1
        if want and got == want:
            yield on_page[i:j]


def bookmark_levels(rows, toc, overrides):
    """Yer imi başlığı sayfasında bulunur; satırlarına düzeyi ve sırası işlenir. --headings ile verilen düzey değişmez."""
    by_page, found = collections.defaultdict(list), 0
    for ln in rows:
        by_page[ln["page"]].append(ln)
    for n, (level, title, page) in enumerate(toc):
        for ln in (group := next(title_lines(by_page[page], title), ())):
            ln["lv"], ln["mark"] = overrides.get(style_of(ln), min(level, 6)), n
        found += bool(group)
    return f"{found}/{len(toc)}" if found else ""


def bookmarked(pages, toc, furn, body):
    """Üstbilgi sanılmış ama sayfası da metni de bir yer imini tutan başlık satırları ("MADDE 1", "MADDE 2").

    Aynı sayfada yer imini karşılayan başka satır varsa ya da satır yer imi olmayan sayfalarda da yineleniyorsa üstbilgidir."""
    if len(pages) < 3:                  # iki sayfada atılan yalnız sayfa numarasıdır
        return set()
    by_page, spots, marked = {lines[0]["page"]: lines for lines in pages if lines}, collections.defaultdict(set), []
    edge = [ln for lines in pages for ln in lines if id(ln) in furn]
    # Sayfa numarası, yer imleri "1", "2" ya da "Sayfa 1" diye adlandırılmış olsa da başlık değildir
    shift = {id(ln): int(re.search(r"\d+", ln["text"]).group()) - ln["page"] for ln in edge if PAGE_NO.match(ln["text"])}
    common = collections.Counter(shift.values())
    numbers = page_numbers(pages, body) | {i for i, d in shift.items() if common[d] >= 3}

    def name(ln, whole):                # yer iminde olmayan baştaki sayı ("12 YARGITAY KARARLARI") sayfa numarası olabilir
        return squash(ln["text"] if whole else re.sub(r"^\s*\d+\s+", "", ln["text"]))
    for ln in edge:
        if id(ln) not in numbers:
            for whole in (True, False):
                spots[name(ln, whole)].add(ln["page"])
    for _, title, page in toc:
        found = list(title_lines([ln for ln in by_page.get(page, ()) if ln["text"] and id(ln) not in numbers], title))
        if found and all(any(id(ln) in furn for ln in group) for group in found):
            whole = squash("".join(ln["text"] for ln in found[0])) == squash(title)
            marked += [(ln, name(ln, whole)) for ln in found[0]]
    held = collections.defaultdict(set)
    for ln, key in marked:
        held[key].add(ln["page"])
    return {id(ln) for ln, key in marked if spots[key] <= held[key]}


def number_levels(rows, hmap, dropped):
    """Ondalık numaralı başlıkta düzeyi numaranın derinliği verir ("2.1.3" -> "2.1"in bir altı).

    Başlık stilinde olmayan numaralı satır, ancak içindekiler tablosunda da geçiyorsa başlıktır."""
    listed = [squash(TOC_LINE.sub("", d["t"])) for d in dropped if d["k"] == "icindekiler" and DECIMAL_NO.match(d["t"])]
    after, known, found = max((d["p"] for d in dropped if d["k"] == "icindekiler"), default=0), set(listed), []
    for ln in rows:
        m = DECIMAL_NO.match(ln["text"])
        if not m or len(ln["text"]) > 200 or "mark" in ln:
            continue
        level, key = hmap.get(style_of(ln), 0), squash(ln["text"])
        if level or ln["page"] > after and (key in known or len(key) > 20 and any(x.startswith(key) for x in listed)):
            found.append((m.group(1).count(".") + 1, level, ln))
    deep = [x for x in found if x[0] >= 2]
    if len({depth for depth, _, _ in found}) < 2 or len(deep) < 3:
        return ""
    top = min(depth for depth, _, _ in deep)
    levels = collections.Counter(level for depth, level, _ in deep if depth == top and level)
    base = levels.most_common(1)[0][0] if levels else 2
    # "2." ile altındaki "2.1" aynı stildeyse alt numara bir düzey iner. Bölüm yükseltilmez: aynı stildeki numarasız başlığın
    # ("EK-1", "SONUÇ", "A. ...") üstüne çıkar, "3. Hukuk Dairesi" ve "65. maddesi" de bölüm numarası sanılırdı.
    chapters = [level for (depth, level, a), (_, _, b) in zip(found, found[1:])
                if depth < top == 2 and level and b["text"].startswith(re.match(r"\d+", a["text"]).group() + ".1")]
    own = base
    if chapters and collections.Counter(chapters).most_common(1)[0][0] == base:
        base += 1
    base = max(top, base)
    # Yer kalmadıysa, yalnız kapakta geçen stillerin tuttuğu düzeyler geri alınır: numaralı stil bütünüyle yükselir
    first, last = (next(i for i, ln in enumerate(rows) if ln is found[k][2]) for k in (0, -1))
    above = max((v for ln in rows[first:last] if (v := ln.get("lv", hmap.get(style_of(ln), 0))) < own), default=0)
    shift = min(base + max(depth for depth, _, _ in deep) - top - 6, own - above - 1)
    if shift > 0:
        base -= shift
        for key in {style_of(ln) for ln in rows if hmap.get(style_of(ln)) == own}:      # --headings ile verilen kalır
            hmap[key] -= shift
    for depth, level, ln in found:
        if depth >= top:
            ln["lv"] = min(6, base + depth - top)
    return found_levels([ln for depth, _, ln in found if depth >= top])


def statute_levels(rows, hmap, geo):
    """Kanun düzeni: ortalı "BİRİNCİ KISIM" satırı ve altındaki adı, gövdeyle aynı stilde de olsa başlıktır.

    Birimle adı tek başlık olur; madde adı birimlerin altında kalır."""
    ranks = {"KİTAP": 0, "KISIM": 1, "BÖLÜM": 2, "AYIRIM": 3, "AYRIM": 3}
    middle = (geo["left"] + geo["right"]) / 2

    def centred(ln):
        return abs((ln["x0"] + ln["x1"]) / 2 - middle) < 0.04 * geo["width"] and ln["x0"] > geo["left"] + 0.08 * geo["width"]

    def follows(a, b):                  # sarılmış başlığın sonraki satırı
        return a["page"] == b["page"] and style_of(a) == style_of(b) and b["base"] - a["base"] < 1.8 * b["size"]

    units = [(i, ranks[m.group(1).replace("i", "İ").upper()]) for i, ln in enumerate(rows)
             if (m := UNIT.match(ln["text"])) and centred(ln) and "mark" not in ln]
    if len(units) < 3 or sum(bool(ARTICLE.match(ln["text"])) for ln in rows) < 5:
        return ""
    top = min(rank for _, rank in units)
    base = next((hmap[style_of(rows[i])] for i, rank in units if rank == top and hmap.get(style_of(rows[i]))),
                max((hmap[k] for k in hmap if k[0] > geo["size"] + 0.4), default=0) + 1)
    # Birimin hemen üstündeki daha büyük ortalı başlık (derlemede sıradaki kanunun adı) birimden üsttedir
    above = [hmap[style_of(ln)] for i, _ in units[1:] for ln in rows[max(0, i - 8):i] if ln["page"] == rows[i]["page"]
             and hmap.get(style_of(ln), 6) < base and centred(ln) and re.search(r"[^\W\d_]{3}", ln["text"])]
    base = min(base, max([1, 6 - len({rank for _, rank in units})] + [level + 1 for level in above]))
    depth = {rank: min(6, base + n) for n, rank in enumerate(sorted({rank for _, rank in units}))}
    last = min(6, max(depth.values()) + 1)
    for i, rank in units:
        rows[i]["lv"], rows[i]["mark"] = depth[rank], ("birim", i)
        for j in range(i + 1, min(i + 4, len(rows))):        # birimin adı: hemen altındaki ortalı satırlar
            ln = rows[j]
            if j > i + 1 and ln["base"] - rows[j - 1]["base"] > 1.4 * (rows[i + 1]["base"] - rows[i]["base"]):
                break
            if ln["page"] != rows[i]["page"] or not centred(ln) or "mark" in ln or UNIT.match(ln["text"]) \
                    or ARTICLE.match(ln["text"]):
                break
            ln["lv"], ln["mark"] = depth[rank], ("birim", i)
    named = []
    for i, (title, article) in enumerate(zip(rows, rows[1:])):
        if ARTICLE.match(article["text"]) and 0 < hmap.get(style_of(title), 0) < last and "lv" not in title \
                and not ARTICLE.match(title["text"]):
            first = i
            while centred(title) and first and i - first < 3 and follows(rows[first - 1], rows[first]) \
                    and centred(rows[first - 1]) and "lv" not in rows[first - 1]:
                first -= 1
            if centred(title) and first and follows(rows[first - 1], rows[first]):
                continue
            for ln in rows[first:i + 1]:
                ln["lv"] = last
            named += rows[first:i + 1]
    return found_levels([rows[i] for i, _ in units] + named)


def article_text(rows, hmap, ocr, overrides):
    """OCR katmanında punto sayfadan sayfaya oynar; gövdeden iri okunmuş madde metni başlık değildir.

    Metni "MADDE 2. —" ile aynı satırda başlayan maddeden sonra, sayfada aynı stille süren satırlar düz metindir. Tümü
    büyük harfli satır ("(1 A) İŞARETLİ CETVEL") ile yer imi ya da --headings ile düzeyi verilmiş satıra dokunulmaz."""
    for (page, key), run in itertools.groupby(rows, lambda ln: (ln["page"], style_of(ln))):
        if page in ocr and hmap.get(key) and key not in overrides:
            for ln in itertools.dropwhile(lambda ln: not ARTICLE_TEXT.match(ln["text"]), run):
                if "lv" not in ln and not ln["text"].isupper():
                    ln["lv"] = 0


def refine_levels(lines, toc, dropped, hmap, geo, overrides):
    """Stilin tek başına ayıramadığı düzeyleri satıra işler: ln["lv"]. --headings ile verilen stile dokunmaz."""
    marks = bookmark_levels([ln for ln in lines if ln["text"] and overrides.get(style_of(ln), 1)], toc, overrides)
    rows = [ln for ln in lines if ln["text"] and style_of(ln) not in overrides]
    return {"yer imi": marks, "numara": number_levels(rows, hmap, dropped),
            "kanun düzeni": statute_levels(rows, hmap, geo)}


def rough_leading(pages):
    gaps = []
    for lines in pages[:400]:
        rows = [ln for ln in lines if ln["text"]]
        gaps += [b["base"] - a["base"] for a, b in zip(rows, rows[1:]) if 0 < b["base"] - a["base"] < 40]
    return statistics.median(gaps) if gaps else 0


def geometry(lines, body):
    body_lines = [ln for ln in lines if ln["text"] and (ln["size"], ln["allbold"]) == body]
    if not body_lines:
        return {"left": 0, "right": 0, "width": 1, "leading": 0, "space_ratio": 0, "full_ratio": 0, "short_space": 0,
                "size": body[0]}
    x1s = sorted(ln["x1"] for ln in body_lines)
    right = x1s[min(len(x1s) - 1, int(0.97 * len(x1s)))]
    left = collections.Counter(round(ln["x0"]) for ln in body_lines).most_common(1)[0][0]
    width = max(1.0, right - left)
    gaps = [b["base"] - a["base"] for a, b in zip(body_lines, body_lines[1:])
            if a["page"] == b["page"] and 0 < b["base"] - a["base"] < 4 * a["size"]]
    short = [ln for ln in body_lines if ln["x1"] < right - 0.2 * width]
    return {"left": left, "right": right, "width": width, "size": body[0],
            "leading": statistics.median(gaps) if gaps else 0,
            "space_ratio": sum(ln["ends_space"] for ln in body_lines) / len(body_lines),
            # Word paragraf sonuna da boşluk koyabilir; satır sonu boşluğu o zaman paragrafın sürdüğünü göstermez
            "short_space": sum(ln["ends_space"] for ln in short) / len(short) if len(short) >= 5 else 0,
            # iki yana yaslı metinde satır uçları sağ kenarda dar bir bantta toplanır
            "full_ratio": sum(ln["x1"] >= right - 0.012 * width for ln in body_lines) / len(body_lines)}


def page_leading(lines, geo):
    """Satır aralığı belgenin genelinden geniş olan sayfalar: {sayfa: aralık}."""
    gaps = collections.defaultdict(list)
    rows = [ln for ln in lines if ln["text"] and abs(ln["size"] - geo["size"]) <= 0.4]
    for a, b in zip(rows, rows[1:]):
        if a["page"] == b["page"] and 0 < b["base"] - a["base"] < 4 * a["size"] and a["x1"] - a["x0"] > 0.6 * geo["width"]:
            gaps[a["page"]].append(b["base"] - a["base"])
    return {p: g for p, g in ((p, sorted(v)[len(v) // 4]) for p, v in gaps.items() if len(v) >= 3) if g > geo["leading"]}


def pick_para_mode(geo):
    if geo["space_ratio"] > 0.5:
        return "space"
    if geo["full_ratio"] > 0.55:
        return "margin"
    return "gap"


def rtl_ratio(lines):
    total = rtl = 0
    for ch, n in collections.Counter("".join(ln["text"] for ln in lines[:20000])).items():
        if ch.isalpha():
            total += n
            o = ord(ch)
            rtl += n * (0x0590 <= o <= 0x08FF or 0xFB1D <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF)
    return rtl / total if total else 0


# ---------------------------------------------------------------- blok kurma

def escape_md(text):
    text = text.replace("\\", "\\\\").replace("*", r"\*").replace("<", r"\<").replace("`", r"\`")
    text = text.replace("[", r"\[")
    return re.sub(r"(?<![^\W_])_|_(?![^\W_])", r"\\_", text) if "_" in text else text     # sözcük içi '_' vurgu açmaz


def render(spans, base_bold, raw, *, html_cell=False):
    merged = []
    for s in spans:
        if "page" in s:                 # sayfa bu paragrafın içinde değişti (--page-markers)
            merged.append([f"<!-- s. {s['page']} -->", "page"])
            continue
        style = "sup" if s.get("sup") else (s["bold"] and not base_bold, s["ital"])
        if merged and merged[-1][1] == style:
            merged[-1][0] += s["text"]
        else:
            merged.append([s["text"], style])
    out = ""
    for text, style in merged:
        if style == "page":
            out += text
            continue
        if html_cell:
            text = html.escape(text, quote=False)
            if style == "sup":
                text = f"<sup>{text.strip()}</sup>"
            else:
                bold, ital = style
                if ital:
                    text = f"<em>{text}</em>"
                if bold:
                    text = f"<strong>{text}</strong>"
            out += text
            continue
        if style == "sup" and not raw:
            out += f"<sup>{escape_md(text.strip())}</sup>"
            continue
        bold, ital = (False, False) if style == "sup" else style
        mark = "" if raw else ("**" if bold else "") + ("*" if ital else "")
        if not mark:
            out += text if raw else escape_md(text)
            continue
        # CommonMark vurgusu harf/rakamla başlayıp bitmeli: baştaki ve sondaki noktalama dışarıda kalır
        m = re.match(r"^([\W_]*)(.*?)([\W_]*)$", text, re.S)
        lead, core, trail = m.group(1), m.group(2), m.group(3)
        out += escape_md(lead) + (f"{mark}{escape_md(core)}{mark[::-1]}" if core else "") + escape_md(trail)
    return re.sub(r"[ \t ]{2,}|[\t ]", " ", out).strip()


def protect_start(text):
    text = re.sub(r"^(\d+)([.)])(?=\s|$)", r"\1\\\2", text)
    text = re.sub(r"^([-+])(?=\s|$)", r"\\\1", text)
    text = re.sub(r"^(#{1,6})(?=\s|$)", r"\\\1", text)
    return re.sub(r"^>", r"\\>", text)


def standalone(page, kind, text):
    """Kendi satır düzeni olan blok. Çevresindeki paragraflarla birleştirilmez."""
    return {"page": page, "text": "", "block": {"page": page, "last": page, "kind": kind,
            "text": text, "li": False, "level": 0, "colon": ""}}


def markdown_table(cells):
    """İlk satır başlıktır. Hücre içindeki dik çizgi yeni sütun açmasın."""
    rows = ["| " + " | ".join(cell.replace("|", r"\|") for cell in row) + " |" for row in cells]
    rows.insert(1, "| " + " | ".join(["---"] * len(cells[0])) + " |")
    return "\n".join(rows)


def ruled_table(page, rows, xs, ys, spans, *, join_tables=False, export=False):
    """Metni yalnız görünen kenarlara göre ayır. Birleşimde her parça sol üst hücreye yazılır."""
    cells, owners = _grid_cells(len(ys) - 1, len(xs) - 1, spans)
    plain = [row.copy() for row in cells] if export else None
    top, bottom = ys[0] <= 0.15 * page.height, ys[-1] >= 0.85 * page.height
    candidate = (join_tables and (top or bottom) and page.grids == 1 and not page.broken
                 and page.hidden <= 0.5 and not page.rotated)
    # Sonraki sayfada birleşim çıkabilir. Markdown'ı çözmek yerine HTML'i de kaynaktan üret.
    html_cells = [row.copy() for row in cells] if candidate and not spans else cells
    for row in rows:
        band = bisect.bisect_right(ys, row["base"]) - 1
        pieces = collections.defaultdict(list)
        for piece in row["pieces"]:
            if not any(s["text"].strip() for s in piece["spans"]):
                continue
            pos = band, bisect.bisect_right(xs, piece["x0"]) - 1
            r, col = owners.get(pos, pos)
            h, w = spans.get((r, col), (1, 1))
            # Bir parça sınırı kesiyorsa hücre tahmin etme.
            if (not 0 <= r < len(cells) or not 0 <= col < len(xs) - 1 or piece["x1"] > xs[col + w] + 0.5
                    or not ys[r] < piece["base"] < ys[r + h]
                    or not ys[r] < (piece["y0"] + piece["y1"]) / 2 < ys[r + h]):
                return None
            pieces[r, col].append(piece)
        for (r, col), group in pieces.items():
            line = build_line({**row, "pieces": group}, page.number, page.height, cell=True)
            if plain is not None:
                plain[r][col] = (plain[r][col] + " " + line["text"]).strip()
            text = render(line["spans"], False, False, html_cell=bool(spans))
            if text:
                cells[r][col] = (cells[r][col] + " " + text).strip()
            if html_cells is not cells:
                rich = render(line["spans"], False, False, html_cell=True)
                html_cells[r][col] = (html_cells[r][col] + " " + rich).strip()
    if not any(cells[0]) or not any(any(row) for row in cells[1:]) or sum(map(any, zip(*cells))) < 2:
        return None
    text = html_table(cells, spans) if spans else markdown_table(cells)
    edge = None
    if candidate:
        edge = table_edge(html_cells, spans, (page.width, page.height, *xs), top, bottom, text)
        if edge:
            edge["header_end"] = ys[1]
    return text, table_layout(cells, spans) if spans else {}, edge, plain


def table_edge(cells, spans, bounds, top, bottom, text):
    """Metin ve tarama tabloları için aynı başlık, hizalama ve son satır kuralları."""
    def label(cell):
        return html.unescape(CELL_STYLE.sub("", cell)).strip()

    if (any(r == 0 and h > 1 for (r, _), (h, _) in spans.items())
            or sum(any(ch.isalpha() for ch in label(cell)) for cell in cells[0] if cell) < 2):
        return None
    # Önceki satırdan son satıra uzanan dikey toplam da listeyi bitirir.
    last = [cell for cell in cells[-1] if cell]
    last.extend(cells[r][c] for (r, c), (h, _) in spans.items() if h > 1 and r + h == len(cells))
    total = any(re.fullmatch(r"(?:genel\s+toplam|toplam|grand\s+total|total)\s*:?", label(s), re.I) for s in last)
    rich = text if spans else html_table(cells, {})
    return {"bounds": bounds, "top": top, "bottom": bottom and not total, "header": rich.split("\n", 2)[1],
            "html": rich, "columns": len(cells[0]), "data_rows": len(cells) - 1}


def table_lines(pages, info, keep_rx, drop_rx):
    """Hücreler üstbilgi ya da başlık olmasın. Açıkça satır atılacaksa tabloyu düz metin olarak işle."""
    replacements, fallback = {}, []
    for lines, meta in zip(pages, info):
        used = 0
        for start, end, text, layout, edge, plain in meta.get("tables", ()):
            group = lines[start:end]
            if any(any(rx.search(ln["text"]) for rx in drop_rx) and not any(rx.search(ln["text"]) for rx in keep_rx)
                   for ln in group):
                continue
            first = standalone(meta["no"], "table", text)
            first["block"]["layout"] = layout
            if plain is not None:
                first["block"]["exports"] = [(plain, layout)]
            for kind in ("borderless", "horizontal"):
                if group[0].get(kind):
                    first["block"][kind] = True
            if edge and meta["grids"] == 1 and not any(rx.search(ln["text"]) for ln in group if ln["base"] < edge["header_end"]
                                for rx in keep_rx):
                first["block"]["edge"] = edge
            replacements[id(group[0])] = first
            for ln in group[1:]:
                replacements[id(ln)] = None
            used += 1
        if used < meta.get("grids", 0):
            fallback.append(meta["no"])
    return replacements, fallback


def marker_position(row, as_html):
    """İlk veri hücresinin içi. Satır veya sütun birleştirilmişse etiket daha uzundur."""
    if not as_html:
        return 2 if row.startswith("| ") else None
    cell = re.match(r'<tr><td(?: rowspan="[0-9]+")?(?: colspan="[0-9]+")?>', row)
    return cell.end() if cell else None


def shifted_spans(layout, offset):
    """Tek başlığa göre çıktı konumlarını hesapla. Kaynak tablonun konumlarını değiştirme."""
    return [{**span, "row": span["row"] + offset} for span in layout.get("merged_cells", [])
            if not offset or span["row"] > 1]


def joined_table(group, markers, as_html):
    """Bir kez başlık yaz. Veri satırlarının birleşimlerini çıktıdaki konumlarına taşı."""
    rows, parts, spans = [], [], []
    offset = 0
    for block in group:
        page = block["page"]
        text = block["edge"]["html"] if as_html else block["text"]
        lines = text.split("\n")
        if as_html:
            lines.pop()  # </table> yalnız sonda yazılır
        count = block["edge"]["data_rows"]
        parts.append({**block_record(page, text), "data_rows": count})
        if offset:
            lines = lines[2:]  # <table> ve başlık veya Markdown başlığı ve ayracı
            if markers:
                pos = marker_position(lines[0], as_html)
                lines[0] = lines[0][:pos] + f"<!-- s. {page} --> " + lines[0][pos:]
        spans.extend(shifted_spans(block["layout"], offset))
        rows.extend(lines)
        offset += count
    layout = {"parts": parts}
    if as_html:
        layout.update(rows=offset + 1, columns=group[0]["edge"]["columns"], merged_cells=spans)
        rows.append("</table>")
    result = {**group[0], "text": "\n".join(rows), "last": group[-1]["page"], "layout": layout}
    if "exports" in result:
        # Her parça tek bir tablo içerir. Çıktıda sayfa yorumları ve yinelenen başlıklar olmaz.
        cells = list(group[0]["exports"][0][0])
        for part in group[1:]:
            cells.extend(part["exports"][0][0][1:])
        result["exports"] = [(cells, layout)]
    return result


def join_table_pages(blocks, markers):
    """Ardışık sayfalardaki tekil tabloları ilk parçanın başlığı ve sütunlarıyla karşılaştır."""
    output, start = [], 0
    while start < len(blocks):
        first = blocks[start]
        edge = first.get("edge")
        as_html = "merged_cells" in first.get("layout", {})
        stop = start + 1
        if edge and edge["bottom"]:
            rows = 1 + edge["data_rows"]
            while stop < len(blocks):
                prev, current = blocks[stop - 1], blocks[stop]
                other = current.get("edge")
                if (not other or current["kind"] != first["kind"] or not other["top"] or not prev["edge"]["bottom"]
                        or current["page"] != prev["page"] + 1
                        or other["header"] != edge["header"]
                        or len(edge["bounds"]) != len(other["bounds"])
                        or any(abs(x - y) > 2 for x, y in zip(edge["bounds"], other["bounds"]))):
                    break
                rich = as_html or "merged_cells" in current["layout"]
                if rich and (rows + other["data_rows"]) * edge["columns"] > MAX_TABLE_CELLS:
                    break
                as_html = rich
                rows += other["data_rows"]
                stop += 1
        if stop == start + 1:
            output.append(first)
        else:
            output.append(joined_table(blocks[start:stop], markers, as_html))
        start = stop
    return output


def html_table(cells, spans):
    """Birleşik hücreli tabloyu önceden HTML için kaçırılmış içerikle yaz."""
    lines = ["<table>"]
    for r, row in enumerate(cells):
        tag = "th" if r == 0 else "td"
        parts = []
        for c, cell in enumerate(row):
            if cell is None:
                continue
            height, width = spans.get((r, c), (1, 1))
            attrs = (f' rowspan="{height}"' if height > 1 else "") + (f' colspan="{width}"' if width > 1 else "")
            parts.append(f"<{tag}{attrs}>{cell}</{tag}>")
        lines.append("<tr>" + "".join(parts) + "</tr>")
    return "\n".join([*lines, "</table>"])


def scanned_html_cells(table):
    return [[html.escape(cell, quote=False) if cell is not None else None for cell in row] for row in table.cells]


def scanned_table_text(table):
    if not table.grid.spans:
        return markdown_table([[escape_md(cell) for cell in row] for row in table.cells])
    return html_table(scanned_html_cells(table), table.grid.spans)


def scanned_edge(result, block, keep_rx):
    """Yalnız tek tablodan oluşan, başlığı güvenle okunmuş bir taramayı birleştir."""
    if len(result.tables) != 1 or not result.raster or result.borderless:
        return None
    table, = result.tables
    width, height, dpi = result.raster
    top = table.grid.ys[0] <= 0.15 * height
    bottom = table.grid.ys[-1] >= 0.85 * height
    if (not (top or bottom) or table.start or table.end != len(result.lines)
            or any(r == 0 for r, _ in table.uncertain)
            or any(c["row"] == 1 and c["status"] != "match" for c in block.get("number_checks", ()))):
        return None
    header = [cell for cell in table.cells[0] if cell]
    if any(rx.search(line) for rx in keep_rx
           for line in [*header, " ".join(header), *(result.lines[i] for i in table.header_lines)]):
        return None
    bounds = tuple(x * 72 / dpi for x in (width, height, *table.grid.xs))
    return table_edge(scanned_html_cells(table), table.grid.spans, bounds, top, bottom, block["text"])


def ocr_content(result, native, keep_rx, drop_rx):
    """Önce özgün satırları süz. Eksilen bir satırın hücrelerini tablo aracılığıyla geri koyma."""
    extra = []
    for line in result.lines:
        key = " ".join(line.split())
        if native[key]:
            native[key] -= 1
            extra.append("")
        elif any(rx.search(line) for rx in drop_rx) and not any(rx.search(line) for rx in keep_rx):
            extra.append("")
        else:
            extra.append(protect_start(escape_md(line)))

    parts, formatted, start = [], [], 0
    for table in result.tables:
        if all(extra[table.start:table.end]):
            parts.append("  \n".join(filter(None, extra[start:table.start])))
            parts.append(table)
            formatted.append(table)
            start = table.end
    parts.append("  \n".join(filter(None, extra[start:])))
    checks = result.read_numbers(formatted) if formatted and result.read_numbers is not None else ()
    # Sayı düzeltmesi açıksa Markdown ve dışa aktarımlar aynı hücrelerden üretilir.
    text = "\n\n".join(p if isinstance(p, str) else scanned_table_text(p) for p in parts if p)
    return text, formatted, checks


def table_layout(cells, spans):
    return {"rows": len(cells), "columns": len(cells[0]),
            "merged_cells": [{"row": r + 1, "column": c + 1, "rowspan": h, "colspan": w}
                             for (r, c), (h, w) in sorted(spans.items())]}


def add_ocr(args, pages, info, scanned, kept, keep_rx, drop_rx, fallback):
    """Görüntüyü ayrı bir blokta tut. Damga gibi kısa metinler kaynak katmanından da doğrulanabilsin."""
    from yerel_ocr import OcrError, recognize

    if not scanned:
        return scanned, kept
    additions = {}
    try:
        for number, result in recognize(args.pdf, scanned, args.ocr_lang or "tur", tables=args.tables,
                                        check_numbers=args.ocr_check_numbers, fix=args.ocr_fix_numbers,
                                        enhance=args.enhance_scans, borderless=args.borderless_tables):
            index = number - info[0]["no"]
            if result.enhancement is not None:
                info[index]["enhancement"] = result.enhancement
            native = collections.Counter(" ".join(ln["text"].split()) for ln in pages[index])
            text, formatted, checks = ocr_content(result, native, keep_rx, drop_rx)
            if result.candidate and (not formatted or len(formatted) < len(result.tables)):
                fallback.append(number)
            if text:
                additions[number] = standalone(number, "ocr", text)
                if formatted:
                    block = additions[number]["block"]
                    block["ocr_tables"] = [{"page": number, "table": i, **table_layout(t.cells, t.grid.spans)}
                                           for i, t in enumerate(formatted, 1)]
                    block["uncertain"] = [
                        {"page": number, **({"table": i} if len(formatted) > 1 else {}), "row": r + 1, "column": c + 1}
                        for i, t in enumerate(formatted, 1) for r, c in sorted(t.uncertain)]
                    block["number_checks"] = checks
                    if args.export_tables:
                        block["exports"] = [(t.cells, layout) for t, layout in zip(formatted, block["ocr_tables"])]
                    if result.borderless:
                        block["borderless"] = True
                    meta = info[index]
                    if (args.join_tables and not pages[index] and not meta.get("grids")
                            and not meta["rotated"] and not meta["broken"] and meta["hidden"] <= 0.5):
                        block["edge"] = scanned_edge(result, block, keep_rx)
                        if block["edge"]:
                            source = block["ocr_tables"][0]
                            block["layout"] = source if source["merged_cells"] else {}
            # Sonraki sayfayı açmadan önce bu sayfanın görüntüsünü serbest bırak.
            result.read_numbers = None
    except OcrError as exc:
        die(str(exc))
    by_page = collections.defaultdict(list)
    for ln in kept:
        by_page[ln["page"]].append(ln)
    out = []
    for page in info:
        number = page["no"]
        if number in additions:
            out.append(additions[number])
        out.extend(by_page[number])
    return [n for n in scanned if n not in additions], out


def without_edge_blanks(lines, hmap):
    """Üst/altbilgideki boş paragraf sayfa sonunda paragrafı bölmesin: iki sayfanın metni arasındaki boş satırlar,
    sonraki sayfa başlıkla başlamıyorsa atılır."""
    drop, last, blanks = set(), None, []
    for ln in lines:
        if "block" in ln:
            last, blanks = None, []
            continue
        if not ln["text"]:
            blanks.append(id(ln))
            continue
        if last and last["page"] != ln["page"] and not ln.get("lv", hmap.get(style_of(ln), 0)):
            drop.update(blanks)
        last, blanks = ln, []
    return [ln for ln in lines if id(ln) not in drop]


def build_blocks(lines, hmap, body, geo, mode, opts):
    blocks, cur = [], None
    right, width, spacing, small = geo["right"], geo["width"], page_leading(lines, geo), body[0] - SMALL
    lines = without_edge_blanks(lines, hmap)
    rows = [ln for ln in lines if ln["text"]]
    after = {id(a): b for a, b in zip(rows, rows[1:])           # hemen altındaki satır
             if a["page"] == b["page"] and a.get("column") == b.get("column")
             and b["base"] - a["base"] <= 1.5 * max(geo["leading"], a["size"])}

    def flush():
        nonlocal cur
        colon = 0
        if cur:
            if cur["level"] and cur["mark"] is None and sum(len(s.get("text", "")) for s in cur["spans"]) > 250:
                cur["level"], cur["demoted"] = 0, True
            if cur["level"]:            # başlık bölünmez: sonraki sayfanın işareti ondan sonra yazılır
                cur["spans"], cur["last"] = [s for s in cur["spans"] if "page" not in s], cur["page"]
            base_bold = bool(cur["level"]) or cur.get("demoted") or body[1]
            text = render(cur["spans"], base_bold, opts["raw"])
            if cur.get("demoted") and not opts["raw"] and text:
                text = f"**{text}**"
            if text:
                if cur["level"]:
                    if opts["strip_colon"]:
                        text, colon = text.rstrip(":").rstrip(), len(text) - len(text.rstrip(":"))
                    if not opts["raw"]:     # sondaki '#' başlık kapanışı sayılmasın
                        text = re.sub(r"(^|\s)(#+)$", r"\1\\\2", text)
                elif not opts["raw"]:
                    text = protect_start(text)
                blocks.append({"level": cur["level"], "li": cur["li"], "text": text, "page": cur["page"],
                               "last": cur["last"], "colon": ":" * colon})
        cur = None

    def fits(prev, ln):
        """Bu satırın ilk sözcüğü önceki satıra sığar mıydı? Sığıyorsa satır bilerek kırılmıştır."""
        char_w = (ln["x1"] - ln["x0"]) / max(1, len(ln["text"]))
        return prev["x1"] + char_w * (len(ln["text"].split()[0]) + 1) < right - 0.02 * width

    def hangs(prev, ln):
        """Asılı girinti: maddenin ya da kaynağın ilk satırı dolu, ötekiler içeriden başlar.

        Paragraf başı girintisinde ise girintili dolu satırın ardından sola dönülür. Ortalı satırlar ve tablo satırları değildir."""
        nxt, shift = after.get(id(ln)), ln["x0"] - prev["x0"]
        return cur["top"] is prev and prev["page"] == ln["page"] and 6 < shift <= 60 and not fits(prev, ln) \
            and abs(shift + ln["x1"] - prev["x1"]) > 4 and all(re.search(r"[^\W\d_]{2}", row["text"]) for row in (prev, ln)) \
            and not LIST_NO.match(ln["text"]) \
            and (LIST_NO.match(prev["text"]) or not SENT_END.search(prev["text"]) or re.search(r"\d\.$", prev["text"])) \
            and (nxt is None or (abs(nxt["x0"] - ln["x0"]) < 2 if ln["x1"] >= right - 0.03 * width else nxt["x0"] < prev["x0"] + 4))

    def continues(prev, ln):
        """Önceki gövde satırı bu satırda sürüyor mu?"""
        if prev["soft"]:
            return True
        full = prev["x1"] >= right - 0.03 * width
        if cur["li"]:
            if ln["x0"] < cur["x0"] - 6:
                return False                 # liste maddesinden sola dönüş: yeni paragraf
            return prev["ends_space"] if mode == "space" else prev["x1"] >= right - 0.2 * width
        if mode == "space":
            if geo["short_space"] >= 0.5 and fits(prev, ln) and (SENT_END.search(prev["text"]) or LIST_NO.match(ln["text"])):
                return False
            # Boşlukla bitmeyen dolu satır yalnız tire/eğik çizgiden bölünmüşse sürer;
            # aksi hâlde sağ kenara denk gelmiş bir paragraf sonudur.
            return prev["ends_space"] or (full and prev["text"][-1] in "-–/")
        if hangs(prev, ln):
            cur["hang"] = True
            return True
        if cur.get("hang") and prev["page"] == ln["page"] and ln["x0"] < prev["x0"] - 6:
            return False                     # asılı girintiden sola dönüş: sonraki madde
        indent = ln["x0"] > prev["x0"] + 6
        if mode == "margin":
            return full and not indent
        # Kısa satır cümleyi ya da bendi ("a) Bakan: Adalet Bakanını,") bitirmişse paragraf da bitmiştir
        short = prev["x1"] < right - 0.2 * width
        item = LIST_NO.match(ln["text"]) or short and LIST_NO.match(prev["text"]) and prev["text"].endswith(",")
        return not indent and not (short and SENT_END.search(prev["text"]) or item and fits(prev, ln))

    def starts(prev, ln):
        """Cümlesi bitmiş satırın ardından gelen, kendisi dolu olmayan satır, paragrafın devamı değildir. Sarılmış
        başlıkta son satıra bakılır; o noktayla biterse kalın bir cümledir."""
        end = ln
        while (nxt := after.get(id(end))) and style_of(nxt) == style_of(ln) and not fits(end, nxt):
            end = nxt
        return SENT_END.search(re.sub(r"\d+$", "", prev["text"])) and not prev["allbold"] \
            and not ln["text"][0].islower() and ln["text"][0] not in "(_" and end["x1"] < right - 0.1 * width \
            and (end is ln or not SENT_END.search(end["text"]))

    prev = None
    for ln in lines:
        if not ln["text"]:
            flush()
            if "block" in ln:
                blocks.append(ln["block"])
            prev = None
            continue
        if prev and prev.get("column") != ln.get("column"):
            flush()
            prev = None
        level, mark, before = ln.get("lv", hmap.get(style_of(ln), 0)), ln.get("mark"), prev and prev.get("mark")
        if len(ln["text"]) > 200 and mark is None:
            level = 0
        if level and "lv" not in ln and cur is not None and cur["level"] and prev is not None and "lv" in prev \
                and style_of(prev) == style_of(ln) and prev["page"] == ln["page"] \
                and not (fits(prev, ln) and (prev["x1"] - prev["x0"] < 0.6 * width or "mark" in prev or OWN_NO.match(ln["text"]))):
            level = ln["lv"] = cur["level"]      # numaralı başlığın sarılmış ikinci satırı
        dy = ln["base"] - prev["base"] if prev and prev["page"] == ln["page"] else None
        # büyük puntolu satırların aralığı da büyüktür: eşik satırın puntosuyla ölçeklenir
        scale = max(1.0, ln["size"] / body[0]) if body[0] else 1.0
        big_gap = dy is not None and geo["leading"] and dy > 1.25 * spacing.get(ln["page"], geo["leading"]) * scale
        note = NOTE_NO.match(ln["text"]) if ln.get("size", 0) < small else None
        if prev is not None and not level and min(prev["size"], ln["size"]) < small:
            # gövde ile dipnot arası, ardışık numaralı iki dipnot arası
            big_gap = big_gap or abs(prev["size"] - ln["size"]) >= SMALL \
                or bool(note and cur and cur["note"] and int(note.group(1)) == cur["note"] + 1)
        omission = bool(OMISSION.match(ln["text"]))
        in_body = cur is not None and cur["level"] == 0 and prev is not None and not big_gap \
            and not ln["bullet"] and not omission and not cur.get("omission")
        # Düzeyi --headings ile verilmiş, puntosu gövdeden ayrı satır hep başlıktır. Gövde puntosundaki kalın satır
        # paragrafın içindeki vurgu da olabilir: ona yine aşağıdaki süreklilik denetimi bakar.
        given = style_of(ln) in opts["given"] and abs(ln["size"] - body[0]) > 0.4
        if level and mark is None and in_body and not given and not starts(prev, ln) and continues(prev, ln) \
                and (abs(ln["size"] - body[0]) <= 0.4 or prev["page"] == ln["page"]):
            # Paragrafı sürdüren başlık stilindeki satır başlık değildir. Sayfa başındaki büyük
            # puntolu satır bunun dışındadır: önceki sayfanın dolu biten son satırını sürdürüyor
            # gibi görünür ama başlıktır.
            level = 0
        new = cur is None or ln["bullet"] or level != cur["level"] or big_gap or omission \
            or cur.get("omission")
        if level and (mark is not None or before is not None):
            new = mark != before        # bir yer iminin satırları tek başlık, iki yer imi iki ayrı başlıktır
        elif not new and level == 0:
            new = not continues(prev, ln)
        elif not new and level:
            # Bilerek kırılmış satır: ardışık iki ayrı başlık. Yoksa tek başlık satır sonunda sarılmıştır.
            new = not prev["soft"] and not (prev["ends_space"] and geo["short_space"] < 0.5) \
                and prev["x1"] - prev["x0"] < 0.6 * width and fits(prev, ln)
        if prev and ("chart" in ln or "chart" in prev):
            new = not (ln.get("chart") == prev.get("chart") == "y" and ln["page"] == prev["page"])
        if new:
            flush()
            cur = {"level": level, "li": ln["bullet"] and not level, "spans": [], "page": ln["page"], "last": ln["page"],
                   "omission": omission, "x0": ln["x0"], "top": ln, "mark": mark, "note": int(note.group(1)) if note else 0}
        else:
            last = cur["spans"][-1]["text"]
            if prev["soft"]:
                pass                          # yumuşak tire: sözcük boşluksuz birleşir
            elif level == 0 and "-" in last[-2:] and re.search(r"\w-$", last):
                # sözcük içi tireden bölünmüş satır boşluksuz birleşir ("B-" + "Blok"); rakamdan sonraki tire heceleme değildir
                if opts["dehyphenate"] and last[-2].isalpha() and ln["text"][:1].islower():
                    cur["spans"][-1]["text"] = last[:-1]
            elif not last.endswith((" ", " ")):
                cur["spans"].append({**cur["spans"][-1], "text": " ", "sup": False})
            if opts["page_markers"] and ln["page"] != cur["last"]:
                cur["spans"].append({"page": ln["page"]})
                cur["last"] = ln["page"]
        cur["spans"] += [dict(s) for s in ln["spans"]]
        prev = ln
    flush()
    return blocks


# ---------------------------------------------------------------- yazma

def slugify(text, limit=60):
    text = re.sub(r"</?sup>", "", text).replace("ı", "i").replace("İ", "I")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-") or "bolum"


def block_md(b):
    if b["level"]:
        return "#" * b["level"] + " " + b["text"]
    return ("- " if b["li"] else "") + b["text"]


def join_blocks(blocks, page_markers):
    """Blokları birleştirir. Paragrafın içinde başlayan sayfanın işareti metnindedir; "last" bloğun ulaştığı sayfadır."""
    parts, page, prev_li = [], None, False
    for b in blocks:
        if page_markers and b["page"] != page:
            parts.append(("\n\n" if parts else "") + f"<!-- s. {b['page']} -->")
            prev_li = False
        page = b["last"]
        sep = "" if not parts else ("\n" if b["li"] and prev_li else "\n\n")
        parts.append(sep + block_md(b))
        prev_li = b["li"]
    return "".join(parts) + "\n"


def link_text(text):
    """Bağlantı metninde ayraçlar dengeli olmalı: escape_md yalnız '[' işaretini kaçırır."""
    return re.sub(r"(?<!\\)([\[\]])", r"\\\1", text)


def plan_split(blocks, split_level, title, source, page_markers):
    """Bölüm dosyaları ve dizin: {klasöre göre yol: içerik}."""
    chunks, counters, trail = [], [0] * 7, {}
    for b in blocks:
        if b["level"] and b["level"] <= split_level:
            counters[b["level"]] += 1
            for deeper in range(b["level"] + 1, 7):
                counters[deeper] = 0
                trail.pop(deeper, None)
            trail[b["level"]] = b
            if chunks and all(x["level"] and x["level"] < b["level"] for x in chunks[-1]["blocks"]):
                chunks.pop()      # yalnız üst başlıktan oluşan parça: alt başlığın dosyasına taşınır
            parents = [trail[l] for l in sorted(trail) if l < b["level"]]
            chunks.append({"no": counters[1:split_level + 1], "title": b["text"], "level": b["level"], "blocks": parents + [b],
                           "head": b})
        elif not chunks:
            chunks.append({"no": [0], "title": "Giriş", "level": 1, "blocks": [b]})
        else:
            chunks[-1]["blocks"].append(b)
    # Dosyalar ada göre sıralanınca belge sırası bozulmasın: 100'den çok bölümde numara üç basamaklıdır
    width = [max([2] + [len(str(c["no"][i])) for c in chunks if i < len(c["no"])]) for i in range(split_level)]
    files, index, listed = {}, [f"# {title}", "", f"Kaynak: `{source}`", ""], set()
    for c in chunks:
        name = "bolumler/" + "-".join(f"{n:0{w}d}" for n, w in zip(c["no"], width)) + f"-{slugify(c['title'])}.md"
        files[name] = join_blocks(c["blocks"], page_markers)
        for b in c["blocks"]:       # kendi dosyası olmayan üst başlık: bağlantısız satır
            if b["level"] and b["level"] < c["level"] and id(b) not in listed:
                listed.add(id(b))
                index.append(f"{'  ' * (b['level'] - 1)}- {b['text']}")
        listed.add(id(c.get("head")))
        sub = sum(1 for b in c["blocks"] if b["level"] > split_level)
        note = f" — {sub} alt başlık" if sub else ""
        index.append(f"{'  ' * (c['level'] - 1)}- [{link_text(c['title'])}]({name}){note}")
    files["00-icindekiler.md"] = "\n".join(index) + "\n"
    return files, len(chunks)


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def output_sha256(text):
    """write_files ile aynı kodlama ve satır sonları, Windows dahil."""
    return hashlib.sha256(text.replace("\n", os.linesep).encode("utf-8", "replace")).hexdigest()


def block_record(page, text):
    # read_text satır sonlarını LF'e çevirir. Windows'ta üretilen blok da başka sistemde doğrulanabilir.
    return {"page": page, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def source_pages(records):
    """Birleştirilmiş blokların devam sayfaları dahil bütün kaynak sayfaları."""
    return [part["page"] for record in records for part in record.get("parts", [record])]


def ocr_start(first, last):
    label = str(first) if first == last else f"{first}–{last}"
    return f"<!-- OCR s. {label} -->"


def wrap_ocr(blocks):
    """Sayfa grupları kesinleşince her OCR bloğunu işaretle ve işaretler dahil özetle."""
    records = []
    for block in blocks:
        if block.get("kind") != "ocr":
            continue
        page, last = block["page"], block["last"]
        block["text"] = f"{ocr_start(page, last)}\n{block['text']}\n<!-- /OCR -->"
        record = block_record(page, block["text"])
        if page != last:
            record.update(block["layout"])
        records.append(record)
    return records


def pdf_stamp(path):
    """Uzun dönüştürmelerde aynı yolun okuma sırasında başka bir dosyaya dönüşmesini de yakala."""
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        die(f"dosya bulunamadı: {path}")
    except OSError as exc:
        die(f"PDF bilgileri okunamadı: {exc}")
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def pdf_sha256(path):
    try:
        return file_sha256(path)
    except OSError as exc:
        die(f"PDF özeti hesaplanamadı: {exc}")


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def checked_layout(record):
    """Boyutları ve çakışmaları, hücre sayısına bağlı bellek ayırmadan önce denetle."""
    rows, cols = record.get("rows"), record.get("columns")
    if (type(rows) is not int or type(cols) is not int or min(rows, cols) < 2
            or rows * cols > MAX_TABLE_CELLS or not isinstance(record.get("merged_cells"), list)):
        return None
    covered, occupied = set(), set()
    for span in record["merged_cells"]:
        keys = ("row", "column", "rowspan", "colspan")
        if not isinstance(span, dict) or any(type(span.get(k)) is not int or span[k] < 1 for k in keys):
            return None
        r, c, h, w = (span[k] for k in keys)
        if h * w == 1 or r + h - 1 > rows or c + w - 1 > cols:
            return None
        for i in range(r, r + h):
            for j in range(c, c + w):
                if (i, j) in occupied:
                    return None
                occupied.add((i, j))
                if (i, j) != (r, c):
                    covered.add((i, j))
    return rows, cols, covered


def ocr_layout(report, pages, continuations):
    """Raporun her tablosu için boyutlar ve birleşik hücrelerin kapladığı ek konumlar."""
    if "ocr_tables" not in report and not pages:
        return {}
    records = report.get("ocr_tables", [])
    counts = report.get("counts")
    if not isinstance(records, list) or not isinstance(counts, dict) or type(counts.get("tables")) is not int:
        return None
    expected = counts["tables"] - len(report.get("tables", [])) + continuations
    if "ocr_tables" not in report:  # Önceki sürüm sayfada yalnız bir tablo yazıyordu.
        return {(page, 1): None for page in pages} if expected == len(pages) else None
    if expected != len(records):
        return None
    layout, totals = {}, collections.Counter()
    previous, index = 0, 0
    for record in records:
        if not isinstance(record, dict) or any(type(record.get(k)) is not int for k in ("page", "table", "rows", "columns")):
            return None
        page, rows, cols = record["page"], record["rows"], record["columns"]
        index = index + 1 if page == previous else 1
        totals[page] += rows * cols
        if (page < previous or page not in pages or record["table"] != index or index > 64
                or totals[page] > MAX_TABLE_CELLS):
            return None
        previous = page
        layout[page, index] = checked_layout(record)
        if layout[page, index] is None:
            return None
    return layout if set(totals) == pages else None


def valid_parts(record, last):
    """Başlık ve her sayfanın verisi kendi satır aralığında kalır."""
    parts, page = record["parts"], record["page"]
    if not isinstance(parts, list) or len(parts) < 2 or page + len(parts) - 1 > last:
        return False
    for number, part in enumerate(parts, page):
        if (not isinstance(part, dict) or type(part.get("page")) is not int or part["page"] != number
                or not valid_digest(part.get("sha256")) or type(part.get("data_rows")) is not int
                or not 1 <= part["data_rows"] < 5000):
            return False
    if "merged_cells" in record:
        ends = list(itertools.accumulate((p["data_rows"] for p in parts), initial=1))
        if ends[-1] != record["rows"]:
            return False
        for span in record["merged_cells"]:
            row = span["row"]
            if row + span["rowspan"] - 1 > ends[bisect.bisect_left(ends, row)]:
                return False
    return True


def matching_scans(groups, sources):
    """Her parça tam bir kaynak tablosuna, her birleşim de aynı hücreye karşılık gelmeli."""
    tables = {t["page"]: t for t in sources}
    for group in groups:
        spans, offset, header = [], 0, None
        for part in group["parts"]:
            table = tables.get(part["page"])
            if not table or table["table"] != 1 or table["rows"] != part["data_rows"] + 1:
                return False
            key = table["columns"], [s for s in table["merged_cells"] if s["row"] == 1]
            if header is not None and key != header:
                return False
            header = key
            spans.extend(shifted_spans(table, offset))
            offset += part["data_rows"]
        if spans != group.get("merged_cells", []) or (spans and group["columns"] != header[0]):
            return False
    return True


def valid_table_parts(report, excluded, ocr_count, groups):
    """Birleştirilmiş her tablo, yalnız kendisine ait ardışık sayfaları kapsar."""
    previous = end = 0
    joined = len(groups)
    scanned = set(source_pages(groups))
    for record in report.get("tables", []):
        page = record["page"]
        if page < previous or page <= end or page in scanned:
            return False
        if "parts" in record:
            if page == previous or any(p["page"] in excluded for p in record["parts"]):
                return False
            joined += 1
            end = record["parts"][-1]["page"]
        previous = page
    counts = report.get("counts", {})
    if (not isinstance(counts, dict) or type(counts.get("joined_tables", 0)) is not int
            or counts.get("joined_tables", 0) != joined):
        return False
    return not joined or (type(report.get("page_markers")) is bool and type(counts.get("tables")) is int
                          and counts["tables"] == len(report.get("tables", [])) + ocr_count)


def valid_page_options(report, in_range):
    """Her sayfa tek bir sütun düzenine ve en fazla bir tarama işlemine sahip olabilir."""
    charts = report.get("chart_pages", [])
    if not isinstance(charts, list) or not all(map(in_range, charts)) or charts != sorted(set(charts)):
        return False
    for key in ("column_order", "scan_enhancements"):
        records = report.get(key, [])
        if not isinstance(records, list):
            return False
        previous = 0
        for item in records:
            if not isinstance(item, dict) or not in_range(item.get("page")) or item["page"] <= previous:
                return False
            previous = item["page"]
            if key == "column_order":
                if type(item.get("columns")) is not int or item["columns"] not in (2, 3):
                    return False
            else:
                angle = item.get("rotation_degrees")
                if (type(angle) not in (int, float) or not -5 <= angle <= 5
                        or type(item.get("contrast_stretched")) is not bool):
                    return False
    text_pages = {t["page"] for t in report.get("tables", [])}
    for key, allowed in (("horizontal_table_pages", text_pages),
                         ("borderless_table_pages", text_pages.union(report.get("ocr_table_pages", [])))):
        pages = report.get(key, [])
        if not (isinstance(pages, list) and all(map(in_range, pages))
                and pages == sorted(set(pages)) and set(pages) <= allowed):
            return False
    return True


def valid_report(report):
    """Doğrulama ve eski çıktıları temizleme kararlarında kullanılan alanları denetle."""
    if not isinstance(report, dict) or not valid_digest(report.get("pdf_sha256")):
        return False
    first, last, count = (report.get(k) for k in ("first_page", "last_page", "pages"))
    if not all(type(n) is int for n in (first, last, count)) or not 1 <= first <= last <= count:
        return False

    def in_range(page):
        return type(page) is int and first <= page <= last

    if any(type(report.get(k)) is not bool for k in ("raw_text", "dehyphenate", "truncated")):
        return False
    for key in ("image_only_pages", "ocr_pages", "broken_pages", "multicolumn_pages"):
        pages = report.get(key)
        if not isinstance(pages, list) or not all(map(in_range, pages)):
            return False
    for key in ("ocr_blocks", "tables"):
        records = report.get(key, [])
        if not isinstance(records, list) or any(not isinstance(rec, dict) or not in_range(rec.get("page"))
                                                or not valid_digest(rec.get("sha256")) for rec in records):
            return False
        if records and report["raw_text"]:
            return False
        for record in records:
            if any(k in record for k in ("rows", "columns", "merged_cells")):
                if (not record.get("merged_cells") or checked_layout(record) is None
                        or (key == "ocr_blocks" and "parts" not in record)):
                    return False
            if "parts" in record and not valid_parts(record, last):
                return False
    ocr_blocks = report.get("ocr_blocks", [])
    recognized = source_pages(ocr_blocks)
    if recognized != sorted(set(recognized)) or set(recognized).intersection(report["image_only_pages"]):
        return False
    scanned_tables = report.get("ocr_table_pages", [])
    if not isinstance(scanned_tables, list) or not all(map(in_range, scanned_tables)) \
            or scanned_tables != sorted(set(scanned_tables)) or not set(scanned_tables).issubset(recognized):
        return False
    if not valid_page_options(report, in_range):
        return False
    table_pages = set(scanned_tables)
    groups = [b for b in ocr_blocks if "parts" in b]
    grouped = set(source_pages(groups))
    continuations = len(recognized) - len(ocr_blocks)
    layout = ocr_layout(report, table_pages, continuations)
    if layout is None:
        return False
    excluded = set(report["image_only_pages"]).union(report["ocr_pages"], report["broken_pages"])
    if groups and (grouped.intersection(excluded) or not matching_scans(groups, report.get("ocr_tables", []))):
        return False
    if not valid_table_parts(report, excluded.union(recognized), len(layout) - continuations, groups):
        return False
    for key in ("ocr_low_confidence_cells", "ocr_number_checks"):
        cells = report.get(key, [])
        if not isinstance(cells, list):
            return False
        seen = set()
        for cell in cells:
            if (not isinstance(cell, dict) or not in_range(cell.get("page")) or cell["page"] not in table_pages
                    or any(type(cell.get(k)) is not int or cell[k] < 1 for k in ("row", "column"))):
                return False
            page, row, col = cell["page"], cell["row"], cell["column"]
            if page in grouped and row == 1 and (key == "ocr_low_confidence_cells" or cell.get("status") != "match"):
                return False
            table = cell.get("table", 1)
            if (type(table) is not int or (page, table) not in layout
                    or ((page, 2) in layout) != ("table" in cell)):
                return False
            size = layout[page, table]
            if size and (row > size[0] or col > size[1] or (row, col) in size[2]):
                return False
            pos = page, table, row, col
            if pos in seen:
                return False
            seen.add(pos)
            if "corrected" in cell or "support" in cell:
                from sayi_ocr import valid_correction
                if key != "ocr_number_checks" or not valid_correction(cell):
                    return False
            if key == "ocr_number_checks":
                if cell.get("status") == "different":
                    if (not all(isinstance(cell.get(k), str) and cell[k].strip() for k in ("first", "second"))
                            or cell["first"] == cell["second"]):
                        return False
                elif cell.get("status") not in ("match", "unreadable", "skipped") or "first" in cell or "second" in cell:
                    return False
    for key, kinds in (("dropped", ("kenar", "drop", "icindekiler", "dondurulmus")), ("doubled", ("cift",))):
        lines = report.get(key)
        if not isinstance(lines, list):
            return False
        for line in lines:
            if not isinstance(line, dict) or not in_range(line.get("p")) or line.get("k") not in kinds \
                    or not isinstance(line.get("t"), str) or type(line.get("top")) is not bool:
                return False
            if key == "doubled" and (type(line.get("n")) is not int or line["n"] < 0):
                return False
    blocks, colons = report.get("block_kinds"), report.get("colons")
    if not isinstance(blocks, str) or not re.fullmatch("[hlpot]+", blocks) or not isinstance(colons, dict):
        return False
    if blocks.count("o") != len(ocr_blocks) or blocks.count("t") != len(report.get("tables", [])):
        return False
    if recognized and type(report.get("page_markers")) is not bool:
        return False
    return all(isinstance(ends, list) and all(isinstance(end, str) and not end.strip(":") for end in ends)
               for ends in colons.values())


def checked_exports(report, base):
    """Dosya adlarını tablo sırasından türet. Eksik kayıtla denetimi atlama."""
    exports = report.get("export_sha256", {})
    records = report.get("table_exports", [])
    files = report.get("files", [])
    error = "rapor bozuk, tablo dosyalarının kayıtlarını denetle."
    if (not isinstance(exports, dict) or not isinstance(records, list)
            or not isinstance(files, list) or not all(isinstance(name, str) for name in files)
            or not all(map(valid_digest, exports.values()))):
        die(error)
    listed = {name for name in files if name.endswith((".xlsx", ".csv"))}
    if listed != set(exports) or ("export_sha256" in report) != ("table_exports" in report):
        die(error)
    if "table_exports" not in report:
        return exports
    if len(records) != report.get("counts", {}).get("tables") or bool(records) != bool(exports):
        die(error)
    workbook = base + ".xlsx"
    expected = {workbook} if workbook in exports else set()
    csv = len(exports) > len(expected)
    for n, record in enumerate(records, 1):
        filename = f"{base}-tablo-{n:03}.csv"
        if (not isinstance(record, dict)
                or not all(type(record.get(k)) is int for k in ("page", "last_page", "rows", "columns"))
                or not report["first_page"] <= record["page"] <= record["last_page"] <= report["last_page"]
                or min(record["rows"], record["columns"]) < 2 or type(record.get("ocr")) is not bool
                or record.get("csv") != (filename if csv else None)
                or record.get("sheet") != (f"Tablo {n:03}" if workbook in exports else None)):
            die(error)
        if csv:
            expected.add(filename)
    if set(exports) != expected:
        die(error)
    return exports


def previous_report(outdir, base, current):
    """Aynı adlı iki PDF'in ana metni, raporu ve bölümleri birbirine karışmasın."""
    path = os.path.join(outdir, base + ".rapor.json")
    try:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError):
        report = None
    if not valid_report(report):
        die(f"{path} geçerli bir dönüştürme raporu değil; başka bir klasör ver.")
    if any(report.get(k) != current[k] for k in ("pdf", "md")):
        die(f"{path} başka bir kaynağa veya çıktı klasörüne ait; başka bir klasör ver.")
    parts = report.get("section_sha256", {})
    if not isinstance(parts, dict) or any(not re.fullmatch(r"bolumler/[0-9]{2,}-[a-z0-9-]+\.md", name)
                                          or not valid_digest(value) for name, value in parts.items()):
        die(f"{path} içindeki bölüm kayıtları bozuk; başka bir klasör ver.")
    exports = checked_exports(report, base)
    expected = [base + ".md", *exports] + (["00-icindekiler.md", *parts] if parts else [])
    if report.get("files") != sorted(expected):
        die(f"{path} içindeki dosya listesi tutarsız; başka bir klasör ver.")
    if (parts or exports) and report["pdf_sha256"] != current["pdf_sha256"]:
        die(f"{path} içindeki çıktılar PDF'in önceki sürümüne ait. Başka bir klasör ver.")
    return report


def check_unchanged(path, key, previous, current):
    """Eski raporda özet yoksa ancak aynı içerik yeniden üretilebiliyorsa dosyayı yenile."""
    if os.path.lexists(path) and file_sha256(path) != previous.get(key, current.get(key)):
        die(f"{path} değiştirilmiş veya önceki çıktıyla eşleşmiyor; başka bir klasör ver.")


def check_output_paths(outdir, base, pdf):
    """Ana çıktı ve rapor bağlantı üzerinden de kaynağa veya bölüm dosyalarına yazmasın."""
    folder = os.path.realpath(os.path.join(outdir, "bolumler")).casefold()
    index = os.path.realpath(os.path.join(outdir, "00-icindekiler.md")).casefold()
    targets = set()
    for suffix in (".md", ".rapor.json"):
        path = os.path.join(outdir, base + suffix)
        target = os.path.realpath(path)
        if os.path.lexists(path) and not os.path.isfile(path):
            die(f"çıktı yazılamadı: {path} normal bir dosya değil; başka bir klasör ver.")
        if os.path.exists(target) and os.path.samefile(target, pdf):
            die(f"{path} kaynak PDF'in üzerine yazardı; başka bir klasör ver.")
        target = target.casefold()
        if target in targets or os.path.islink(path) and (target == index or os.path.dirname(target) == folder):
            die(f"{path} başka bir çıktıyla çakışıyor; başka bir klasör ver.")
        targets.add(target)


def old_exports(outdir, base, previous, report):
    """Yeni tablo dosyalarıyla çakışan kişisel dosyaları koru."""
    before = previous.get("export_sha256", {})
    fresh = report.get("export_sha256", {})
    reserved = {os.path.realpath(os.path.join(outdir, base + suffix)).casefold() for suffix in (".md", ".rapor.json")}
    stale = []
    for name in sorted(before.keys() | fresh.keys()):
        path = os.path.join(outdir, name)
        if os.path.realpath(path).casefold() in reserved:
            die(f"{path} başka bir çıktıyla çakışıyor, başka bir klasör ver.")
        if not os.path.lexists(path):
            continue
        if name not in before or os.path.islink(path) or not os.path.isfile(path) or file_sha256(path) != before[name]:
            die(f"{path} önceki tablo çıktısıyla eşleşmiyor, başka bir klasör ver.")
        if name not in fresh:
            stale.append(path)
    return stale


def clear_previous(outdir, base, report):
    """Tüm hedefleri taşımadan önce denetle. Yalnız değişmemiş eski bölümleri silmeye izin ver."""
    check_output_paths(outdir, base, report["pdf"])
    previous = previous_report(outdir, base, report)
    check_unchanged(os.path.join(outdir, base + ".md"), "md_sha256", previous, report)
    stale = old_exports(outdir, base, previous, report)
    parts = previous.get("section_sha256", {})
    source, index = os.path.basename(report["pdf"]), "00-icindekiler.md"
    names = set(report["files"])
    fresh = set(map(str.casefold, names))
    index_path = os.path.join(outdir, index)
    if os.path.lexists(index_path) and not os.path.isfile(index_path):
        if index in fresh:
            die(f"çıktı yazılamadı: {index_path} normal bir dosya değil; başka bir klasör ver.")
        return stale
    try:
        with open(index_path, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"(?m)^Kaynak: `(.+)`$", text)
        main = re.match(r'---\ntitle: .*\nkaynak: (".+")\n', text)      # "00-icindekiler.pdf"in ana çıktısı
        owner = m.group(1) if m else json.loads(main.group(1)) if main else ""
    except FileNotFoundError:
        owner = None
    except (OSError, ValueError):
        owner = ""
    if owner not in (None, source):
        if index in fresh:
            die(f"{index_path} " + (f"`{owner}` için yazılmış" if owner else "bu betiğin çıktısı değil")
                + "; başka bir klasör ver.")
        return stale
    # Bölmeden yeniden çalıştırmak da aynı adlı eski dizinle farklı bir ana metni yan yana bırakmamalı.
    if owner == source and base.casefold() != "00-icindekiler" and (not parts or os.path.islink(index_path)):
        die(f"{index_path} için geçerli bölüm raporu yok veya dosya bağlantı; başka bir klasör ver.")
    if parts and not os.path.islink(index_path):
        check_unchanged(index_path, "index_sha256", previous, report)
    folder = os.path.join(outdir, "bolumler")
    if os.path.islink(folder) or os.path.realpath(folder) != os.path.join(os.path.realpath(outdir), "bolumler"):
        if any(name.startswith("bolumler/") for name in names):
            die(f"{folder} bir bağlantı; başka bir klasör ver.")
        return stale
    if parts and owner == source and index not in fresh and not os.path.islink(index_path):
        stale.append(index_path)
    for name in sorted(parts.keys() | {n for n in names if n.startswith("bolumler/")}):
        path = os.path.join(outdir, name)
        if not os.path.lexists(path):
            continue
        if name not in parts or os.path.islink(path) or not os.path.isfile(path) or file_sha256(path) != parts[name]:
            if name in names:
                die(f"{path} önceki çıktıyla eşleşmiyor; başka bir klasör ver.")
        elif name.casefold() not in fresh:
            stale.append(path)
    return stale


def write_files(outdir, files, ready):
    """Tüm dosyaları ve yedekleri hazırla. Taşıma yarıda kalırsa önceki çıktıları geri yükle."""
    work, changes, done, created = [], [], [], []

    def staging(folder):
        work.append(tempfile.mkdtemp(prefix=".yeni-", dir=folder))
        return work[-1]

    os.makedirs(outdir, exist_ok=True)
    try:
        tmp = staging(outdir)
        for name, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(tmp, name)), exist_ok=True)
            options = {"mode": "wb"} if isinstance(text, bytes) else {"mode": "w", "encoding": "utf-8", "errors": "replace"}
            with open(os.path.join(tmp, name), **options) as f:
                f.write(text)
        stale = ready() or ()
        for i, name in enumerate(files):
            new, target, stage = os.path.join(tmp, name), os.path.join(outdir, name), tmp
            if os.path.islink(target):          # başka diskte olabilir, kopyayı hedefin yanına hazırla
                target = os.path.realpath(target)
                stage = staging(os.path.dirname(target))
                new = shutil.copyfile(new, os.path.join(stage, "yeni"))
            old = None
            if os.path.lexists(target):
                if not os.path.isfile(target):
                    raise OSError(f"{target} normal bir dosya değil")
                old = os.path.join(stage, f"eski-{i}")
                try:
                    os.link(target, old)        # eski içerik, os.replace sonrasında da ulaşılabilir
                except OSError:
                    shutil.copy2(target, old)
                shutil.copymode(target, new)
            changes.append((target, new, old))
        for i, path in enumerate(stale):
            changes.append((path, None, os.path.join(tmp, f"kalan-{i}")))

        for target, new, old in changes:
            if new is None:                     # artık gerekmeyen bölümü işlem bitene kadar tut
                os.replace(target, old)
            else:
                folder = os.path.dirname(target)
                if not os.path.isdir(folder):
                    os.mkdir(folder)
                    created.append(folder)
                os.replace(new, target)
            done.append((target, old))
    except BaseException as exc:
        errors = []
        for target, old in reversed(done):
            try:
                if old is None:
                    os.remove(target)
                else:
                    os.replace(old, target)
            except OSError as error:
                action = f"yedek: {old}" if old is not None else "yeni dosya kaldırılamadı"
                errors.append(f"{target} ({action}): {error}")
        for folder in reversed(created):
            try:
                os.rmdir(folder)                # yalnız bu işlemde açılmış ve boş kalmışsa
            except OSError:
                pass
        if errors:
            work.clear()                        # geri yüklenemeyen yedekleri silme
            raise OSError("geri alma tamamlanamadı: " + " | ".join(errors)) from exc
        raise
    finally:
        for folder in work:
            shutil.rmtree(folder)


# ---------------------------------------------------------------- ortak hazırlık

def open_pdf(path):
    if not os.path.isfile(path):
        die(f"dosya bulunamadı: {path}")
    try:
        return Document(path)
    except PdfError as exc:
        if exc.reason == "password":
            die("PDF parola korumalı; önce parolasız bir kopya gerekir.")
        with open(path, "rb") as f:
            head = f.read(1024)
            if b"%PDF-" in head and not has_eof(f):
                die("PDF açılamadı. HASARLI: dosyanın sonu eksik (yarım inmiş olabilir); yeniden indir")
        die(f"PDF açılamadı: {exc}")


def compile_all(patterns, option):
    out = []
    for p in patterns or []:
        try:
            out.append(re.compile(p))
        except re.error as exc:
            die(f"{option} deseni geçersiz ({p!r}): {exc}")
    return out


def prepare(args, doc):
    npages = len(doc)
    first, last = (given if given is not None else usual for given, usual in ((args.start_page, 1), (args.end_page, npages)))
    if not 1 <= first <= last <= npages:
        die(f"sayfa aralığı geçersiz: {first}–{last} (belge {npages} sayfa)")
    overrides = {}
    for item in filter(None, (args.headings or "").split(",")):
        if not re.match(r"^\s*\d+(\.\d+)?b?\s*=\s*[0-6]\s*$", item, re.I):
            die(f'--headings ögesi "stil=düzey" biçiminde olmalı (ör. 16b=1, düzey 0–6): {item!r}')
        k, v = item.split("=")
        overrides[parse_key(k)] = int(v)
    keep_rx, drop_rx = compile_all(args.keep, "--keep"), compile_all(args.drop, "--drop")
    pages, info = map(list, zip(*extract(args.pdf, first, last, getattr(args, "tables", False),
                                         getattr(args, "join_tables", False),
                                         borderless=getattr(args, "borderless_tables", False),
                                         columns=getattr(args, "columns", False),
                                         export=bool(getattr(args, "export_tables", None)))))
    tables, fallback = table_lines(pages, info, keep_rx, drop_rx)
    rotated = [(page["no"], text) for page in info for text in page["rotated"]]
    every = [ln for lines in pages for ln in lines]
    body = body_key_of(every)
    furn, suspects = find_furniture(pages, body, rough_leading(pages), keep_rx)
    toc = [t for t in doc.toc() if first <= t[2] <= last]
    furn -= bookmarked(pages, toc, furn, body)
    suspects = {key: rest for key, lns in suspects.items()
                if (rest := [ln for ln in lns if not any(rx.search(ln["text"]) for rx in drop_rx)])}
    toc_lines = set() if args.keep_toc else find_toc_lines(pages, npages)
    dropped, kept = [], []
    for ln in every:
        if id(ln) in tables:
            if tables[id(ln)]:
                kept.append(tables[id(ln)])
            continue
        if not ln["text"]:
            kept.append(ln)
            continue
        kind = None
        if any(rx.search(ln["text"]) for rx in keep_rx):
            kind = None
        elif any(rx.search(ln["text"]) for rx in drop_rx):
            kind = "drop"
        elif ln.get("in_grid"):
            kind = None       # karmaşık tablo düz metne dönse de tutarları üstbilgi sanıp silme
        elif id(ln) in furn:
            kind = "kenar"
        elif id(ln) in toc_lines:
            kind = "icindekiler"
        if kind:
            dropped.append({"p": ln["page"], "t": ln["text"], "k": kind, "top": ln["rel_y"] < 0.5})
        else:
            kept.append(ln)
    dropped += [{"p": p, "t": t, "k": "dondurulmus", "top": True} for p, t in rotated]
    before, body = body, body_key_of(kept)
    if before[0] == body[0] and all(page["hidden"] > 0.5 for page in info):
        body = before                   # OCR aynı puntoyu bir kalın bir ince okur: çoğunluk üstbilgi atılınca değişmesin
    hmap, stats, anchored = heading_map(kept, toc, body, overrides)
    geo = geometry(kept, body)
    levels = {k: v for k, v in hmap.items() if v > 0}
    refined = refine_levels(kept, toc, dropped, levels, geo, overrides)
    hmap.update(levels)
    article_text([ln for ln in kept if ln["text"] and "block" not in ln], hmap,
                 {page["no"] for page in info if page["hidden"] > 0.5}, overrides)
    own = collections.Counter()
    for ln in every:
        if ln.get("in_grid") or id(ln) not in furn:
            own[ln["page"]] += len(ln["text"])
    scanned, blank = image_only(doc, info, own)
    if scanned and tables:
        # Kısa bir metin tablosu, sayfanın kalanındaki taramadan bağımsız olabilir.
        mixed = set(scanned)
        for ln in kept:
            if ln["page"] in mixed and "block" in ln:
                ln["block"].pop("edge", None)
    if getattr(args, "ocr", False):
        scanned, kept = add_ocr(args, pages, info, scanned, kept, keep_rx, drop_rx, fallback)
    return {"npages": npages, "first": first, "last": last, "lines": kept, "dropped": dropped,
            "doubled": doubled(pages), "table_fallback": sorted(set(fallback)),
            "charts": [p["no"] for p in info if p.get("chart")],
            "columns": [{"page": p["no"], "columns": p["columns"]} for p in info if p.get("columns")],
            "enhancements": [{"page": p["no"], **p["enhancement"]} for p in info if "enhancement" in p],
            "suspects": suspects, "multicol": [page["no"] for page in info if page["multicol"]], "imageonly": scanned,
            "blank": blank, "broken": [page["no"] for page in info if page["broken"]], "ocr": [page["no"] for page in info if page["hidden"] > 0.5], "body": body, "toc": toc,
            "hmap": {k: v for k, v in hmap.items() if v > 0}, "allmap": hmap, "stats": stats,
            "anchored": anchored, "refined": refined, "geo": geo, "given": {k for k, v in overrides.items() if v}}


def doubled(pages):
    """Üst üste ikinci kez basılmış metinler; n: metnin o sayfaya, kopyalarıyla birlikte, kaç kez basıldığı."""
    out = []
    for lines in pages:
        copies = [t for ln in lines for t in ln["twice"]]
        whole = clean("".join(ln["text"] for ln in lines)) if copies else ""
        out += [{"p": lines[0]["page"], "t": t, "k": "cift", "top": False,
                 "n": whole.count(clean(t) or "\0") + sum(clean(x).count(clean(t) or "\0") for x in copies)} for t in copies]
    return out


def page_list(pages, limit=12):
    pages = sorted(pages)
    return ", ".join(map(str, pages[:limit])) + (f" … (+{len(pages) - limit})" if len(pages) > limit else "")


def line_summary(items, limit=6):
    """items: [(sayfa, metin)]. Rakamları '#' yapılmış kalıplar; rakamı değişen kalıbın yanında gerçek iki örnek."""
    groups = collections.defaultdict(list)
    for page, text in items:
        groups[furniture_key(text)].append((page, text))
    out = []
    for key, found in sorted(groups.items(), key=lambda g: -len(g[1]))[:limit]:
        real = list(dict((text, page) for page, text in reversed(found)).items())[::-1]
        out.append(f"{key!r}×{len(found)}" + (" (" + ", ".join(f"s. {page}: {text[:60]!r}" for text, page in
                                              (real[0], real[len(real) // 2])) + ")" if len(real) > 1 else ""))
    return "; ".join(out) + (f" … (+{len(groups) - limit} kalıp)" if len(groups) > limit else "")


def dropped_summary(dropped, kinds, limit=6):
    return line_summary([(d["p"], d["t"]) for d in dropped if d["k"] in kinds], limit)


# ---------------------------------------------------------------- probe

def cmd_probe(args):
    with open_pdf(args.pdf) as doc:
        st = prepare(args, doc)
        meta, truncated = doc.metadata, doc.truncated
        span = st["last"] - st["first"] + 1
        sample = sorted({st["first"] + round(i * (span - 1) / 14) for i in range(15)})  # iki uç da dahil
        looked = [doc.page(p, grids=True) for p in sample]
    lines, geo = st["lines"], st["geo"]
    chars = collections.Counter()
    for ln in lines:
        chars[ln["page"]] += len(ln["text"])
    images, tables = sum(len(p.images) for p in looked), sum(p.grids for p in looked)
    toc, drops = st["toc"], st["dropped"]
    toc_pages = sorted({d["p"] for d in drops if d["k"] == "icindekiler"})
    rot = [d for d in drops if d["k"] == "dondurulmus"]
    print(f"Dosya        : {os.path.basename(args.pdf)}")
    print(f"Sayfa        : {st['npages']}" + (f" (incelenen: {st['first']}–{st['last']})" if span != st["npages"] else "")
          + f" | Üretici: {meta.get('producer') or '?'} | Başlık: {meta.get('title') or '-'}")
    print(f"Metin        : sayfa başına ortanca {int(statistics.median(chars[p] for p in range(st['first'], st['last'] + 1)))} karakter; "
          f"yalnız görselden oluşan sayfa: {len(st['imageonly'])}/{span}")
    print(f"Yer imi      : {len(toc)}" + (f" (ilki s. {toc[0][2]}: {toc[0][1][:50]})" if toc else ""))
    print("İçindekiler  : " + (f"s. {page_list(toc_pages)} — {sum(d['k'] == 'icindekiler' for d in drops)} satır atılacak"
                               if toc_pages else "bulunamadı"))
    print("Üst/altbilgi (atılacak): " + (dropped_summary(drops, ("kenar", "drop")) or "yok")
          + (" [3 sayfadan kısa belge: yalnız sayfa numarası aranır]" if span < 3 else ""))
    if st["suspects"]:
        print("Üst/altbilgi (şüpheli, ATILMADI): " + line_summary([(ln["page"], ln["text"]) for lns in st["suspects"].values() for ln in lns]))
    print(f"Gövde stili  : {fmt_key(st['body'])}")
    print("Başlık adayları (stil → düzey | satır sayısı | ilk örnek):")
    for key in sorted(st["stats"], key=lambda k: (-k[0], not k[1])):
        mark = " [yer imi]" if key in st["anchored"] else ""
        print(f"  {fmt_key(key):>7} → {st['allmap'].get(key, 0)}{mark} | {st['stats'][key]['n']:>6} | {st['stats'][key]['sample']}")
    print("Satırdan bulunan düzeyler: " + (", ".join(f"{k} {n}" for k, n in st["refined"].items() if n) or "yok"))
    print(f"Paragraf     : satır sonu boşluk %{100 * geo['space_ratio']:.0f}, sağ kenara dayanan %{100 * geo['full_ratio']:.0f} "
          f"→ kip: {pick_para_mode(geo)}")
    print(f"Örneklem ({len(sample)} sayfa): {images} görsel, {tables} tablo")
    warns, blocking = [], False
    io, mc = st["imageonly"], st["multicol"]
    if not any(chars.values()) and not io:
        warns.append("BOŞ: belgede metin yok")
        blocking = True
    elif len(io) > 0.5 * span:
        warns.append("TARANMIŞ: metin katmanı yok ya da çok az metin var (convert --ocr ile deneyebilirsin)")
        blocking = True
    elif io:
        big = len(io) > 0.1 * span
        warns.append(f"{'KISMEN TARANMIŞ' if big else 'kısmen taranmış'}: s. {page_list(io)} yalnız görsel; "
                     "bu sayfaların metni --ocr olmadan aktarılmaz")
        blocking = blocking or big
    if truncated:
        warns.append("HASARLI: dosyanın sonu eksik (yarım inmiş olabilir); yeniden indir")
        blocking = True
    if st["broken"]:
        warns.append(f"BOZUK SAYFA: s. {page_list(st['broken'])} okunamadı; belgenin sağlam bir kopyasını bul")
        blocking = True
    ocr = st["ocr"]
    if ocr:
        big = len(ocr) > 0.1 * span
        warns.append(f"{'OCR KATMANI' if big else 'OCR katmanı'}: s. {page_list(ocr)} taranmış görüntü, metni görünmez OCR "
                     "katmanından geliyor; tanıma hatalarını verify göremez, birkaç sayfayı görüntüyle karşılaştır")
        blocking = blocking or big
    every = "".join(ln["text"] for ln in lines)
    wrong = sum(map(every.count, "ýþðÝÞÐ"))
    if wrong > 20 and wrong > 5 * sum(map(every.count, "ışğİŞĞ")):
        warns.append("YANLIŞ KODLAMA: metin katmanında ı, ş, ğ yerine ý, þ, ð var; Markdown'da da öyle çıkar")
        blocking = True
    if st["blank"] and any(chars.values()):
        warns.append(f"boş görünen sayfa: s. {page_list(st['blank'])}")
    if len(mc) > 0.2 * span:
        warns.append(f"ÇOK SÜTUN: {len(mc)}/{span} sayfada yan yana metin blokları (sütun ya da tablo)")
        blocking = True
    elif mc:
        warns.append(f"s. {page_list(mc)} yan yana metin blokları içeriyor (tablo ya da sütun); bu sayfaları gözle denetle")
    if tables > len(sample) * 0.3:
        warns.append("TABLO: tablo yoğun belge (çizgili tablolar için convert --tables)")
        blocking = True
    if rtl_ratio(lines) > 0.1:
        warns.append("SAĞDAN SOLA YAZI: bu betik desteklemez")
        blocking = True
    if rot:
        warns.append(f"döndürülmüş metin {len(rot)} satır (filigran olabilir), aktarılmaz, s. "
                     f"{page_list({d['p'] for d in rot})}: "
                     + "; ".join(f"{k!r}×{n}" for k, n in collections.Counter(d['t'][:30] for d in rot).most_common(3)))
    if images > len(sample):
        warns.append("görsel yoğun: görseller aktarılmaz")
    if len(st["stats"]) > 6:
        warns.append("çok sayıda başlık stili: --headings ile eşlemeyi daralt")
    print("Uyarılar     : " + ("; ".join(warns) if warns else "yok"))
    print("Sonuç        : " + ("UYGUN DEĞİL — SKILL.md 2. adımdaki yola geç" if blocking else "UYGUN"))


# ---------------------------------------------------------------- convert

def warn_table_cells(report):
    def location(cell):
        table = f" tablo {cell['table']}" if "table" in cell else ""
        return f"s. {cell['page']}{table} satır {cell['row']} sütun {cell['column']}"

    def warn(cells, message, field):
        if cells:
            examples = ", ".join(map(location, cells[:5]))
            print(f"UYARI        : {len(cells)} hücrede {message} ({examples}). Ayrıntılar raporda {field} alanında.")

    ocr_groups = [b for b in report.get("ocr_blocks", []) if "parts" in b]
    joined = [t["parts"] for t in [*report.get("tables", []), *ocr_groups] if "parts" in t]
    if joined:
        joined.sort(key=lambda parts: parts[0]["page"])
        ranges = ", ".join(f"{parts[0]['page']}–{parts[-1]['page']}" for parts in joined[:10])
        print(f"Devam eden   : {len(joined)} tablo (s. {ranges}{', …' if len(joined) > 10 else ''}). "
              "Sayfa geçişlerindeki satırları ve tekrarlanan başlıkları PDF'ten denetle.")
    grouped = set(source_pages(ocr_groups))
    merged = sum(len(t.get("merged_cells", [])) for t in [*report.get("tables", []), *ocr_groups])
    merged += sum(len(t["merged_cells"]) for t in report.get("ocr_tables", []) if t["page"] not in grouped)
    if merged:
        print(f"Birleşik     : {merged} birleşik hücre HTML tablosunda. Sınırlarını PDF görüntüsünden denetle.")
    warn(report.get("ocr_low_confidence_cells"), "OCR güveni düşük", "ocr_low_confidence_cells")
    if "ocr_number_checks" in report and report.get("ocr_blocks"):
        checks = report["ocr_number_checks"]
        if not checks:
            print("Sayı kontrolü: Taranmış tablo içinde kontrol edilecek rakamlı hücre bulunamadı.")
            return
        matches = sum(c["status"] == "match" for c in checks)
        corrected = [c for c in checks if "corrected" in c]
        action = f"{len(corrected)} hücre ek okumalarla düzeltildi." if corrected else "İlk okuma korundu."
        print(f"Sayı kontrolü: {len(checks)} hücrenin {matches} tanesinde iki okuma aynı. "
              f"{action} Değerleri PDF görüntüsünden denetle.")
        warn(corrected, "sayı düzeltildi", "ocr_number_checks")
        for status, message in (("different", "iki OCR okuması farklı"), ("unreadable", "ikinci okuma yapılamadı"),
                                ("skipped", "süre veya hücre sınırı nedeniyle ikinci okuma atlandı")):
            warn([c for c in checks if c["status"] == status], message, "ocr_number_checks")


def cmd_convert(args):
    if args.advanced:
        args.ocr_fix_numbers = args.enhance_scans = args.columns = args.borderless_tables = True
        args.join_tables = args.page_markers = True
        args.export_tables = args.export_tables or "both"
    if args.ocr_fix_numbers:
        args.ocr_check_numbers = True
    if args.enhance_scans or args.ocr_fix_numbers:
        args.ocr = True
    if args.join_tables or args.ocr_fix_numbers or args.export_tables or args.borderless_tables:
        args.tables = True
    if args.ocr_lang is not None and not args.ocr:
        die("--ocr-lang için --ocr seçeneğini de ver.")
    if args.ocr_check_numbers and not (args.ocr and args.tables):
        die("--ocr-check-numbers için --ocr ile birlikte --tables veya --join-tables kullan.")
    if args.raw_text and (args.ocr or args.tables):
        die("--raw-text ile --ocr, --tables veya --join-tables birlikte kullanılamaz.")
    stamp = pdf_stamp(args.pdf)
    with open_pdf(args.pdf) as doc:
        st = prepare(args, doc)
        title = args.title or doc.metadata.get("title")
        truncated = doc.truncated
    geo = st["geo"]
    mode = pick_para_mode(geo) if args.para_mode == "auto" else args.para_mode
    opts = {"raw": args.raw_text, "strip_colon": args.strip_colon, "dehyphenate": args.dehyphenate,
            "page_markers": args.page_markers, "given": st["given"]}
    blocks = build_blocks(st["lines"], st["hmap"], st["body"], geo, mode, opts)
    # OCR konumları ve ikinci okumalar kaynak sayfaya aittir. Çıktı blokları ise birden çok sayfayı kapsayabilir.
    table_blocks = [b for b in blocks if "ocr_tables" in b]
    if args.join_tables:
        blocks = join_table_pages(blocks, args.page_markers)
    ocr_blocks = wrap_ocr(blocks)
    if not blocks and st["broken"]:
        die(f"metin bulunamadı: s. {page_list(st['broken'])} bozuk, okunamadı; belgenin sağlam bir kopyasını bul")
    if not blocks:
        if args.ocr and st["imageonly"]:
            die(f"metin bulunamadı: s. {page_list(st['imageonly'])} OCR ile okunamadı. Dili ve görüntüyü denetle.")
        die("metin bulunamadı: PDF taranmış olabilir (probe ile kontrol et, convert --ocr ile dene).")
    if os.path.exists(args.outdir) and not os.path.isdir(args.outdir):
        die(f"çıktı yolu bir klasör değil: {args.outdir}")
    base = os.path.splitext(os.path.basename(args.pdf))[0]
    if args.split_level and base.casefold() == "00-icindekiler":
        die("--split-level dizini 00-icindekiler.md adıyla yazar, PDF'in ana çıktısı da bu adı alırdı; PDF'i yeniden adlandır.")
    title = " ".join((title or base).split())
    front = (f"---\ntitle: {json.dumps(title, ensure_ascii=False)}\n"
             f"kaynak: {json.dumps(os.path.basename(args.pdf), ensure_ascii=False)}\nsayfa: {st['npages']}\n---\n\n")
    md_path = os.path.join(args.outdir, base + ".md")
    files, nfiles = {}, 0
    if args.split_level:
        files, nfiles = plan_split(blocks, args.split_level, title, os.path.basename(args.pdf), args.page_markers)
    files[base + ".md"] = front + join_blocks(blocks, args.page_markers)
    levels, colons = collections.Counter(b["level"] for b in blocks), collections.defaultdict(list)
    for b in blocks:                    # ham metinde "# " ile başlayan gövde satırı da başlık gibi okunur, sırada sayılır
        if m := re.match(r"#{1,6} (.*)", block_md(b)):
            colons[m.group(1)].append(b["colon"])
    drops = st["dropped"]
    tables = [{**block_record(b["page"], b["text"]), **b["layout"]} for b in blocks if b.get("kind") == "table"]
    report = {"pdf": os.path.abspath(args.pdf), "pdf_sha256": pdf_sha256(args.pdf),
              "md": os.path.abspath(md_path), "md_sha256": output_sha256(files[base + ".md"]), "files": sorted(files),
              "pages": st["npages"], "first_page": st["first"],
              "last_page": st["last"], "body_style": fmt_key(st["body"]),
              "heading_map": {fmt_key(k): v for k, v in st["hmap"].items()}, "para_mode": mode,
              "raw_text": args.raw_text, "colons": {text: ends for text, ends in colons.items() if any(ends)},
              "dehyphenate": args.dehyphenate, "image_only_pages": st["imageonly"], "broken_pages": st["broken"],
              "ocr_pages": st["ocr"], "truncated": truncated,
              "multicolumn_pages": st["multicol"],
              "counts": {"headings": {str(k): v for k, v in sorted(levels.items()) if k},
                         "paragraphs": levels[0] - len(tables), "list_items": sum(b["li"] for b in blocks),
                         "bookmarks": len(st["toc"])},
              "block_kinds": "".join("h" if b["level"] else "l" if b["li"] else b.get("kind", "p")[0] for b in blocks),
              "dropped": drops, "doubled": st["doubled"]}
    if args.columns:
        report["column_order"] = st["columns"]
        if st["charts"]:
            report["chart_pages"] = st["charts"]
    if args.enhance_scans:
        report["scan_enhancements"] = st["enhancements"]
    if args.borderless_tables:
        horizontal = sorted({b["page"] for b in blocks if b.get("horizontal")})
        if horizontal:
            report["horizontal_table_pages"] = horizontal
        report["borderless_table_pages"] = sorted({b["page"] for b in blocks if b.get("borderless")})
    if args.ocr:
        report.update(ocr_lang=args.ocr_lang or "tur", ocr_blocks=ocr_blocks, page_markers=args.page_markers)
    if args.tables:
        scanned_tables = [table for b in table_blocks for table in b["ocr_tables"]]
        printed = len(scanned_tables) - sum(len(b["parts"]) - 1 for b in ocr_blocks if "parts" in b)
        report["counts"]["tables"] = len(tables) + printed
        # Her OCR bloğu önce bir paragraf sayıldı. Boş satırla ayrılan parçalardan tabloları düş.
        report["counts"]["paragraphs"] += sum(b["text"].count("\n\n") for b in table_blocks) - printed
        report.update(tables=tables, table_fallback_pages=st["table_fallback"])
        if args.join_tables:
            report["counts"]["joined_tables"] = sum("parts" in t for t in [*tables, *ocr_blocks])
            report["page_markers"] = args.page_markers
        if args.ocr:
            report["ocr_tables"] = scanned_tables
            report["ocr_table_pages"] = [b["page"] for b in table_blocks]
            report["ocr_low_confidence_cells"] = [cell for b in table_blocks for cell in b["uncertain"]]
            if args.ocr_check_numbers:
                report["ocr_number_checks"] = [{"page": b["page"], **check}
                                               for b in table_blocks for check in b["number_checks"]]
    if nfiles:
        report["index_sha256"] = output_sha256(files["00-icindekiler.md"])
        report["section_sha256"] = {name: output_sha256(text) for name, text in files.items() if name.startswith("bolumler/")}
    if args.export_tables:
        from tablo_disa_aktar import export_tables
        try:
            exports, records = export_tables(base, blocks, args.export_tables, report)
        except (ValueError, ImportError) as exc:
            die(f"tablo çıktısı hazırlanamadı. {exc}")
        files.update(exports)
        report["files"] = sorted(files)
        report["table_exports"] = records
        report["export_sha256"] = {name: hashlib.sha256(data).hexdigest() for name, data in exports.items()}
    files[base + ".rapor.json"] = json.dumps(report, ensure_ascii=False)

    def ready():
        stale = clear_previous(args.outdir, base, report)
        if pdf_stamp(args.pdf) != stamp:
            die("PDF dönüştürme sırasında değişti; convert'i yeniden çalıştır.")
        return stale

    try:
        write_files(args.outdir, files, ready)
    except OSError as exc:
        die(f"çıktı yazılamadı: {exc}")
    size = os.path.getsize(md_path)
    by_kind = collections.Counter(d["k"] for d in drops)
    print(f"Yazıldı      : {md_path} ({size / 1e6:.1f} MB)")
    if args.export_tables:
        if exports:
            print(f"Dışa aktarım : {len(records)} tablo, {len(exports)} dosya. Dosya adları raporda.")
        else:
            print("Dışa aktarım : tablo bulunamadığı için CSV veya Excel dosyası yazılmadı.")
    print(f"Sayfa aralığı: {st['first']}–{st['last']}")
    print("Başlıklar    : " + (", ".join(f"h{k}: {v}" for k, v in sorted(levels.items()) if k) or "yok")
          + f" | paragraf: {report['counts']['paragraphs']} | liste maddesi: {report['counts']['list_items']}"
          + f" | aralıktaki yer imi: {len(st['toc'])}")
    print(f"Başlık eşlemi: {report['heading_map']} | paragraf kipi: {mode}")
    if st["columns"]:
        print(f"Sütun sırası : s. {page_list([c['page'] for c in st['columns']])} soldan sağa okundu. Sırayı denetle.")
    if st["enhancements"]:
        enhanced = [c["page"] for c in st["enhancements"] if c["rotation_degrees"] or c["contrast_stretched"]]
        if enhanced:
            print(f"Tarama       : s. {page_list(enhanced)} eğim veya kontrast düzeltildi.")
    if report.get("horizontal_table_pages"):
        print(f"Yatay çizgili: s. {page_list(report['horizontal_table_pages'])} başlık ve sütun sınırlarını denetle.")
    if report.get("borderless_table_pages"):
        print(f"Çizgisiz     : s. {page_list(report['borderless_table_pages'])} sütun sınırlarını denetle.")
    if args.tables:
        print(f"Tablo        : {report['counts']['tables']} Markdown tablosu")
        if scanned_tables:
            print(f"OCR tablosu  : s. {page_list(report['ocr_table_pages'])}. Hücreleri sayfa görüntüsünden denetle.")
        warn_table_cells(report)
        if st["table_fallback"]:
            print(f"UYARI        : s. {page_list(st['table_fallback'])} bazı tablo adaylarının hücreleri "
                  "ayrılamadı, metinleri normal akışta işlendi.")
    print(f"Atılan satır : üst/altbilgi {by_kind['kenar']}, --drop {by_kind['drop']}, içindekiler {by_kind['icindekiler']}, "
          f"döndürülmüş {by_kind['dondurulmus']}")
    for kinds, label in ((("kenar",), "üst/altbilgi"), (("drop",), "--drop")):
        if any(d["k"] in kinds for d in drops):
            print(f"  {label}: {dropped_summary(drops, kinds)}")
    if truncated:
        print("UYARI        : dosyanın sonu eksik (yarım inmiş olabilir); metin de eksik olabilir")
    if st["imageonly"]:
        reason = "OCR ile ek metin alınamadı" if args.ocr else "metinleri aktarılmadı (OCR gerekir)"
        print(f"UYARI        : s. {page_list(st['imageonly'])} yalnız görsel; {reason}")
    if ocr_blocks:
        print(f"UYARI        : s. {page_list(source_pages(ocr_blocks))} yerel OCR ({report['ocr_lang']}) ile okundu. "
              "Tanıma hatalarını ve damga tekrarlarını sayfa görüntüsünden denetle.")
    if st["ocr"]:
        print(f"UYARI        : s. {page_list(st['ocr'])} taranmış; metin görünmez OCR katmanından geldi, tanıma hatası olabilir")
    if st["broken"]:
        print(f"UYARI        : s. {page_list(st['broken'])} bozuk, okunamadı; metinleri aktarılmadı")
    if st["blank"]:
        print(f"Not          : s. {page_list(st['blank'])} boş görünüyor")
    if st["multicol"]:
        print(f"UYARI        : s. {page_list(st['multicol'])} yan yana metin blokları içeriyor; okuma sırası bozulmuş olabilir")
    if nfiles:
        print(f"Bölünmüş     : {nfiles} dosya → {os.path.join(args.outdir, 'bolumler')}")
    elif size > 2e6:
        print("Not          : dosya 2 MB'ı aşıyor; --split-level ile bölümlere ayırmayı düşün")


# ---------------------------------------------------------------- verify

def pdftotext(pdf, first, last, mode):
    """(sayfa metinleri, bozuk olduğu için atlanan sayfalar)."""
    def run(first, last):
        res = subprocess.run(["pdftotext", "-enc", "UTF-8", "-f", str(first), "-l", str(last), *mode, pdf, "-"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        return res, [int(n) for n in re.findall(r"Kid object \(page (\d+)\)", res.stderr)]

    if last - first >= 150:             # uzun belgenin iki yarısı aynı anda okunur; bir yarısı aksarsa bütünü yeniden okunur
        middle = (first + last) // 2
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            halves = list(pool.map(run, (first, middle + 1), (middle, last)))
        if not any(res.returncode or skipped for res, skipped in halves):
            return "".join(res.stdout for res, _ in halves).split("\f")[:-1], []
    res, skipped = run(first, last)
    if res.returncode != 0:
        die(f"pdftotext başarısız (dosya hasarlı olabilir, yeniden indir): {res.stderr.strip()[:200]}")
    return res.stdout.split("\f")[:-1], skipped


def word_boxes(pdf, number, tokens):
    """Konumları yalnız -raw sözcüklerinin tamamı aynı sırada geri geldiyse kullan."""
    res = subprocess.run(["pdftotext", "-enc", "UTF-8", "-raw", "-bbox", "-f", str(number), "-l", str(number), pdf, "-"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode or res.stdout.count("<page ") != 1:
        return []
    pattern = (r'<word xMin="(-?\d+(?:\.\d+)?)" yMin="(-?\d+(?:\.\d+)?)" '
               r'xMax="(-?\d+(?:\.\d+)?)" yMax="(-?\d+(?:\.\d+)?)">(.*?)</word>')
    words = [(html.unescape(word), float(x), float(y), float(right), float(bottom))
             for x, y, right, bottom, word in re.findall(pattern, res.stdout)]
    return words if len(words) == res.stdout.count("<word ") and [w[0] for w in words] == tokens else []


def printed_once(pdf, number, text, flow):
    """Kalın ya da gölgeli görünsün diye aynı yere iki kez basılmış metni -raw iki kez yazar; ikincisi çıkarılır.

    Okuma sırası kipi (flow) yakın kopyayı kendisi siler: ham metin ondan uzunsa ya da art arda aynı sözcük dizisi varsa
    (eski sürümler alt alta, yenileri aynı satıra yazar) bakılır. PDFium kopyayı siler, rapora girmez. Karar sözcük
    kutularına göredir: page_rows'un eşiğiyle aynı yerde değilse (tabloda yinelenen satır) dokunulmaz."""
    raw, once = (len("".join(t.split()).replace("-", "")) for t in (text, flow))
    tokens, seen = text.split(), collections.defaultdict(list)

    def repeats(j):
        spots = seen[tokens[j]]
        near = [i for i in itertools.takewhile(lambda i: j - i <= 60, reversed(spots)) if tokens[i:j] == tokens[j:2 * j - i]]
        spots.append(j)
        return any(sum(map(len, tokens[i:j])) >= 4 for i in near)

    if raw - once < 4 and not any(map(repeats, range(len(tokens)))):
        return text
    words = word_boxes(pdf, number, tokens)
    if not words:
        return text                     # kutular sözcüklerle eşlenemedi
    places, out, at = collections.defaultdict(list), [], 0
    for ln in text.split("\n"):
        kept, n = [], len(ln.split())
        for word, x, y, _, _ in words[at:at + n]:
            if not any(abs(x - p) < 1.5 and abs(y - q) < 1 for p, q in places[word]):
                kept.append(word)
            places[word].append((x, y))
        at += n
        if kept or not n:
            out.append(ln if len(kept) == n else " ".join(kept))
    return "\n".join(out)


def reference_pages(pdf, first, last):
    """Başvuru metni: ([[(sayfa, metin)] — içerik sırası, okuma sırası], motorun adı ya da None)."""
    numbers = range(first, last + 1)
    if not shutil.which("pdftotext"):
        with open_pdf(pdf) as doc:
            pages = list(doc.pages(first, last))
        orders = [["\n".join(["".join(s["text"] for s in p["spans"]) for p in order(page)] + page.rotated) for page in pages]
                  for order in (lambda page: page.pieces, lambda page: [
                      p for row in page_rows(page.pieces)[0] for p in sorted(row["pieces"], key=lambda p: p["x0"])])]
        return [list(zip(numbers, texts)) for texts in orders], None
    orders, modes = [], (["-raw"], [])
    with tempfile.TemporaryDirectory() as tmp, open_pdf(pdf) as doc:
        # pdftotext sayfanın kesim alanı dışındaki yazıyı da okur; ona yalnız görünen alan verilir
        visible = os.path.join(tmp, "gorunen.pdf")
        source = visible if doc.save_visible(visible) else pdf
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            runs = list(pool.map(lambda mode: pdftotext(source, first, last, mode), modes))
        for mode, (texts, skipped) in zip(modes, runs):
            if skipped:         # -f ile -l atlanan sayfayı saymaz, numaralar kayar: hepsi okunur, atlananın yeri açılır
                texts, skipped = pdftotext(source, 1, len(doc), mode)
                for i, number in enumerate(skipped):
                    texts.insert(number - 1 + i, "")
                texts = texts[first - 1:last]
            orders.append(list(zip(numbers, texts + [""] * len(numbers))))
        with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
            orders[0] = list(zip(numbers, pool.map(lambda raw, flow: printed_once(source, *raw, flow[1]), *orders)))
    return orders, "pdftotext"


def beside_table_text(pdf, page, original, count):
    """Poppler'ın sözcük kutularını PDF'ten yeniden bulunan ayrık tablolara yerleştir."""
    regions = table_regions(page)
    if len(regions) != page.grids or any(grid is None for _, _, grid in regions):
        return None
    boxes = [box for _, box, _ in regions]
    if len(boxes) < count and not page.rotated and page.horizontal_rules:
        from cizgisiz import horizontal_bands
        bands = horizontal_bands(page.horizontal_rules, page.grid_bounds, page.pieces)
        boxes.extend(box for box, *_ in horizontal_tables(page, bands))
        boxes.sort(key=lambda box: (box[1], box[0]))
    if len(boxes) != count:
        return None
    if not any(left[3] > right[1] for left, right in zip(boxes, boxes[1:])):
        return None
    words = word_boxes(pdf, page.number, original.split())
    groups, gaps = [[] for _ in boxes], [[] for _ in range(len(boxes) + 1)]
    for word, x, y, right, bottom in words:
        if not x < right or not y < bottom:
            return None
        band = [(i, box) for i, box in enumerate(boxes) if y < box[3] and bottom > box[1]]
        if not band:
            # Başlıklar ve aradaki açıklamalar kendi sıralarında kalır.
            gaps[sum(box[3] <= y for box in boxes)].append(word)
            continue
        inside = [i for i, (x0, y0, x1, y1) in band if x0 <= x and right <= x1 and y0 <= y and bottom <= y1]
        if len(inside) != 1:
            return None     # sınırı kesen sözcük veya tablonun yanında başka yazı
        groups[inside[0]].append((y, x, word))
    if not all(groups):
        return None
    lines = []
    for gap, group in zip(gaps, groups):
        lines.extend((" ".join(gap), " ".join(w for _, _, w in sorted(group, key=lambda item: item[:2]))))
    return "\n".join([*lines, " ".join(gaps[-1])])


def column_order_match(pdf, raw, by_page, b, ignore, previous, columns, dehyphenate, charts=()):
    """Yeni sırayı yalnız kaynak sözcüklerin tümüyle ve değiştirilmemiş çıktıyla doğrula."""
    from sutunlar import ordered_words

    layout = []
    with tempfile.TemporaryDirectory() as tmp, open_pdf(pdf) as doc:
        visible = os.path.join(tmp, "gorunen.pdf")
        source = visible if doc.save_visible(visible) else pdf
        for page, original in raw:
            text = original
            if page in columns or page in charts:
                words = word_boxes(source, page, original.split())
                boxes = doc.page(page, grids=True).column_barriers if page in charts else None
                text = ordered_words(words, columns.get(page, 1), chart_boxes=boxes)
                if text is None or collections.Counter(text.split()) != collections.Counter(original.split()):
                    return None
            layout.append((page, text))
    result = compare([layout], by_page, b, ignore, dehyphenate)
    if (not result["diffs"] and not result["moved"] and not result["unfound"]
            and result["a"] == previous["a"] and result["removed"] == previous["removed"]):
        mode = "grafik ve okuma sırası" if charts else "sütun sırası"
        return result, f"pdftotext -raw -bbox ({mode})"
    return None


_FIGURE_LINE = re.compile(r"(?im)^[ \t]*(?:figure|fig\.?|şekil|grafik|chart) +\d+[.:] +[^\n]+")


def figure_prefix(raw, layout):
    """Sayfa başındaki şeklin etiketleri, numaralı açıklamaya kadar aynı sözcükler mi?"""
    a, b = _FIGURE_LINE.search(raw), _FIGURE_LINE.search(layout)
    if not a or not b or a[0].split() != b[0].split():
        return None
    before, after = raw[:a.start()].split(), layout[:b.start()].split()
    if (not 12 <= len(before) <= 500 or max(map(len, before)) > 20 or before == after
            or collections.Counter(before) != collections.Counter(after)):
        return None
    return layout[:b.start()] + raw[a.start():]


def figure_order_match(pdf, orders, by_page, b, ignore, dehyph, previous, columns):
    """Yalnızca değişmemiş çıktıda, sayfanın tamamı bağımsız sırayla birebir eşleşirse kullan."""
    if ignore:
        return None
    wanted = {d["page"] for d in previous["diffs"] if not by_page.get(d["page"])} & columns.keys()
    wanted &= {p for p, text in orders[0] if _FIGURE_LINE.search(text)}
    if not wanted:
        return None
    first, last = min(wanted), max(wanted)
    with tempfile.TemporaryDirectory() as tmp, open_pdf(pdf) as doc:
        visible = os.path.join(tmp, "gorunen.pdf")
        texts, skipped = pdftotext(visible if doc.save_visible(visible) else pdf, first, last, ["-layout"])
    if skipped or len(texts) != last - first + 1:
        return None
    layout = {p: new for p, text in orders[0] if p in wanted and (new := figure_prefix(text, texts[p - first]))}
    match = exact_layout_pages(layout, orders, by_page, b, ignore, dehyph, previous)
    if match and not match[0]["unfound"] and match[0]["removed"] == previous["removed"]:
        return match
    return None


def table_order_match(pdf, raw, by_page, b, ignore, previous, tables=()):
    """Sütunları karıştıran okuma sırasını yalnız bağımsız ve eksiksiz bir sayfa düzeni doğrularsa değiştir."""
    def check(layout):
        result = compare([layout], by_page, b, ignore)
        if (not result["diffs"] and not result["moved"] and not result["unfound"]
                and result["a"] == previous["a"] and result["removed"] == previous["removed"]):
            return result

    with tempfile.TemporaryDirectory() as tmp, open_pdf(pdf) as doc:
        visible = os.path.join(tmp, "gorunen.pdf")
        source = visible if doc.save_visible(visible) else pdf
        texts, skipped = pdftotext(source, raw[0][0], raw[-1][0], ["-layout"])
        if skipped or len(texts) != len(raw):
            return None
        layout = []
        for (page, original), text in zip(raw, texts):
            # Bir sayfadaki kayıp diğerindeki eklemeyle kapanamaz.
            if collections.Counter(clean(original)) != collections.Counter(clean(text)):
                return None
            layout.append((page, text))
        if result := check(layout):
            return result, "pdftotext -layout"

        # -layout da yan yana tabloları tek satır gibi okuyabilir. Raporun metnini kullanma.
        counts = collections.Counter(t["page"] for t in tables)
        beside = {m["page"] for m in previous.get("moved", ()) if counts[m["page"]] > 1}
        if not beside:
            return None
        positioned = list(raw)
        for i, (page, original) in enumerate(raw):
            if page in beside:
                text = beside_table_text(source, doc.page(page, grids=True, table_gaps=True), original, counts[page])
                if text is None or collections.Counter(clean(original)) != collections.Counter(clean(text)):
                    return None
                positioned[i] = layout[i] = page, text
        # Diğer sayfalarda ilk okuma zaten doğru olabilir.
        if result := check(positioned) or check(layout):
            return result, "pdftotext -layout / -raw -bbox"
    return None


NUMBERS = re.compile(r"[\d\s.,:;/()–—-]+")         # yalnız sayıdan oluşan satır


def number_table(raw, layout):
    """-layout sayfayı yalnız sayı tablosunun satırlarında mı -raw'dan farklı okuyor?

    -raw küçük tabloyu sütun sütun okuyabilir ("67 68 68 63 69"). Yan yana iki metin sütununu ya da yarım tabloyu satır
    satır okumak ise yanlış olabilir: içinde sayıdan başka metin olan satır, -raw'da da bitişik değilse kabul edilmez.
    Tablonun ilk satırı kısa sütun başlıklarıdır ("Cilt   Birleşim   Sayfa")."""
    whole, rows = clean(raw), [ln.strip() for ln in layout.split("\n") if ln.strip()]
    changed = [i for i, ln in enumerate(rows) if clean(ln) not in whole]
    numeric = [bool(NUMBERS.fullmatch(ln)) for ln in rows]
    tables = [list(run) for yes, run in itertools.groupby(range(len(rows)), numeric.__getitem__) if yes]
    heads = {run[0] - 1 for run in tables if sum(bool(re.search(r"\d.*\s{2,}\S*\d", rows[i])) for i in run) >= 2}
    return bool(heads) and all(numeric[i] or i in heads and len(cells := re.split(r"\s{2,}", rows[i])) > 1
                               and max(map(len, cells)) <= 20 for i in changed)


def number_table_match(pdf, orders, by_page, b, ignore, dehyph, previous):
    """Sütun sütun okunmuş sayı tablosu yüzünden farklı çıkan sayfaları -layout ile yeniden karşılaştırır.

    Sayfa yalnız iki okuma aynı karakterlerden oluşuyorsa, ayrılık sayı tablosundaysa ve Markdown yeni sıraya harfi harfine
    uyuyorsa değişir. Dönen: (sonuç, başvuru sıraları, sayfalar) ya da None."""
    raw = dict(orders[0])
    # En küçük tablo iki satır, iki sütundur; dört sayısı kendi satırlarında durmayan sayfa yeniden okunmaz
    wanted = {page for page in {d["page"] for d in previous["diffs"]}
              if sum(len(re.findall(r"\d+", ln)) for ln in raw[page].split("\n") if NUMBERS.fullmatch(ln)) >= 4}
    if not wanted:
        return None
    first, last = min(wanted), max(wanted)
    with tempfile.TemporaryDirectory() as tmp, open_pdf(pdf) as doc:
        visible = os.path.join(tmp, "gorunen.pdf")
        texts, skipped = pdftotext(visible if doc.save_visible(visible) else pdf, first, last, ["-layout"])
    if skipped or len(texts) != last - first + 1:
        return None

    def content(page, text):            # atılan satırlar çıkınca kalan karakterler, çıkarılanlar ve bulunamayanlar
        lines, removed, unfound = strip_dropped(text, by_page.get(page, []), ignore)
        return collections.Counter("".join(lines)), removed, unfound

    def same(page, one, two):           # atılanlarla ya da onlar çıkınca: -raw sayfa numarasını satıra yapıştırabilir ("yürütür.267")
        return collections.Counter(clean(one)) == collections.Counter(clean(two)) or content(page, one) == content(page, two)
    layout = {page: text for page, text in zip(range(first, last + 1), texts) if page in wanted
              and same(page, raw[page], text) and number_table(raw[page], text)}
    return exact_layout_pages(layout, orders, by_page, b, ignore, dehyph, previous)


def exact_layout_pages(layout, orders, by_page, b, ignore, dehyph, previous):
    """Yalnız tamamı eşleşen sayfaları tut. Diğer sayfalar önceki sırayla yeniden sınanır."""
    while layout:
        changed = [[(page, layout.get(page, text)) for page, text in pages] for pages in orders]
        result = compare(changed, by_page, b, ignore, dehyph)
        wrong = {d["page"] for d in result["diffs"] + result["moved"]} & layout.keys()
        if not wrong:
            better = result["loss"] < previous["loss"] and len(result["unfound"]) <= len(previous["unfound"])
            return (result, changed, sorted(layout)) if better else None
        layout = {page: text for page, text in layout.items() if page not in wrong}
    return None


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError) as exc:
        die(f"okunamadı: {path} ({exc})")


def lost_toc_lines(dropped, b, ignore):
    """İçindekiler sanılıp atılmış ama gövdede geçmeyen satırlar. Noktalı satırda azı olağandır (yazım farkı), ama bir
    sayfanın çoğu geçmiyorsa o sayfa içindekiler değildir (malzeme listesi). Sayfanın ilk noktalı satırından önceki ya da sonuncusundan sonraki düz satırda tek satır bile bildirilir."""
    pages, plain = collections.defaultdict(list), []
    for d in dropped:
        if d["k"] == "icindekiler":
            pages[d["p"]].append(d)
    entries = [d for ds in pages.values() for d in ds if TOC_LINE.search(d["t"])]
    lost = [d for d in entries if len(title := clean(TOC_LINE.sub("", d["t"]), ignore)) >= 4 and title not in b]
    missing, some = {id(d) for d in lost}, []
    for ds in pages.values():
        at = [i for i, d in enumerate(ds) if TOC_LINE.search(d["t"])]
        here = [ds[i] for i in at if id(ds[i]) in missing]
        some += here if len(here) >= 3 and len(here) > 0.5 * len(at) else []
        # Süren içindekiler sayfasının başındaki bir iki düz satır, önceki sayfada başlayan girdinin devamıdır
        begin = at[0] if at and at[0] <= 2 and ds[0]["p"] - 1 in pages else 0
        plain += [d for i, d in enumerate(ds) if at and i >= begin and not at[0] <= i <= at[-1]
                  and not TOC_HEAD.match(squash(d["t"])) and len(text := clean(d["t"], ignore)) >= 4 and text not in b]
    return plain + (lost if len(lost) > 0.2 * len(entries) else some)


def pages_without_text(pdf, pages):
    """Başka aracın Markdown'unda rapor yoktur: metni yok denecek kadar az olan, görselle kaplı sayfalar burada bulunur."""
    out = []
    with open_pdf(pdf) as doc:
        for number in (number for number, text in pages if len("".join(text.split())) < 150):
            page = doc.page(number)
            own = sum(len(s["text"].strip()) for p in page.pieces for s in p["spans"])
            if page.broken or page.images and (own < 10 or max(share for share, _ in page.images) >= 0.6):
                out.append(number)
    return out


def changed_numbers(moved, reference, by_page, md):
    """Yeri değişik metnin rakamları iki tarafta aynı mı? Dönen: (yalnız PDF'te olan sayılar, yalnız Markdown'da olanlar).

    Tablo hücreleri iki tarafta başka sırada okunur; harfleri tutan ama rakamı yer değiştirmiş sayı ("25.7" ile
    "27.5") ancak sayılar bütün olarak sayılınca görülür."""
    def numbers(text):
        return collections.Counter(re.findall(r"\d+(?:[.,]\d+)*", text))

    near = {page for m in moved if re.search(r"\d", m["text"]) for page in (m["page"] - 1, m["page"], m["page"] + 1)}
    if not near:
        return [], []
    there, local, here = collections.Counter(), collections.Counter(), numbers(md)
    for page, text in reference:
        own = numbers(text)
        there.update(own)               # Counter'da '+=' her seferinde bütün sözlüğü dolaşır
        if page in near:
            local.update(own)
    for lines in by_page.values():
        for d in lines:
            there.subtract(numbers(d["t"]))
    gone, new = list((+(there - here) & local).elements()), list((+(here - there)).elements())

    def digits(texts):
        return re.sub(r"\D", "", "".join(texts))

    def alike(x, y):                    # rakamları yer değiştirmiş ("257" ile "275") ya da tek rakamı değişmiş ("2018" ile "2019")
        return sorted(x) == sorted(y) or len(x) == len(y) > 1 and sum(p != q for p, q in zip(x, y)) == 1

    if digits(gone) == digits(new):     # "10" ile "6", "106": yalnız boşluk farkı
        return [], []
    if sorted(digits(gone)) != sorted(digits(new)):
        # Satır sonunda bölünmüş tutarlar da iki tarafta farklı sayılır: rakamları birbirini tutan çiftler bildirilir
        gone, new = ([x for x in one if any(alike(digits(x), digits(y)) for y in other)]
                     for one, other in ((gone, new), (new, gone)))
    return gone, new


def intact_ocr_table(text, record, markers, columns):
    """Bloğun tamamı kadar her sayfanın satırlarını ve işaretini de doğrula."""
    if "merged_cells" in record:
        _, changed = flatten_html_table(text, record, markers)
    else:
        rows = text.split("\n")
        if len(rows) < 3 or rows[1] != "|" + " --- |" * columns:
            return False
        _, changed = restore_table_parts(rows, record["parts"], markers)
    return not changed


def without_ocr(md, records, markers, sources=()):
    """Yalnız dönüştürme sırasında kaydedilen, değişmemiş OCR bloklarını karşılaştırmadan çıkar."""
    if not records:
        return md
    # Tabloları önceki ve sonraki düz satırlardan birer boş satır ayırabilir.
    columns = {t["page"]: t["columns"] for t in sources}
    parts, found, remaining = md.split("\n\n"), 0, []
    error = "OCR metni veya sayfa işaretleri değişmiş, eksik ya da raporla uyumsuz. PDF görüntüsüyle karşılaştır."
    start = None
    for i, part in enumerate(parts):
        if start is None:
            if not part.startswith("<!-- OCR s. "):
                remaining.append(part)
                continue
            if found >= len(records):
                die(error)
            record = records[found]
            page = record["page"]
            last = record["parts"][-1]["page"] if "parts" in record else page
            if not part.startswith(ocr_start(page, last) + "\n"):
                die(error)
            if markers and (not i or parts[i - 1] != f"<!-- s. {page} -->"):
                die(f"s. {page} OCR metni sayfa işaretinin yerinde değil. PDF görüntüsüyle karşılaştır.")
            start = i
        if part.removesuffix("\n").endswith("\n<!-- /OCR -->"):
            text = "\n\n".join(parts[start:i + 1]).removesuffix("\n")
            if block_record(page, text)["sha256"] != record["sha256"]:
                die(error)
            if "parts" in record:
                body = text.partition("\n")[2].removesuffix("\n<!-- /OCR -->")
                if not intact_ocr_table(body, record, markers, columns[page]):
                    die(error)
            found += 1
            remaining.append("")
            start = None
    if start is not None or found != len(records):
        die(error)
    return "\n\n".join(remaining)


def flatten_html_table(text, record, markers):
    """Yalnız ürettiğimiz tablo biçimini çöz. Hücredeki gerçek '<' işaretleri hâlâ kaçışlıdır."""
    spans = {(s["row"] - 1, s["column"] - 1): (s["rowspan"], s["colspan"]) for s in record["merged_cells"]}
    empty, _ = _grid_cells(record["rows"], record["columns"], spans)
    unstyled = CELL_STYLE.sub("", text)
    # İşaretin tam konumunu ve sayfa numarasını aşağıda parça özetleriyle denetle.
    if "parts" in record and markers:
        unstyled = re.sub(r"<!-- s\. [0-9]+ --> ", "", unstyled)
    skeleton = re.sub(r"(?<=>)[^<\n]+(?=<)", "", unstyled)
    if skeleton != html_table(empty, spans):
        return text, True
    changed = False
    if "parts" in record:
        rows, changed = restore_table_parts(text.split("\n")[:-1], record["parts"], markers, as_html=True)
        unstyled = CELL_STYLE.sub("", "\n".join(rows))
    # Tablo etiketleri boşluğa dönüşür. Satır başı '-' ve '#' liste veya başlık olmasın.
    plain = re.sub(r"<[^>]+>", " ", unstyled)
    return escape_md(html.unescape(plain)), changed


def restore_table_parts(rows, parts, markers, *, as_html=False):
    """Karşılaştırma için başlığı sayfa başlarına geri koy. Rapor metin kaynağı değildir."""
    header = rows[1] if as_html else rows[0]
    if sum(part["data_rows"] for part in parts) != len(rows) - 2:
        return [header, *rows[2:]], True
    restored, start, matches = [], 2, 0
    for part in parts:
        end = start + part["data_rows"]
        body = rows[start:end]
        if start > 2 and markers:
            marker = f"<!-- s. {part['page']} --> "
            pos = marker_position(body[0], as_html)
            if pos is None or not body[0].startswith(marker, pos):
                return [header, *rows[2:]], True
            body[0] = body[0][:pos] + body[0][pos + len(marker):]
        text = "\n".join([*rows[:2], *body])
        if as_html:
            text += "\n</table>"
        matches += block_record(part["page"], text)["sha256"] == part["sha256"]
        restored.append(header)
        restored.extend(body)
        start = end
    # Tek hücre düzenlendiyse diğer parçalar başlığı hâlâ doğrular. Fark listesine hayalî başlık kaybı ekleme.
    if not matches:
        return [header, *rows[2:]], True
    return restored, matches != len(parts)


def flatten_tables(md, records, markers=False):
    """Özeti özgün bloktan al, yalnız karşılaştırma kopyasından tablo işaretlerini çıkar."""
    if not records:
        return md, False
    parts, found, changed = md.split("\n\n"), 0, False
    for i, part in enumerate(parts):
        is_html = part.startswith("<table>\n")
        if not is_html and not part.startswith("| "):
            continue
        text = part.removesuffix("\n")
        rows = text.split("\n")
        if not is_html and (len(rows) < 3 or not re.fullmatch(r"\|(?: --- \|){2,}", rows[1])):
            continue
        if found >= len(records):
            die("Markdown'daki tablo sayısı raporla uyuşmuyor.")
        record = records[found]
        found += 1
        if block_record(record["page"], text)["sha256"] != record["sha256"]:
            changed = True
        if is_html != ("merged_cells" in record):
            changed = True
            continue
        if is_html:
            parts[i], mismatch = flatten_html_table(text, record, markers)
            changed |= mismatch
            continue
        if "parts" in record:
            rows, mismatch = restore_table_parts(rows, record["parts"], markers)
            changed |= mismatch
        else:
            del rows[1]

        def unpipe(m):
            if m[0] == r"\|":
                return "|"
            return " " if m[0] == "|" else m[0]
        parts[i] = re.sub(r"\\.|\|", unpipe, "\n".join(rows))
    return "\n\n".join(parts), changed or found != len(records)


def cmd_verify(args):
    if not os.path.isfile(args.md):
        die(f"dosya bulunamadı: {args.md}")
    md = read_text(args.md)
    stamp = pdf_stamp(args.pdf)
    with open_pdf(args.pdf) as doc:
        npages, truncated = len(doc), doc.truncated
    report_path = os.path.splitext(args.md)[0] + ".rapor.json"
    foreign, report = not os.path.exists(report_path), {}
    if foreign:
        print(f"Not: {os.path.basename(report_path)} yok; dosya bu betiğin ana çıktısı değil. Tüm PDF ile "
              "karşılaştırılıyor, üst/altbilgiler fark olarak görünür.", file=sys.stderr)
    else:
        try:
            report = json.loads(read_text(report_path))
        except (ValueError, RecursionError):
            report = None
        if isinstance(report, dict) and report.get("ignore_chars"):
            die("rapor betiğin eski sürümüyle yazılmış, bütün ':' işaretlerini yok sayıyor; convert'i yeniden çalıştır.")
        if isinstance(report, dict) and "pages" in report and "pdf_sha256" not in report:
            die("eski raporda PDF özeti yok; convert'i yeni bir klasörde yeniden çalıştır.")
        if not valid_report(report):
            die(f"rapor bozuk: {report_path}; convert'i yeniden çalıştır.")
        base = os.path.splitext(os.path.basename(args.md))[0]
        for name, digest in checked_exports(report, base).items():
            path = os.path.join(os.path.dirname(args.md), name)
            if os.path.islink(path) or not os.path.isfile(path) or file_sha256(path) != digest:
                die(f"tablo dosyası eksik veya değişmiş. {path}")
        if report["pages"] != npages:
            die(f"bu Markdown {report['pages']} sayfalık bir PDF'ten üretilmiş, verilen PDF {npages} sayfa; dosyaları denetle.")
        if report["pdf_sha256"] != pdf_sha256(args.pdf):
            die("PDF değişmiş veya rapor başka bir PDF'e ait; dosyaları denetle, convert'i yeni bir klasörde yeniden çalıştır.")
    first, last = report.get("first_page", 1), report.get("last_page", npages)
    ignore = args.ignore or ""
    dropped, by_page = report.get("dropped", []), collections.defaultdict(list)
    for d in dropped + report.get("doubled", []):
        by_page[d["p"]].append(d)
    recognized = report.get("ocr_blocks", [])
    columns = {item["page"]: item["columns"] for item in report.get("column_order", [])}
    charts = set(report.get("chart_pages", []))
    original = (columns or charts or report.get("tables")) and report.get("md_sha256") == output_sha256(md)
    md = without_ocr(md, recognized, report.get("page_markers", False), report.get("ocr_tables", ()))
    tables = report.get("tables", [])
    md, table_changed = flatten_tables(md, tables, report.get("page_markers", False))
    plain = md_plain(restore_colons(md, report.get("colons", {})), report.get("raw_text", False), foreign, report.get("block_kinds", ""))
    b = clean(plain, ignore)
    orders, engine = reference_pages(args.pdf, first, last)
    r = compare(orders, by_page, b, ignore, report.get("dehyphenate", False), foreign)
    if engine and original and (columns or charts) and not table_changed and (r["diffs"] or r["moved"]):
        layout = column_order_match(args.pdf, orders[0], by_page, b, ignore, r, columns, report["dehyphenate"], charts)
        if layout is not None:
            r, engine = layout
    figures = []
    if engine and original and columns and not table_changed and r["diffs"]:
        better = figure_order_match(args.pdf, orders, by_page, b, ignore, report["dehyphenate"], r, columns)
        if better:
            r, orders, figures = better
    confirmed = []
    if engine and not foreign and not table_changed and r["diffs"] \
            and (better := number_table_match(args.pdf, orders, by_page, b, ignore, report.get("dehyphenate", False), r)):
        r, orders, confirmed = better
    gone, new = changed_numbers(r["moved"], orders[0], by_page, plain)
    table_pages = [part for t in tables for part in t.get("parts", [t])]
    if (engine and original and tables and not table_changed and not gone and not new
            and r["moved"] and not r["diffs"] and not r["unfound"]
            and {m["page"] for m in r["moved"]} <= {t["page"] for t in table_pages}):
        layout = table_order_match(args.pdf, orders[0], by_page, b, ignore, r, table_pages)
        if layout is not None:
            r, engine = layout
    if pdf_stamp(args.pdf) != stamp:
        die("PDF doğrulama sırasında değişti; dosyaları denetle.")
    if recognized:
        print(f"UYARI: s. {page_list(source_pages(recognized))} yerel OCR metni değişmemiş. "
              "Bu bloklar karşılaştırma dışı. Tanınan metni PDF görüntüsünden denetle.")
        if report.get("ocr_table_pages"):
            print(f"UYARI: s. {page_list(report['ocr_table_pages'])} OCR tablosundaki değerleri ve "
                  "hücrelerin yerini PDF görüntüsünden denetle.")
    if report.get("ocr_table_pages") or report.get("tables"):
        warn_table_cells(report)
    if r["a"] == 0:
        if recognized:
            if report["image_only_pages"]:
                print(f"UYARI: s. {page_list(report['image_only_pages'])} OCR ile ek metin alınamadı.")
            if report["broken_pages"]:
                print(f"UYARI: s. {page_list(report['broken_pages'])} bozuk, okunamadı.")
            if truncated or report["truncated"]:
                print("UYARI: PDF'in sonu eksik.")
            if b:
                die("OCR blokları dışında karşılaştırılamayan metin var. PDF görüntüsünü denetle.")
            print("Sonuç: GÖRSEL KONTROL GEREKLİ (OCR için bağımsız başvuru metni yok)")
            sys.exit(1)
        die("başvuru metni boş: PDF'te metin katmanı yok ya da okunamadı; karşılaştırma yapılamadı.")
    kinds = {"kenar": "üst/altbilgi", "drop": "--drop", "icindekiler": "içindekiler", "dondurulmus": "döndürülmüş"}
    counts = collections.Counter(d["k"] for d in dropped)
    print(f"Karşılaştırma motoru: {engine or 'yerleşik motor (pdftotext yok; bağımsız denetim değil)'} | sayfa {first}–{last}")
    print(f"Karakter (boşluksuz) : PDF {r['a']} | MD {len(b)}")
    if dropped:
        print("Bilerek atılan, karşılaştırma dışı: " + ", ".join(
            f"{kinds[k]} {counts[k]} satır / {r['removed'][k]} karakter" for k in kinds if counts[k]))
        for k in ("kenar", "drop", "dondurulmus"):
            if counts[k]:
                print(f"  {kinds[k]}: {dropped_summary(dropped, (k,), 12)}")
    if r["unfound"]:
        print(f"  ({len(r['unfound'])} atılan satır başvuru metninde bulunamadı)")

    def quote(text, limit=90):
        return text[:limit] + ("…" if len(text) > limit else "")

    miss, extra = [d["miss"] for d in r["diffs"] if d["miss"]], [d["extra"] for d in r["diffs"] if d["extra"]]
    moved = sum(len(m["text"]) for m in r["moved"])
    print(f"PDF'te olup MD'de olmayan : {len(miss)} yer, {sum(map(len, miss))} karakter")
    print(f"MD'de olup PDF'te olmayan : {len(extra)} yer, {sum(map(len, extra))} karakter")
    print(f"Yalnız yeri farklı        : {len(r['moved'])} parça, {moved} karakter")
    if r["joined"] or r["hyphens"]:
        print(f"Satır sonu tiresi         : {r['joined']} birleştirildi; {r['hyphens']} tireyi pdftotext sildi, MD'de duruyor")
    def place(d):
        return f"  s. {d['page']}: …{b[max(0, d['at'] - 30):d['at']]}▶ "

    for d in sorted(r["diffs"], key=lambda d: -len(d["miss"] + d["extra"]))[:args.show]:
        print(place(d) + " ".join(
            f"{label} [{len(text)}] {quote(text)}" for label, text in zip(("EKSİK", "FAZLA"), d["shown"]) if text))
    for m in sorted(r["moved"], key=lambda m: -len(m["text"]))[:args.show]:
        print(place(m) + f"YERİ FARKLI [{len(m['text'])}] {quote(m['text'])}")
    hidden = max(0, len(r["diffs"]) - args.show) + max(0, len(r["moved"]) - args.show)
    if hidden:
        print(f"  … {hidden} fark daha var; --show {max(len(r['diffs']), len(r['moved']))} ile hepsi görünür")

    warns = []
    if table_changed:
        warns.append("tablo içeriği veya hücre düzeni dönüştürmeden sonra değişmiş, PDF'ten denetle")
    if figures:
        warns.append(f"s. {page_list(figures)} şekil etiketlerinin sırası pdftotext -layout ile doğrulandı")
    if confirmed:
        warns.append(f"s. {page_list(confirmed)} sayı tablosunu pdftotext sütun sütun okuyor; satır sırası pdftotext -layout ile "
                     "doğrulandı")
    if not engine:
        warns.append("pdftotext yok: metin, onu çıkaran motorun kendisiyle karşılaştırıldı; motorun atladığı harf görünmez")
    if any(SCRIPT_DIGITS.search(text) for text in miss + extra):
        warns.append("üst veya alt simgeli rakam farkı var, sayıların anlamını PDF'ten denetle")
    if any(re.search(r"[∙•*]", text) for text in miss + extra):
        warns.append("∙, • veya * işareti farklı, varsa çarpma işlemini ve dipnotları PDF'ten denetle")
    if truncated or report.get("truncated"):
        warns.append("PDF'in sonu eksik (yarım inmiş olabilir)")
    if foreign and (pictures := pages_without_text(args.pdf, orders[0])):
        warns.append(f"s. {page_list(pictures)} yalnız görsel ya da bozuk; PDF'te metinleri yok, Markdown'da olup olmadıkları denetlenmedi")
    if report.get("image_only_pages"):
        warns.append(f"s. {page_list(report['image_only_pages'])} yalnız görsel veya az metinli; görüntüdeki yazı denetlenmedi")
    if report.get("broken_pages"):
        warns.append(f"s. {page_list(report['broken_pages'])} bozuk, okunamadı; metinleri Markdown'da yok")
    if report.get("ocr_pages"):
        warns.append(f"s. {page_list(report['ocr_pages'])} metni OCR katmanından; denetim aktarımı ölçer, OCR'ın doğru okuduğunu değil")
    turned = collections.defaultdict(set)
    for d in dropped:
        if d["k"] == "dondurulmus":
            turned[d["t"]].add(d["p"])
    turned = {text: on for text, on in turned.items() if len(on) < 3}       # her sayfada yinelenen filigrandır
    if len(turned) > 5 or sum(map(len, turned)) >= 80:
        warns.append(f"{len(turned)} ayrı döndürülmüş satır aktarılmadı, s. {page_list(set().union(*turned.values()))}: "
                     + "; ".join(repr(quote(text, 40)) for text in sorted(turned)[:3]))
    lost = lost_toc_lines(dropped, b, ignore)
    if lost:
        warns.append(f"içindekiler sanılıp atılan {len(lost)} satır gövdede geçmiyor (--keep-toc?): "
                     + "; ".join(f"s. {d['p']} {quote(d['t'], 60)!r}" for d in lost[:3]))
    if gone:
        warns.append("yeri farklı metinde sayılar tutmuyor, PDF'in o sayfasından denetle; yalnız PDF'te: "
                     + ", ".join(gone[:8]) + " | yalnız MD'de: " + ", ".join(new[:8]))
    for w in warns:
        print("UYARI: " + w)
    ratio = r["loss"] / r["a"]
    longest = max((max(len(d["miss"]), len(d["extra"])) for d in r["diffs"]), default=0)
    if table_changed or longest >= 40 or ratio >= 0.001 and r["loss"] > 10 or ratio >= 0.1:
        verdict = "BAŞARISIZ"
    elif moved > 0.02 * r["a"]:
        verdict = "SIRA FARKI (aynı metin, farklı sırada: çok sütun ya da başvuru sırası; gözle denetle)"
    elif r["loss"] or r["moved"] or warns or recognized:
        verdict = "KABUL EDİLEBİLİR (her farkı ve uyarıyı oku, açıkla)"
    else:
        verdict = "TAM EŞLEŞME"
    scope = " (yalnız PDF metin katmanı)" if recognized else ""
    print(f"Sonuç: {verdict}{scope} — fark oranı %{100 * ratio:.4f}")
    print("Not: bu denetim metnin eksiksizliğini ölçer; paragraf sınırlarını, başlık düzeylerini, sözcük arası "
          "boşlukları ve bilerek atılan satırların doğru seçilip seçilmediğini ölçmez.")
    if report.get("tables"):
        print("Not: tablodaki değerlerin doğru hücrelere yerleştiğini PDF görüntüsünden denetle.")
    if charts:
        print(f"Not: s. {page_list(sorted(charts))} grafik ve şekil etiketlerini görüntüden denetle.")
    if columns:
        print(f"Not: s. {page_list(sorted(columns))} sütun geçişlerini ve dipnotların sırasını görüntüden denetle.")
    sys.exit(0 if verdict.startswith(("TAM", "KABUL")) else 1)


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--start-page", type=int, help="ilk sayfa (kapak/önsöz atlamak için)")
    common.add_argument("--end-page", type=int, help="son sayfa")
    common.add_argument("--headings", help='stil=düzey listesi, ör. "16b=1,13b=2,11.5b=3,22b=0" (0: başlık sayma)')
    common.add_argument("--drop", action="append", help="eşleşen satırları at (regex); yinelenebilir")
    common.add_argument("--keep", action="append", help="eşleşen satırları asla atma (regex); yinelenebilir")
    common.add_argument("--keep-toc", action="store_true", help="içindekiler satırlarını atma")
    p = sub.add_parser("probe", parents=[common], help="yapıyı raporla")
    p.add_argument("pdf")
    p.set_defaults(fn=cmd_probe)
    c = sub.add_parser("convert", parents=[common], help="Markdown üret")
    c.add_argument("pdf")
    c.add_argument("outdir")
    c.add_argument("--split-level", type=int, default=0, choices=range(0, 7), metavar="0-6",
                   help="bu düzeye kadarki başlıklardan ayrı dosyalar üret")
    c.add_argument("--para-mode", choices=["auto", "space", "margin", "gap"], default="auto")
    c.add_argument("--strip-colon", action="store_true", help="başlık sonundaki ':' işaretini sil")
    c.add_argument("--dehyphenate", action="store_true", help="satır sonu tirelemesini birleştir (tireyi siler)")
    c.add_argument("--page-markers", action="store_true", help="<!-- s. N --> sayfa işaretleri ekle")
    c.add_argument("--raw-text", action="store_true", help="Markdown kaçışı ve kalın/italik işareti kullanma")
    c.add_argument("--ocr", action="store_true", help="taranmış sayfaları yerel Tesseract ile oku")
    c.add_argument("--ocr-lang", help="--ocr dili (varsayılan tur, ör. tur+eng)")
    c.add_argument("--tables", action="store_true", help="çizgili tabloları ve dikdörtgen birleşik hücreleri aktar, "
                   "taranmış sayfalar için --ocr da ekle")
    c.add_argument("--join-tables", action="store_true",
                   help="--tables seçeneğini aç ve ardışık sayfalarda aynı başlıkla devam eden tabloları birleştir. "
                        "Taranmış tablolar için --ocr da ekle")
    c.add_argument("--ocr-check-numbers", action="store_true",
                   help="--ocr --tables veya --ocr --join-tables ile rakam içeren hücreleri yeniden oku ve farkları bildir")
    c.add_argument("--ocr-fix-numbers", action="store_true",
                   help="OCR ve sayı kontrolünü aç, adet sütunundaki belirli okuma hatalarını ek okumalarla düzelt")
    c.add_argument("--enhance-scans", action="store_true", help="OCR öncesinde hafif eğimi ve zayıf kontrastı düzelt")
    c.add_argument("--borderless-tables", action="store_true", help="hizalı sayısal sütunlardan çizgisiz veya yatay çizgili tablo çıkar")
    c.add_argument("--columns", action="store_true", help="metin sütunlarını soldan sağa, sütun içinde yukarıdan aşağı oku")
    c.add_argument("--export-tables", choices=["csv", "xlsx", "both"], help="tabloları CSV, Excel veya her iki biçimde yaz")
    c.add_argument("--advanced", action="store_true",
                   help="beş özelliği birlikte aç. Sayı düzeltmesi, devam tabloları ve sayfa işaretleri de etkinleşir")
    c.add_argument("--title", help="ön maddeye yazılacak başlık")
    c.set_defaults(fn=cmd_convert)
    v = sub.add_parser("verify", help="çıktıyı PDF metniyle karşılaştır")
    v.add_argument("md")
    v.add_argument("pdf")
    v.add_argument("--ignore", help="karşılaştırmada yok sayılacak karakterler")
    v.add_argument("--show", type=int, default=8, help="tür başına gösterilecek en büyük fark sayısı")
    v.set_defaults(fn=cmd_verify)
    for stream in (sys.stdout, sys.stderr):     # Windows konsolu ve yönlendirilmiş çıktı için
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
