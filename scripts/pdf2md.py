# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24"]
# ///
"""Metin katmanlı, tek sütunlu PDF'leri yapısal Markdown'a çevirir.

Alt komutlar:
  probe   girdi.pdf [...]                yapıyı raporlar, başlık eşlemesi önerir
  convert girdi.pdf cikti_klasoru [...]  Markdown üretir (+ rapor JSON'u)
  verify  cikti.md girdi.pdf             çıktıyı bağımsız bir metin çıkarımıyla karşılaştırır

Çalıştırma: uv run pdf2md.py <alt komut> ...
"""
import argparse, collections, json, os, re, shutil, statistics, subprocess, sys, unicodedata

import pymupdf

BOLD, ITAL = 16, 2
SYMBOL_FONTS = ("opensymbol", "symbol", "wingdings", "webdings", "zapfdingbats", "dingbats")
BULLET_CHARS = "•▪◦■●○‣⁃∙◆◇▸►✓➢❖"
LIGATURES = {0xFB00: "ff", 0xFB01: "fi", 0xFB02: "fl", 0xFB03: "ffi", 0xFB04: "ffl", 0xFB05: "st", 0xFB06: "st"}
OMISSION = re.compile(r"^[\[(]?\s*(…|\.{3,})\s*[\])]?$")   # tek başına duran atlama işareti
TOC_LINE = re.compile(r"(\.{4,}|…{2,}|(\. ){4,}|_{4,})\s*\d+\s*$")
PAGE_NO = re.compile(r"^(sayfa|page|s\.|p\.)?\s*[-–—]?\s*\d+\s*([/|]\s*\d+)?\s*[-–—]?$", re.I)
SENT_END = re.compile(r"[.:;!?…]['\"”’)\]]?$")
BAND = 0.12            # sayfanın üst ve alt kuşağı (üstbilgi/altbilgi aranır)


def is_pua(ch):
    return 0xE000 <= ord(ch) <= 0xF8FF


def size_key(size):
    return round(size * 2) / 2


def fmt_key(key):
    return f"{key[0]:g}{'b' if key[1] else ''}"


def parse_key(text):
    text = text.strip().lower()
    return (size_key(float(text.rstrip("b"))), text.endswith("b"))


def norm_title(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip().casefold()


def die(message):
    sys.exit("HATA: " + message)


# ---------------------------------------------------------------- satır çıkarma

def page_rows(page):
    """Sayfadaki parçaları görsel satırlara toplar.

    PyMuPDF, yazı tipi değişince ya da iki yana yaslı satırda boşluk genişleyince tek
    satırı birkaç parçaya böler. Parçalar taban çizgisine göre yeniden birleşir; üst ve
    alt simgeler (küçük punto, kaymış taban çizgisi) ait oldukları satıra katılır.
    """
    if page.rotation:
        page.remove_rotation()      # yalnız bellekte; koordinatlar görsel yöne çevrilir
    pieces, rotated = [], []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"]]
            if not spans:
                continue
            dx, dy = line.get("dir", (1, 0))
            if abs(dx - 1) > 0.05 or abs(dy) > 0.05:
                text = "".join(s["text"] for s in spans).strip()
                if text:
                    rotated.append(text)
                continue
            x0, y0, x1, y1 = line["bbox"]
            pieces.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "spans": spans,
                           "base": spans[0]["origin"][1], "size": max(s["size"] for s in spans)})
    pieces.sort(key=lambda p: (p["base"], p["x0"]))
    rows = []
    for p in pieces:
        home = None
        for row in reversed(rows[-6:]):
            big, small = max(row["size"], p["size"]), min(row["size"], p["size"])
            shift = abs(row["base"] - p["base"])
            if shift <= 0.3 * small:
                home = row
            elif small <= 0.8 * big and shift <= 0.6 * big \
                    and min(row["y1"], p["y1"]) - max(row["y0"], p["y0"]) > 0 \
                    and not (min(row["y1"], p["y1"]) - max(row["y0"], p["y0"])
                             < 0.8 * min(row["y1"] - row["y0"], p["y1"] - p["y0"])
                             and any(min(q["x1"], p["x1"]) - max(q["x0"], p["x0"]) > 2 for q in row["pieces"])):
                # Üst/alt simge satırının içinde durur. Satıra dikeyde yalnız kısmen değen ve
                # yatayda metnin üstüne binen parça ayrı bir satırdır (ör. sayfa sonunda kesilmiş
                # satırdan artan dipnot işareti ile hemen altındaki altbilgi).
                home = row
            if home:
                break
        if home is None:
            rows.append({"y0": p["y0"], "y1": p["y1"], "base": p["base"], "size": p["size"], "pieces": [p]})
        else:
            home["pieces"].append(p)
            if p["size"] > home["size"]:
                home.update(base=p["base"], size=p["size"], y0=p["y0"], y1=p["y1"])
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
    return rows, rotated, multicol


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


def build_line(row, pageno, page_h):
    spans, x1, bullet, text_x0 = [], None, False, None
    for p in sorted(row["pieces"], key=lambda p: p["x0"]):
        kept = []
        for s in p["spans"]:
            text = s["text"].translate(LIGATURES)
            symbol = any(f in s["font"].lower() for f in SYMBOL_FONTS)
            if symbol and not spans and not kept and len(text.strip()) <= 2:
                bullet = bullet or bool(text.strip())      # satır başındaki simge = madde imi
                continue
            if text:
                kept.append({"text": text, "size": s["size"], "bold": bool(s["flags"] & BOLD),
                             "ital": bool(s["flags"] & ITAL)})
        if not kept:
            continue
        if spans and p["x0"] - x1 > 1.2 and not spans[-1]["text"].endswith(" ") \
                and not kept[0]["text"].startswith(" "):
            spans.append({**spans[-1], "text": " "})
        if text_x0 is None:
            text_x0 = p["x0"]
        spans += kept
        x1 = p["x1"]
    text = "".join(s["text"] for s in spans)
    stripped = text.lstrip()
    if stripped and (stripped[0] in BULLET_CHARS or is_pua(stripped[0])) \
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
    text = "".join(s["text"] for s in spans)
    visible = [s for s in spans if s["text"].strip()]
    line = {"page": pageno, "y0": row["y0"], "y1": row["y1"], "base": row["base"], "bullet": bullet,
            "spans": spans, "text": text.strip(), "soft": soft,
            "ends_space": text.endswith((" ", " ")) and not soft,
            "rel_y": ((row["y0"] + row["y1"]) / 2) / page_h if page_h else 0.5}
    if visible:
        sizes = collections.Counter()
        for s in visible:
            sizes[size_key(s["size"])] += len(s["text"].strip())
        line["size"] = sizes.most_common(1)[0][0]
        line["allbold"] = all(s["bold"] for s in visible)
        line["x0"], line["x1"] = text_x0, x1
    return line


def extract(doc, first, last):
    pages, rotated, multicol, imageonly = [], [], [], []
    for pn in range(first - 1, last):
        page = doc[pn]
        rows, rot, mc = page_rows(page)
        lines = [build_line(r, pn + 1, page.rect.height) for r in rows]
        pages.append(lines)
        rotated += [(pn + 1, t) for t in rot]
        if mc:
            multicol.append(pn + 1)
        if sum(len(ln["text"]) for ln in lines) < 5 and not rot and page.get_images():
            imageonly.append(pn + 1)
    return pages, rotated, multicol, imageonly


# ---------------------------------------------------------------- üst/altbilgi, içindekiler

def furniture_key(text):
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", text)).strip()


def edge_blocks(lines, leading, body_size):
    """Sayfanın üst ve alt kuşağında, gövdeden boşlukla ayrılmış satır öbekleri."""
    rows = [ln for ln in lines if ln["text"]]
    need = 0.6 * leading if leading else 6
    out = []
    for seq, in_band in ((rows, lambda ln: ln["rel_y"] < BAND), (rows[::-1], lambda ln: ln["rel_y"] > 1 - BAND)):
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


def find_furniture(pages, body, leading, keep_rx):
    """Yinelenen üstbilgi/altbilgi satırları. Dönen: (atılacak satır kimlikleri, şüpheliler)."""
    npages = len(pages)
    seen = collections.defaultdict(list)
    for lines in pages:
        for ln in edge_blocks(lines, leading, body[0]):
            if len(ln["text"]) < 200 and not any(rx.search(ln["text"]) for rx in keep_rx):
                seen[furniture_key(ln["text"])].append(ln)
    drop, suspects = set(), collections.Counter()
    if npages < 3:
        for lines_ in seen.values():
            for ln in lines_:
                if PAGE_NO.match(ln["text"]):
                    drop.add(id(ln))
        return drop, suspects
    need = max(3, 0.3 * npages)
    for key, lns in seen.items():
        if len({ln["page"] for ln in lns}) < need:
            if len({ln["page"] for ln in lns}) >= max(3, 0.15 * npages):
                suspects[key] = len(lns)
            continue
        # Sayfa başına düşen numaralı başlıklar ("KARAR 7") üstbilgiye benzer: başlık stilinde,
        # üstte ve rakamı değişen satırlar atılmaz; şüpheli olarak gösterilir.
        heading_like = [ln for ln in lns if ln["size"] > body[0] + 0.4 or (ln["allbold"] and not body[1])]
        varies = len({ln["text"] for ln in lns}) > 1
        if varies and len(heading_like) > len(lns) / 2 and lns[0]["rel_y"] < 0.5 \
                and not all(PAGE_NO.match(ln["text"]) for ln in lns):
            suspects[key] = len(lns)
            continue
        drop |= {id(ln) for ln in lns}
    return drop, suspects


def find_toc_lines(pages):
    """İçindekiler satırları: noktalı satır yoğun sayfalarda. Sayfanın çoğu içindekilerse tümü."""
    drop = set()
    for lines in pages:
        rows = [ln for ln in lines if ln["text"]]
        hits = [ln for ln in rows if TOC_LINE.search(ln["text"])]
        if len(hits) < 5:
            continue
        drop |= {id(ln) for ln in (rows if len(hits) >= 0.5 * len(rows) else hits)}
    return drop


# ---------------------------------------------------------------- yapı çıkarımı

def body_key_of(lines):
    chars = collections.Counter()
    for ln in lines:
        if ln["text"]:
            chars[(ln["size"], ln["allbold"])] += len(ln["text"])
    return chars.most_common(1)[0][0] if chars else (11.0, False)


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
    votes = collections.defaultdict(collections.Counter)
    for level, title, page in toc:
        want = norm_title(title)
        for ln in by_page.get(page, []):
            have = norm_title(ln["text"])
            if have and (have == want or (len(have) > 8 and want.startswith(have))):
                votes[(ln["size"], ln["allbold"])][level] += 1
                break
    anchored = {k: c.most_common(1)[0][0] for k, c in votes.items() if k in stats}
    mapping, last, free = {}, 0, 0
    for key in sorted(stats, key=lambda k: (-k[0], not k[1])):
        if key in anchored:
            last, free = anchored[key], 0
            mapping[key] = last
        else:
            free += 1
            mapping[key] = min(6, last + free)
    for key, level in overrides.items():
        mapping[key] = level
        stats.setdefault(key, {"n": 0, "sample": ""})
    return mapping, stats, anchored


def rough_leading(pages):
    gaps = []
    for lines in pages[:400]:
        rows = [ln for ln in lines if ln["text"]]
        gaps += [b["base"] - a["base"] for a, b in zip(rows, rows[1:]) if 0 < b["base"] - a["base"] < 40]
    return statistics.median(gaps) if gaps else 0


def geometry(lines, body):
    body_lines = [ln for ln in lines if ln["text"] and (ln["size"], ln["allbold"]) == body]
    if not body_lines:
        return {"left": 0, "right": 0, "width": 1, "leading": 0, "space_ratio": 0, "full_ratio": 0}
    x1s = sorted(ln["x1"] for ln in body_lines)
    right = x1s[min(len(x1s) - 1, int(0.97 * len(x1s)))]
    left = collections.Counter(round(ln["x0"]) for ln in body_lines).most_common(1)[0][0]
    width = max(1.0, right - left)
    gaps = [b["base"] - a["base"] for a, b in zip(body_lines, body_lines[1:])
            if a["page"] == b["page"] and 0 < b["base"] - a["base"] < 4 * a["size"]]
    return {"left": left, "right": right, "width": width,
            "leading": statistics.median(gaps) if gaps else 0,
            "space_ratio": sum(ln["ends_space"] for ln in body_lines) / len(body_lines),
            # iki yana yaslı metinde satır uçları sağ kenarda dar bir bantta toplanır
            "full_ratio": sum(ln["x1"] >= right - 0.012 * width for ln in body_lines) / len(body_lines)}


def pick_para_mode(geo):
    if geo["space_ratio"] > 0.5:
        return "space"
    if geo["full_ratio"] > 0.55:
        return "margin"
    return "gap"


def rtl_ratio(lines):
    total = rtl = 0
    for ln in lines[:20000]:
        for ch in ln["text"]:
            if ch.isalpha():
                total += 1
                o = ord(ch)
                rtl += 0x0590 <= o <= 0x08FF or 0xFB1D <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF
    return rtl / total if total else 0


# ---------------------------------------------------------------- blok kurma

def escape_md(text):
    text = text.replace("\\", "\\\\").replace("*", r"\*").replace("<", r"\<").replace("`", r"\`")
    text = text.replace("[", r"\[")
    return re.sub(r"(?<![^\W_])_|_(?![^\W_])", r"\\_", text)     # sözcük içi '_' vurgu açmaz


def render(spans, base_bold, raw):
    merged = []
    for s in spans:
        style = (s["bold"] and not base_bold, s["ital"])
        if merged and merged[-1][1] == style:
            merged[-1][0] += s["text"]
        else:
            merged.append([s["text"], style])
    out = ""
    for text, (bold, ital) in merged:
        mark = "" if raw else ("**" if bold else "") + ("*" if ital else "")
        if not mark:
            out += text if raw else escape_md(text)
            continue
        # CommonMark vurgusu harf/rakamla başlayıp bitmeli: baştaki ve sondaki noktalama dışarıda kalır
        m = re.match(r"^([\W_]*)(.*?)([\W_]*)$", text, re.S)
        lead, core, trail = m.group(1), m.group(2), m.group(3)
        out += escape_md(lead) + (f"{mark}{escape_md(core)}{mark[::-1]}" if core else "") + escape_md(trail)
    return re.sub(r"[ \t ]+", " ", out).strip()


def protect_start(text):
    text = re.sub(r"^(\d+)([.)])(?=\s|$)", r"\1\\\2", text)
    text = re.sub(r"^([-+])(?=\s|$)", r"\\\1", text)
    text = re.sub(r"^(#{1,6})(?=\s|$)", r"\\\1", text)
    return re.sub(r"^>", r"\\>", text)


def build_blocks(lines, hmap, body, geo, mode, opts):
    blocks, cur = [], None
    right, width = geo["right"], geo["width"]

    def flush():
        nonlocal cur
        if cur:
            if cur["level"] and sum(len(s["text"]) for s in cur["spans"]) > 250:
                cur["level"], cur["demoted"] = 0, True
            base_bold = bool(cur["level"]) or cur.get("demoted") or body[1]
            text = render(cur["spans"], base_bold, opts["raw"])
            if cur.get("demoted") and not opts["raw"] and text:
                text = f"**{text}**"
            if text:
                if cur["level"]:
                    if opts["strip_colon"]:
                        text = text.rstrip(":").rstrip()
                    if not opts["raw"]:     # sondaki '#' başlık kapanışı sayılmasın
                        text = re.sub(r"(^|\s)(#+)$", r"\1\\\2", text)
                elif not opts["raw"]:
                    text = protect_start(text)
                blocks.append({"level": cur["level"], "li": cur["li"], "text": text, "page": cur["page"]})
        cur = None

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
            # Boşlukla bitmeyen dolu satır yalnız tire/eğik çizgiden bölünmüşse sürer;
            # aksi hâlde sağ kenara denk gelmiş bir paragraf sonudur.
            return prev["ends_space"] or (full and prev["text"][-1] in "-–/")
        indent = ln["x0"] > prev["x0"] + 6
        if mode == "margin":
            return full and not indent
        short = prev["x1"] < right - 0.2 * width
        return not indent and not (short and SENT_END.search(prev["text"]))

    prev = None
    for ln in lines:
        if not ln["text"]:
            flush()
            prev = None
            continue
        level = hmap.get((ln["size"], ln["allbold"]), 0)
        if len(ln["text"]) > 200:
            level = 0
        dy = ln["base"] - prev["base"] if prev and prev["page"] == ln["page"] else None
        # büyük puntolu satırların aralığı da büyüktür: eşik satırın puntosuyla ölçeklenir
        scale = max(1.0, ln["size"] / body[0]) if body[0] else 1.0
        big_gap = dy is not None and geo["leading"] and dy > 1.25 * geo["leading"] * scale
        omission = bool(OMISSION.match(ln["text"]))
        in_body = cur is not None and cur["level"] == 0 and prev is not None and not big_gap \
            and not ln["bullet"] and not omission and not cur.get("omission")
        if level and in_body and continues(prev, ln) \
                and (abs(ln["size"] - body[0]) <= 0.4 or prev["page"] == ln["page"]):
            # Paragrafı sürdüren başlık stilindeki satır başlık değildir. Sayfa başındaki büyük
            # puntolu satır bunun dışındadır: önceki sayfanın dolu biten son satırını sürdürüyor
            # gibi görünür ama başlıktır.
            level = 0
        new = cur is None or ln["bullet"] or level != cur["level"] or big_gap or omission \
            or cur.get("omission")
        if not new and level == 0:
            new = not continues(prev, ln)
        elif not new and level:
            # Sonraki satırın ilk sözcüğü önceki satıra sığıyorduysa satır bilerek kırılmıştır:
            # ardışık iki ayrı başlık. Sığmıyorduysa tek başlık satır sonunda sarılmıştır.
            word = ln["text"].split()[0]
            char_w = (ln["x1"] - ln["x0"]) / max(1, len(ln["text"]))
            new = not prev["soft"] and not prev["ends_space"] \
                and prev["x1"] - prev["x0"] < 0.6 * width \
                and prev["x1"] + char_w * (len(word) + 1) < right - 0.02 * width
        if new:
            flush()
            cur = {"level": level, "li": ln["bullet"] and not level, "spans": [], "page": ln["page"],
                   "omission": omission, "x0": ln["x0"]}
        else:
            last = cur["spans"][-1]["text"]
            if prev["soft"]:
                pass                          # yumuşak tire: sözcük boşluksuz birleşir
            elif level == 0 and re.search(r"\w-$", last):
                # sözcük içi tireden bölünmüş satır boşluksuz birleşir ("B-" + "Blok")
                if opts["dehyphenate"] and ln["text"][:1].islower():
                    cur["spans"][-1]["text"] = last[:-1]
            elif not last.endswith((" ", " ")):
                cur["spans"].append({**cur["spans"][-1], "text": " "})
        cur["spans"] += [dict(s) for s in ln["spans"]]
        prev = ln
    flush()
    return blocks


# ---------------------------------------------------------------- yazma

def slugify(text, limit=60):
    text = text.replace("ı", "i").replace("İ", "I")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-") or "bolum"


def block_md(b):
    if b["level"]:
        return "#" * b["level"] + " " + b["text"]
    return ("- " if b["li"] else "") + b["text"]


def join_blocks(blocks, page_markers):
    parts, page, prev_li = [], None, False
    for b in blocks:
        if page_markers and b["page"] != page:
            parts.append(("\n\n" if parts else "") + f"<!-- s. {b['page']} -->")
            prev_li = False
        page = b["page"]
        sep = "" if not parts else ("\n" if b["li"] and prev_li else "\n\n")
        parts.append(sep + block_md(b))
        prev_li = b["li"]
    return "".join(parts) + "\n"


SPLIT_NAME = re.compile(r"^\d\d(-\d\d)*-.*\.md$")


def write_split(blocks, split_level, outdir, title, source, page_markers):
    parts_dir = os.path.join(outdir, "bolumler")
    os.makedirs(parts_dir, exist_ok=True)
    for old in os.listdir(parts_dir):          # önceki koşunun bölüm dosyaları karışmasın
        if SPLIT_NAME.match(old):
            os.remove(os.path.join(parts_dir, old))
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
            name = "-".join(f"{counters[l]:02d}" for l in range(1, split_level + 1)) + "-" + slugify(b["text"])
            chunks.append({"name": name, "title": b["text"], "level": b["level"], "blocks": parents + [b],
                           "head": b})
        elif not chunks:
            chunks.append({"name": "00-giris", "title": "Giriş", "level": 1, "blocks": [b]})
        else:
            chunks[-1]["blocks"].append(b)
    index, listed = [f"# {title}", "", f"Kaynak: `{source}`", ""], set()
    for c in chunks:
        with open(os.path.join(parts_dir, c["name"] + ".md"), "w", encoding="utf-8") as f:
            f.write(join_blocks(c["blocks"], page_markers))
        for b in c["blocks"]:       # kendi dosyası olmayan üst başlık: bağlantısız satır
            if b["level"] and b["level"] < c["level"] and id(b) not in listed:
                listed.add(id(b))
                index.append(f"{'  ' * (b['level'] - 1)}- {b['text']}")
        listed.add(id(c.get("head")))
        sub = sum(1 for b in c["blocks"] if b["level"] > split_level)
        note = f" — {sub} alt başlık" if sub else ""
        index.append(f"{'  ' * (c['level'] - 1)}- [{c['title']}](bolumler/{c['name']}.md){note}")
    with open(os.path.join(outdir, "00-icindekiler.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(index) + "\n")
    return len(chunks)


# ---------------------------------------------------------------- ortak hazırlık

def open_pdf(path):
    if not os.path.isfile(path):
        die(f"dosya bulunamadı: {path}")
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        die(f"PDF açılamadı: {exc}")
    if doc.needs_pass:
        die("PDF parola korumalı; önce parolasız bir kopya gerekir.")
    return doc


def compile_all(patterns, option):
    out = []
    for p in patterns or []:
        try:
            out.append(re.compile(p))
        except re.error as exc:
            die(f"{option} deseni geçersiz ({p!r}): {exc}")
    return out


def prepare(args):
    doc = open_pdf(args.pdf)
    npages = len(doc)
    first, last = args.start_page or 1, args.end_page or npages
    if not 1 <= first <= last <= npages:
        die(f"sayfa aralığı geçersiz: {first}–{last} (belge {npages} sayfa)")
    overrides = {}
    for item in filter(None, (args.headings or "").split(",")):
        if not re.match(r"^\s*\d+(\.\d+)?b?\s*=\s*[0-6]\s*$", item, re.I):
            die(f'--headings ögesi "stil=düzey" biçiminde olmalı (ör. 16b=1, düzey 0–6): {item!r}')
        k, v = item.split("=")
        overrides[parse_key(k)] = int(v)
    keep_rx, drop_rx = compile_all(args.keep, "--keep"), compile_all(args.drop, "--drop")
    pages, rotated, multicol, imageonly = extract(doc, first, last)
    every = [ln for lines in pages for ln in lines]
    body = body_key_of(every)
    furn, suspects = find_furniture(pages, body, rough_leading(pages), keep_rx)
    toc_lines = set() if args.keep_toc else find_toc_lines(pages)
    dropped, kept = [], []
    for ln in every:
        if not ln["text"]:
            kept.append(ln)
            continue
        kind = None
        if any(rx.search(ln["text"]) for rx in keep_rx):
            kind = None
        elif any(rx.search(ln["text"]) for rx in drop_rx):
            kind = "drop"
        elif id(ln) in furn:
            kind = "kenar"
        elif id(ln) in toc_lines:
            kind = "icindekiler"
        if kind:
            dropped.append({"p": ln["page"], "t": ln["text"], "k": kind, "top": ln["rel_y"] < 0.5})
        else:
            kept.append(ln)
    dropped += [{"p": p, "t": t, "k": "dondurulmus", "top": True} for p, t in rotated]
    body = body_key_of(kept)
    toc = [t for t in doc.get_toc() if first <= t[2] <= last]
    hmap, stats, anchored = heading_map(kept, toc, body, overrides)
    return {"doc": doc, "npages": npages, "first": first, "last": last, "lines": kept, "dropped": dropped,
            "suspects": suspects, "multicol": multicol, "imageonly": imageonly, "body": body, "toc": toc,
            "hmap": {k: v for k, v in hmap.items() if v > 0}, "allmap": hmap, "stats": stats,
            "anchored": anchored, "geo": geometry(kept, body)}


def page_list(pages, limit=12):
    pages = sorted(pages)
    return ", ".join(map(str, pages[:limit])) + (f" … (+{len(pages) - limit})" if len(pages) > limit else "")


def dropped_summary(dropped, kinds, limit=6):
    c = collections.Counter(furniture_key(d["t"]) for d in dropped if d["k"] in kinds)
    return "; ".join(f"{k!r}×{n}" for k, n in c.most_common(limit)) + (" …" if len(c) > limit else "")


# ---------------------------------------------------------------- probe

def cmd_probe(args):
    st = prepare(args)
    doc, lines, geo, span = st["doc"], st["lines"], st["geo"], st["last"] - st["first"] + 1
    meta = doc.metadata or {}
    chars = collections.Counter()
    for ln in lines:
        chars[ln["page"]] += len(ln["text"])
    step = max(1, span // 15)
    sample = list(range(st["first"] - 1, st["last"], step))[:15]
    images = sum(len(doc[p].get_images()) for p in sample)
    tables = 0
    for p in sample:
        try:
            tables += len(doc[p].find_tables().tables)
        except Exception:
            pass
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
        print("Üst/altbilgi (şüpheli, ATILMADI): " + "; ".join(f"{k!r}×{n}" for k, n in st["suspects"].most_common(6)))
    print(f"Gövde stili  : {fmt_key(st['body'])}")
    print("Başlık adayları (stil → düzey | satır sayısı | ilk örnek):")
    for key in sorted(st["stats"], key=lambda k: (-k[0], not k[1])):
        mark = " [yer imi]" if key in st["anchored"] else ""
        print(f"  {fmt_key(key):>7} → {st['allmap'].get(key, 0)}{mark} | {st['stats'][key]['n']:>6} | {st['stats'][key]['sample']}")
    print(f"Paragraf     : satır sonu boşluk %{100 * geo['space_ratio']:.0f}, sağ kenara dayanan %{100 * geo['full_ratio']:.0f} "
          f"→ kip: {pick_para_mode(geo)}")
    print(f"Örneklem ({len(sample)} sayfa): {images} görsel, {tables} tablo")
    warns, blocking = [], False
    io, mc = st["imageonly"], st["multicol"]
    if not any(chars.values()) and not io:
        warns.append("BOŞ: belgede metin yok")
        blocking = True
    elif len(io) > 0.5 * span:
        warns.append("TARANMIŞ: metin katmanı yok")
        blocking = True
    elif io:
        warns.append(f"KISMEN TARANMIŞ: s. {page_list(io)} yalnız görsel; bu sayfaların metni aktarılmaz")
        blocking = blocking or len(io) > 0.1 * span
    if len(mc) > 0.2 * span:
        warns.append(f"ÇOK SÜTUN: {len(mc)}/{span} sayfada yan yana metin blokları (sütun ya da tablo)")
        blocking = True
    elif mc:
        warns.append(f"s. {page_list(mc)} yan yana metin blokları içeriyor (tablo ya da sütun); bu sayfaları gözle denetle")
    if tables > len(sample) * 0.3:
        warns.append("TABLO: tablo yoğun belge")
        blocking = True
    if rtl_ratio(lines) > 0.1:
        warns.append("SAĞDAN SOLA YAZI: bu betik desteklemez")
        blocking = True
    if rot:
        warns.append(f"döndürülmüş metin {len(rot)} satır (filigran olabilir), aktarılmaz: "
                     + "; ".join(f"{k!r}×{n}" for k, n in collections.Counter(d['t'][:30] for d in rot).most_common(3)))
    if images > len(sample):
        warns.append("görsel yoğun: görseller aktarılmaz")
    if len(st["stats"]) > 6:
        warns.append("çok sayıda başlık stili: --headings ile eşlemeyi daralt")
    print("Uyarılar     : " + ("; ".join(warns) if warns else "yok"))
    print("Sonuç        : " + ("UYGUN DEĞİL — SKILL.md 2. adımdaki yola geç" if blocking else "UYGUN"))


# ---------------------------------------------------------------- convert

def cmd_convert(args):
    st = prepare(args)
    geo = st["geo"]
    mode = pick_para_mode(geo) if args.para_mode == "auto" else args.para_mode
    opts = {"raw": args.raw_text, "strip_colon": args.strip_colon, "dehyphenate": args.dehyphenate}
    blocks = build_blocks(st["lines"], st["hmap"], st["body"], geo, mode, opts)
    if not blocks:
        die("metin bulunamadı: PDF taranmış olabilir (probe ile kontrol et).")
    os.makedirs(args.outdir, exist_ok=True)
    base = os.path.splitext(os.path.basename(args.pdf))[0]
    title = " ".join((args.title or (st["doc"].metadata or {}).get("title") or base).split())
    front = (f"---\ntitle: {json.dumps(title, ensure_ascii=False)}\n"
             f"kaynak: {json.dumps(os.path.basename(args.pdf), ensure_ascii=False)}\nsayfa: {st['npages']}\n---\n\n")
    md_path = os.path.join(args.outdir, base + ".md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(front + join_blocks(blocks, args.page_markers))
    levels = collections.Counter(b["level"] for b in blocks)
    nfiles = 0
    if args.split_level:
        nfiles = write_split(blocks, args.split_level, args.outdir, title, os.path.basename(args.pdf), args.page_markers)
    drops = st["dropped"]
    report = {"pdf": os.path.abspath(args.pdf), "md": os.path.abspath(md_path), "first_page": st["first"],
              "last_page": st["last"], "body_style": fmt_key(st["body"]),
              "heading_map": {fmt_key(k): v for k, v in st["hmap"].items()}, "para_mode": mode,
              "raw_text": args.raw_text, "ignore_chars": ":" if args.strip_colon else "",
              "dehyphenate": args.dehyphenate, "image_only_pages": st["imageonly"],
              "multicolumn_pages": st["multicol"],
              "counts": {"headings": {str(k): v for k, v in sorted(levels.items()) if k},
                         "paragraphs": levels[0], "list_items": sum(b["li"] for b in blocks),
                         "bookmarks": len(st["toc"])},
              "block_kinds": "".join("h" if b["level"] else "l" if b["li"] else "p" for b in blocks),
              "dropped": drops}
    with open(os.path.join(args.outdir, base + ".rapor.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)
    size = os.path.getsize(md_path)
    by_kind = collections.Counter(d["k"] for d in drops)
    print(f"Yazıldı      : {md_path} ({size / 1e6:.1f} MB)")
    print(f"Sayfa aralığı: {st['first']}–{st['last']}")
    print("Başlıklar    : " + (", ".join(f"h{k}: {v}" for k, v in sorted(levels.items()) if k) or "yok")
          + f" | paragraf: {levels[0]} | liste maddesi: {report['counts']['list_items']}"
          + f" | aralıktaki yer imi: {len(st['toc'])}")
    print(f"Başlık eşlemi: {report['heading_map']} | paragraf kipi: {mode}")
    print(f"Atılan satır : üst/altbilgi {by_kind['kenar']}, --drop {by_kind['drop']}, içindekiler {by_kind['icindekiler']}, "
          f"döndürülmüş {by_kind['dondurulmus']}")
    for kinds, label in ((("kenar",), "üst/altbilgi"), (("drop",), "--drop")):
        if any(d["k"] in kinds for d in drops):
            print(f"  {label}: {dropped_summary(drops, kinds)}")
    if st["imageonly"]:
        print(f"UYARI        : s. {page_list(st['imageonly'])} yalnız görsel; metinleri aktarılmadı (OCR gerekir)")
    if st["multicol"]:
        print(f"UYARI        : s. {page_list(st['multicol'])} yan yana metin blokları içeriyor; okuma sırası bozulmuş olabilir")
    if nfiles:
        print(f"Bölünmüş     : {nfiles} dosya → {os.path.join(args.outdir, 'bolumler')}")
    elif size > 2e6:
        print("Not          : dosya 2 MB'ı aşıyor; --split-level ile bölümlere ayırmayı düşün")


# ---------------------------------------------------------------- verify

def clean(text, ignore=""):
    text = unicodedata.normalize("NFKC", text.translate(LIGATURES)).replace("\xad", "")
    drop = set(BULLET_CHARS) | set(ignore)
    return "".join(ch for ch in text if not ch.isspace() and ch not in drop and not is_pua(ch)
                   and unicodedata.category(ch) != "Cf")


def md_plain(md, raw, foreign, kinds=""):
    if md.startswith("---\n") and "\n---\n" in md:
        md = md.split("\n---\n", 1)[1]
    md = re.sub(r"<!-- s\. \d+ -->", "", md)
    if raw and kinds:
        # Ham metinde kaçış yoktur: "# " ya da "- " ile başlayan gövde paragrafı başlıktan ve
        # liste maddesinden ayırt edilemez. Önekler rapordaki blok türlerine göre soyulur.
        lines = [ln for ln in md.split("\n") if ln.strip()]
        if len(lines) == len(kinds):
            cut = {"h": r"^#{1,6} ", "l": r"^- "}
            return "\n".join(re.sub(cut[k], "", ln) if k in cut else ln for ln, k in zip(lines, kinds))
    md = re.sub(r"(?m)^#{1,6} ", "", md)
    md = re.sub(r"(?m)^- ", "", md)
    if raw:
        return md
    if foreign:                         # başka bir aracın Markdown'u: tablo ve '_' vurgusu da soyulur
        md = re.sub(r"(?m)^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$", "", md)
        md = re.sub(r"""(?i)</?(?:sup|sub|br|u|b|i|em|strong|span|mark)(?:\s+[\w:-]+(?:=(?:"[^"\n]*"|'[^'\n]*'|[^\s<>]+))?)*\s*/?>""",
                    " ", md).replace("|", " ")
        md = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", md)
        md = re.sub(r"(?<![^\W_])_+|_+(?![^\W_])", "", md)
    # Yabancı Markdown '*' karakterini kaçışsız bırakır: yalnız metne bitişik olan vurgu işaretidir.
    md = re.sub(r"(?<!\\)(?<!\s)\*+|(?<!\\)\*+(?!\s)" if foreign else r"(?<!\\)\*+", "", md)
    return re.sub(r"\\([\\*<`.)\-+#>_\[])", r"\1", md)


def reference_pages(pdf, first, last, layout):
    """Sayfa sayfa başvuru metni: [(sayfa no, metin)]."""
    if shutil.which("pdftotext"):
        cmd = ["pdftotext", "-enc", "UTF-8", "-f", str(first), "-l", str(last)] \
            + ([] if layout else ["-raw"]) + [pdf, "-"]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            die(f"pdftotext başarısız: {res.stderr.strip()[:200]}")
        texts = res.stdout.split("\f")
        engine = "pdftotext" + ("" if layout else " -raw")
    else:
        doc = pymupdf.open(pdf)
        texts = [doc[p - 1].get_text("text", sort=layout) for p in range(first, last + 1)]
        engine = "pymupdf (pdftotext yok; daha az bağımsız)"
    texts = (texts + [""] * (last - first + 1))[:last - first + 1]
    return list(zip(range(first, last + 1), texts)), engine


def compare(pages, dropped_by_page, b, ignore, dehyph):
    parts, removed, unfound = [], collections.Counter(), []
    for pno, text in pages:
        s = clean(text, ignore)
        for d in dropped_by_page.get(pno, []):
            t = clean(d["t"], ignore)
            if not t:
                continue
            pos = s.find(t) if d["top"] else s.rfind(t)
            if pos < 0:
                unfound.append(d)
            else:
                s = s[:pos] + s[pos + len(t):]
                removed[d["k"]] += len(t)
        parts.append(s)
    a = "".join(parts)
    i = j = 0
    missing, extra, subs, joined = [], [], 0, 0
    step, probe_len, window = 100000, 24, 6000
    while i < len(a) and j < len(b):
        if a[i:i + step] == b[j:j + step]:
            i, j = i + step, j + step
            continue
        k = 0
        while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
            k += 1
        i, j = i + k, j + k
        if i >= len(a) or j >= len(b):
            break
        if dehyph and a[i] == "-" and a[i + 1:i + 9] == b[j:j + 8]:
            i, joined = i + 1, joined + 1
            continue
        pos = a.find(b[j:j + probe_len], i, i + window)
        if pos > i:
            missing.append((a[i:pos], b[max(0, j - 30):j]))
            i = pos
            continue
        pos = b.find(a[i:i + probe_len], j, j + window)
        if pos > j:
            extra.append((b[j:pos], a[max(0, i - 30):i]))
            j = pos
            continue
        subs, i, j = subs + 1, i + 1, j + 1
    if a[i:]:
        missing.append((a[i:], "(son)"))
    if b[j:]:
        extra.append((b[j:], "(son)"))
    moved = sum(len(m[0]) for m in missing if len(m[0]) > 20 and any(m[0] == e[0] for e in extra))
    total = sum(len(m[0]) for m in missing) + sum(len(e[0]) for e in extra) + subs
    return {"a": len(a), "missing": missing, "extra": extra, "subs": subs, "joined": joined,
            "removed": removed, "unfound": unfound, "total": total, "moved": moved}


def cmd_verify(args):
    if not os.path.isfile(args.md):
        die(f"dosya bulunamadı: {args.md}")
    with open(args.md, encoding="utf-8") as f:
        md = f.read()
    doc = open_pdf(args.pdf)
    report_path = os.path.splitext(args.md)[0] + ".rapor.json"
    foreign = not os.path.exists(report_path)
    report = {}
    if not foreign:
        with open(report_path, encoding="utf-8") as f:
            report = json.load(f)
    if foreign:
        print(f"Not: {os.path.basename(report_path)} yok; dosya bu betiğin ana çıktısı değil. Tüm PDF ile "
              "karşılaştırılıyor, üst/altbilgiler fark olarak görünür.", file=sys.stderr)
    first, last = report.get("first_page", 1), report.get("last_page", len(doc))
    ignore = (args.ignore or "") + report.get("ignore_chars", "")
    dropped = report.get("dropped", [])
    by_page = collections.defaultdict(list)
    for d in dropped:
        by_page[d["p"]].append(d)
    b = clean(md_plain(md, report.get("raw_text", False), foreign, report.get("block_kinds", "")), ignore)
    best = None
    for layout in (False, True):        # içerik akışı sırası, sonra okuma sırası; iyi olan geçerli
        pages, engine = reference_pages(args.pdf, first, last, layout)
        res = compare(pages, by_page, b, ignore, report.get("dehyphenate", False))
        res["engine"] = engine
        if best is None or res["total"] < best["total"]:
            best = res
        if best["total"] == 0:
            break
    r = best
    if r["a"] == 0:
        die("başvuru metni boş: PDF'te metin katmanı yok ya da okunamadı; karşılaştırma yapılamadı.")
    miss_chars, extra_chars = sum(len(m[0]) for m in r["missing"]), sum(len(e[0]) for e in r["extra"])
    kinds = {"kenar": "üst/altbilgi", "drop": "--drop", "icindekiler": "içindekiler", "dondurulmus": "döndürülmüş"}
    counts = collections.Counter(d["k"] for d in dropped)
    print(f"Karşılaştırma motoru: {r['engine']} | sayfa {first}–{last}")
    print(f"Karakter (boşluksuz) : PDF {r['a']} | MD {len(b)}")
    if dropped:
        print("Bilerek atılan, karşılaştırma dışı: " + ", ".join(
            f"{kinds[k]} {counts[k]} satır / {r['removed'][k]} karakter" for k in kinds if counts[k]))
        for k in ("kenar", "drop"):
            if counts[k]:
                print(f"  {kinds[k]}: {dropped_summary(dropped, (k,))}")
    if r["unfound"]:
        print(f"  ({len(r['unfound'])} atılan satır başvuru metninde bulunamadı)")
    if report.get("image_only_pages"):
        print(f"Yalnız görsel sayfalar (metinleri iki tarafta da yok): s. {page_list(report['image_only_pages'])}")
    print(f"PDF'te olup MD'de olmayan : {len(r['missing'])} yer, {miss_chars} karakter")
    print(f"MD'de olup PDF'te olmayan : {len(r['extra'])} yer, {extra_chars} karakter")
    print(f"Tek karakter farkı        : {r['subs']}" + (f" | birleştirilen heceleme tiresi: {r['joined']}" if r["joined"] else ""))
    # Aynı metin hem EKSİK hem FAZLA ise yitmemiş, yer değiştirmiştir (ör. başka yazı tipiyle
    # basılmış ₺ simgesini başvuru metni satır sonuna atar, Markdown görsel sırada tutar).
    for label, items, other in (("EKSİK", r["missing"], r["extra"]), ("FAZLA", r["extra"], r["missing"])):
        twins = collections.Counter(t for t, _ in other)
        for text, ctx in sorted(items, key=lambda t: -len(t[0]))[:args.show]:
            print(f"  {label} [{len(text)}] …{ctx[-30:]}▶{text[:90]}{'…' if len(text) > 90 else ''}"
                  + (" (yer değiştirmiş)" if twins[text] else ""))
    ratio = r["total"] / max(1, r["a"])
    if r["total"] == 0:
        verdict = "TAM EŞLEŞME"
    elif r["moved"] and r["moved"] * 2 >= r["total"] * 0.9:
        verdict = "SIRA FARKI (aynı metin, farklı sırada: çok sütun ya da başvuru sırası; gözle denetle)"
    elif ratio < 0.001 or r["total"] <= 10:
        verdict = "KABUL EDİLEBİLİR (her farkı oku ve açıkla)"
    else:
        verdict = "BAŞARISIZ"
    print(f"Sonuç: {verdict} — fark oranı %{100 * ratio:.4f}")
    print("Not: bu denetim metnin eksiksizliğini ölçer; paragraf sınırlarını, başlık düzeylerini, sözcük arası "
          "boşlukları ve bilerek atılan satırların doğru seçilip seçilmediğini ölçmez.")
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
