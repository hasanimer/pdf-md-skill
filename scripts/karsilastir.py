"""Üretilen Markdown'un, PDF'ten bağımsız çıkarılmış başvuru metniyle karakter karakter karşılaştırılması."""
import bisect, collections, difflib, itertools, re, unicodedata

BULLET_CHARS = "•▪◦■●○‣⁃∙◆◇▸►➢❖"
LIGATURES = {0xFB00: "ff", 0xFB01: "fi", 0xFB02: "fl", 0xFB03: "ffi", 0xFB04: "ffl", 0xFB05: "st", 0xFB06: "st"}


def is_pua(ch):
    return 0xE000 <= ord(ch) <= 0xF8FF


def clean(text, ignore=""):
    """Boşluksuz, madde imsiz, birleşik harfleri açılmış metin: iki taraf bu biçimde karşılaştırılır."""
    text = unicodedata.normalize("NFKC", text.translate(LIGATURES)).replace("\xad", "")
    drop = set(BULLET_CHARS) | set(ignore)
    text = "".join(ch for ch in text if not ch.isspace() and ch not in drop and not is_pua(ch)
                   and unicodedata.category(ch) not in ("Cf", "Cc"))
    return re.sub(r"([._])\1{3,}", r"\1\1\1", text)      # noktalı çizginin uzunluğu motordan motora değişir


def md_plain(md, raw, foreign, kinds=""):
    """Markdown'dan işaretleri soyar; geriye PDF'ten gelmiş olması gereken metin kalır."""
    if md.startswith("---\n") and "\n---\n" in md:
        md = md.split("\n---\n", 1)[1]
    md = re.sub(r"<!--.*?-->" if foreign else r"<!-- s\. \d+ -->", "", md, flags=re.S)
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
    if foreign:                         # başka bir aracın Markdown'u: tablo, kod ve '_' vurgusu da soyulur
        md = re.sub(r"(?m)^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$", "", md).replace("`", "")
        md = re.sub(r"""(?i)</?(?:sup|sub|br|u|b|i|em|strong|span|mark)(?:\s+[\w:-]+(?:=(?:"[^"\n]*"|'[^'\n]*'|[^\s<>]+))?)*\s*/?>""",
                    " ", md).replace("|", " ")
        md = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", md)
        md = re.sub(r"(?<![^\W_])_+|_+(?![^\W_])", "", md)
    else:
        md = re.sub(r"(\\.)|</?sup>", lambda m: m.group(1) or "", md)      # gövdedeki '<' hep "\<" yazılır
    # Yabancı Markdown '*' karakterini kaçışsız bırakır: yalnız metne bitişik olan vurgu işaretidir.
    md = re.sub(r"(?<!\\)(?<!\s)\*+|(?<!\\)\*+(?!\s)", "", md) if foreign \
        else re.sub(r"(\\.)|\*+", lambda m: m.group(1) or "", md)
    return re.sub(r"\\([\\*<`.)\-+#>_\[])", r"\1", md)


def strip_dropped(text, dropped, ignore, twice=False):
    """Bilerek atılan satırları başvuru sayfasından çıkarır; twice: bitişik aynı satırı da (üst üste iki kez basılmış).

    Dönen: (kalan satırlar, tür -> çıkarılan karakter, bulunamayanlar)."""
    source = [ln for ln in text.split("\n") if clean(ln, ignore)]
    lines, removed, unfound = [clean(ln, ignore) for ln in source], collections.Counter(), []

    def words(line):
        return collections.Counter(w for w in (clean(w, ignore) for w in line.split()) if w)

    for t, d in sorted(((clean(d["t"], ignore), d) for d in dropped), key=lambda x: (x[1]["k"] != "cift", -len(x[0]))):
        if not t or d["k"] == "cift" and (len(t) < 4 or lines.count(t) < 2 and t + t not in "".join(lines)):
            continue                    # üst üste iki kez basılmış metnin kopyasını pdftotext her zaman yazmaz
        order = range(len(lines)) if d["top"] else range(len(lines) - 1, -1, -1)
        whole, hit = "".join(lines), [i for i in order if lines[i] == t][:1]
        if twice and hit and d["k"] != "cift":
            hit += [i for i in (hit[0] - 1, hit[0] + 1) if 0 <= i < len(lines) and lines[i] == t]
        pos = -1 if hit or len(t) < 4 else whole.find(t) if d["top"] else whole.rfind(t)
        if pos >= 0:                    # satırın içinde ya da ardışık satırlara bölünmüş
            left = len(t)
            for i, ln in enumerate(lines):
                if left and pos < len(ln):
                    lines[i] = ln[:pos] + ln[pos + left:]
                    left -= min(left, len(ln) - pos)
                    pos = 0
                else:
                    pos -= len(ln) if left else 0
        elif not hit:
            # pdftotext satırın alanlarını ayrı satırlara, başka sırada yazabilir: sayfa ucundaki
            # satırların bir alt kümesi atılan satırı sözcük sözcük, artıksız kaplıyorsa çıkarılır.
            rest, near = words(d["t"]), [i for i in order if lines[i]]
            for i in sorted(dict.fromkeys(near[:12] + near[-12:]), key=lambda i: -len(lines[i])):
                if words(source[i]) and not words(source[i]) - rest:
                    rest -= words(source[i])
                    hit.append(i)
            if rest:
                unfound.append(d)
                continue
        for i in hit:
            lines[i] = ""
        removed[d["k"]] += len(t)
    return [ln for ln in lines if ln], removed, unfound


def anchors(lines, b):
    """İki tarafta da tam bir kez geçen satırlar, sıraları bozulmayacak biçimde: [(satır no, b'deki yeri)].

    Karar derlemelerinde kalıp cümleler yinelenir; hizalama ancak tek geçen satırlara güvenebilir."""
    seen, heads, spots = collections.Counter(lines), collections.defaultdict(list), collections.defaultdict(list)
    for i, ln in enumerate(lines):
        if len(ln) >= 12 and seen[ln] == 1:
            heads[ln[:12]].append(i)
    for j in range(len(b) - 11):
        for i in heads.get(b[j:j + 12], ()):
            if len(spots[i]) < 2 and b.startswith(lines[i], j):
                spots[i].append(j)
    ends, before = [], {}               # en uzun artan altdizi
    for i in sorted(spots):
        if len(spots[i]) == 1:
            k = bisect.bisect_left(ends, (spots[i][0], -1))
            before[i] = ends[k - 1][1] if k else None
            ends[k:k + 1] = [(spots[i][0], i)]
    chain, i = [], ends[-1][1] if ends else None
    while i is not None:
        chain.append((i, spots[i][0]))
        i = before[i]
    return chain[::-1]


def differences(lines, b):
    """Başvuru satırları ile b arasındaki farklar: [(başvurudaki yeri, b'deki yeri, b'de olmayan, b'de fazla olan)]."""
    starts, total, out, at, end = [], 0, [], 0, 0
    for ln in lines:
        starts.append(total)
        total += len(ln)
    a = "".join(lines)
    if a == b:
        return []
    for i, j in anchors(lines, b) + [(None, len(b))]:
        start = total if i is None else starts[i]
        if j < end:
            continue                    # önceki satırla örtüşen eşleşme
        out += [(at + x, end + y, miss, extra) for x, y, miss, extra in align(a[at:start], b[end:j])]
        if i is not None:
            at, end = start + len(lines[i]), j + len(lines[i])
    return out


def align(a, b):
    """İki kısa metnin farkları. Fark görülünce iki tarafta en az karakter atlayarak yeniden eşitlenir:
    önce birkaç karakterlik, bulunamazsa giderek uzayan aralıkta."""
    def resync(i, j):
        for skip in range(1, 49):
            size = 8 if skip <= 4 else 12
            for x in range(skip + 1):
                part = a[i + x:i + x + size]
                if part == b[j + skip - x:j + skip - x + size] and (len(part) == size or part):
                    return x, skip - x
        for window in (6000, 100000, len(a) + len(b)):
            at, best = {}, None
            for x in range(0, min(window, len(a) - i - 23), 24):
                at.setdefault(a[i + x:i + x + 24], x)
            for y in range(min(window, len(b) - j - 23)):
                if best and y >= sum(best):
                    break
                x = at.get(b[j + y:j + y + 24])
                if x is not None and (best is None or x + y < sum(best)):
                    best = (x, y)
            if best:
                x, y = best
                while x and y and a[i + x - 1] == b[j + y - 1]:
                    x, y = x - 1, y - 1
                return x, y
        return len(a) - i, len(b) - j

    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        step = 1 << 17                  # ortak parça ikiye bölünerek atlanır
        while step:
            if a[i:i + step] == b[j:j + step] and i + step <= len(a) and j + step <= len(b):
                i, j = i + step, j + step
            else:
                step //= 2
        if i < len(a) and j < len(b):
            x, y = resync(i, j)
            out.append((i, j, a[i:i + x], b[j:j + y]))
            i, j = i + x, j + y
    if a[i:] or b[j:]:
        out.append((i, j, a[i:], b[j:]))
    return out


def cancel_moved(diffs, b):
    """Aynı ya da komşu sayfada hem eksik hem fazla olan metin yitmemiş, yer değiştirmiştir.
    Dönen: [{page, at, text}]; at, metnin Markdown'da eksik olduğu yerdir.

    Önce birebir aynı olanlar, sonra iki tarafın en uzun ortak parçaları karşılıklı silinir. 4 karakterden kısa
    parça ancak bir yerde yalnız eksik, ötekinde yalnız fazlaysa sayılır. İki değer birbirinin yerine geçmişse
    ("davacı" ile "davalı", iki tutar) bu yer değiştirme değil, yanlış metindir; hiç silinmez."""
    near = collections.defaultdict(list)
    for d in diffs:
        d["whole"], d["parts"] = (d["miss"], d["extra"]), []
        if d["extra"]:
            near[d["page"]].append(d)

    def close(d):
        return (e for page in (d["page"], d["page"] - 1, d["page"] + 1) for e in near.get(page, ())
                if not (all(d["whole"]) and d["whole"] == e["whole"][::-1]))

    def number(d):                      # farkın içinde durduğu sayının iki tarafta ortak kalan bölümü
        end = d["at"] + len(d["extra"])
        return re.search(r"[\d.,]*$", b[max(0, d["at"] - 20):d["at"]]).group() + re.match(r"[\d.,]*", b[end:end + 20]).group()

    def exchanged(d, e):                # "5.000" ile "15.000" yer değiştirince fark yalnız "1"dir; kalanı ("5.000") aynıdır
        return (d["miss"] + e["extra"]).isdigit() and number(d).strip(".,") == number(e).strip(".,") != ""

    swapped = {id(d) for d in diffs if all(d["whole"]) and any(
        d["whole"] == e["whole"][::-1] for page in (d["page"], d["page"] - 1, d["page"] + 1) for e in near.get(page, ()))}

    for d in (d for d in diffs if len(d["miss"]) >= 4):
        twin = next((e for e in close(d) if e["extra"] == d["miss"]), None)
        if twin:
            d["parts"].append(d["miss"])
            d["miss"] = twin["extra"] = ""
    for d in sorted((d for d in diffs if d["miss"]), key=lambda d: -len(d["miss"])):
        while d["miss"]:
            size, x, y, twin = 0, 0, 0, None
            for e in close(d):
                if len(e["extra"]) <= size:
                    continue
                if e["extra"] == d["miss"]:
                    size, x, y, twin = len(d["miss"]), 0, 0, e
                    break
                if len(d["miss"]) * len(e["extra"]) <= 1e6:
                    m = difflib.SequenceMatcher(None, d["miss"], e["extra"], autojunk=False).find_longest_match(
                        0, len(d["miss"]), 0, len(e["extra"]))
                    if m.size > size:
                        size, x, y, twin = m.size, m.a, m.b, e
            if not twin or size < 4 and (d["miss"] != twin["extra"] or d["extra"] or twin["miss"]
                                         or exchanged(d, twin)):
                break
            d["parts"].append(d["miss"][x:x + size])
            d["miss"] = d["miss"][:x] + d["miss"][x + size:]
            twin["extra"] = twin["extra"][:y] + twin["extra"][y + size:]
    # Formülde kesir çizgisinin altı ve üstü yer değiştirebilir ("1√dk" ile "√1dk"). Rakamların sırası aynı kalmalı.
    for d in diffs:
        if len(d["miss"]) >= 4 and sorted(d["miss"]) == sorted(d["extra"]) \
                and re.sub(r"\D", "", d["miss"]) == re.sub(r"\D", "", d["extra"]):
            d["parts"].append(d["miss"])
            d["miss"] = d["extra"] = ""
    # Tabloda hücre satırları iki tarafta başka sırada okunur: sayfada kalan farklar aynı harflerden oluşuyorsa
    # metin yine eksiksizdir. Kısa farkta uygulanmaz; orada rakam değişimi gerçek hata olabilir.
    for page in {d["page"] for d in diffs}:
        rest = [d for d in diffs if d["page"] == page and id(d) not in swapped]
        miss, extra = "".join(d["miss"] for d in rest), "".join(d["extra"] for d in rest)
        if len(miss) >= 30 and sorted(miss) == sorted(extra):
            rest[0]["parts"].append(miss)
            for d in rest:
                d["miss"] = d["extra"] = ""
    # Dörtte birinden çoğu karşılıksız kalan uzun fark yer değiştirme değildir: benzer paragrafla kurulan rastlantı
    # ortaklıkları geri alınır. Kısasında sayı değişmez ama metin yine bütün gösterilir; parçası dosyada aranamaz.
    for d in diffs:
        d["shown"] = d["miss"], d["extra"]
        if 4 * len(d["miss"] + d["extra"]) > len("".join(d["whole"])):
            d["shown"] = d["whole"]
            if max(map(len, d["whole"])) >= 40:
                (d["miss"], d["extra"]), d["parts"] = d["whole"], []
    return [{"page": d["page"], "at": d["at"], "text": text} for d in diffs for text in d["parts"]]


def compare(orders, dropped_by_page, b, ignore="", dehyph=False, foreign=False):
    """orders: başvuru metninin okuma sıraları, [[(sayfa, metin)]]. Her sayfada Markdown'a uyan sıra geçerlidir.

    Dönen sözlük: a (başvuru karakteri), diffs [{page, at, miss, extra, shown: (miss, extra)}], moved [{page, at, text}],
    loss, joined (birleştirilen heceleme tiresi), hyphens (pdftotext'in sildiği tire), removed, unfound."""
    def times(part, text):
        return clean(text, ignore).count(clean(part, ignore) or "\0")

    pages = [number for number, _ in orders[0]]
    # Yalnız motorun gerçekten iki kez basılmış gördüğü metnin kopyası atılır; üstbilgiyle aynı başlık atılmaz
    twins = {clean(d["t"], ignore) for lines_out in dropped_by_page.values() for d in lines_out if d["k"] == "cift"}
    tries = []                          # sayfa -> okuma sırası -> atılanlar çıkarılmış hâller
    for k, number in enumerate(pages):
        tries.append([])
        for order in orders:
            # pdftotext okuma sırası kipinde kopyayı çoğu kez kendisi siler: metin orada eksik geçiyorsa silinmiştir
            lines_out = [d for d in dropped_by_page.get(number, []) if d["k"] != "cift"
                         or times(d["t"], order[k][1]) >= times(d["t"], orders[0][k][1])]
            found = [strip_dropped(order[k][1], lines_out, ignore)]
            tries[-1].append(found)
            if any(p and p == q and clean(p, ignore) in twins for p, q in itertools.pairwise(order[k][1].split("\n"))):
                found.append(strip_dropped(order[k][1], lines_out, ignore, twice=True))

    def joints(before, lines):
        """Satırların ve sayfaların birleştiği yerler (iki yandan 8'er karakter) okuma sırasını ele verir."""
        text, at, out = before + "".join(lines), len(before), []
        for ln in lines:
            out.append(text[max(0, at - 8):at + 8])
            at += len(ln)
        return [x for x in out if len(x) == 16]

    mixed = [[t for found in page for t in found] for page in tries]
    wanted = {x for back, page in zip([[]] + mixed, mixed) for t in page for u in back or [([],)]
              for x in joints("".join(u[0])[-8:], t[0])}
    found = {x for x in (b[j:j + 16] for j in range(len(b))) if x in wanted}
    seen = {x: x in found for x in wanted}
    content = "".join("".join(page[0][0][0]) for page in tries) if len(orders) > 1 else ""      # tireleri koruyan sıra

    def known(x):
        if x not in seen:               # araya neredeyse boş bir sayfa girmişse önceden aranmamış olabilir
            seen[x] = x in b
        return seen[x]

    def pick(tries):
        """Her sayfada, önceki sayfanın seçimine ve Markdown'a en iyi uyan hâl."""
        texts, removed, unfound, last = [], collections.Counter(), [], ""
        for page in tries:
            lines, gone, lost = min(page, key=lambda t: 2 * len(t[2]) + (not last and not b.startswith("".join(t[0])[:8]))
                                    + sum(not known(x) for x in joints(last, t[0])))
            texts.append(list(lines))
            last = (last + "".join(lines))[-8:]
            removed.update(gone)
            unfound += lost
        return texts, removed, unfound

    best = measure(pages, *pick(mixed), b, content, ignore, dehyph)
    if best["diffs"] and len(orders) > 1:
        # Seçim zincirlemedir: bir sayfadaki yanlış sıra sonrakileri de sürükleyebilir. Tek sıra daha iyi uyuyorsa odur.
        best = min([best] + [measure(pages, *pick([page[n] for page in tries]), b, content, ignore, dehyph)
                             for n in range(len(orders))], key=lambda r: (r["loss"], sum(len(m["text"]) for m in r["moved"])))
    if len(orders) > 1 and not foreign:      # başka araçlar heceleme tiresini kendileri birleştirir
        lost_hyphens(best, pages, [page[0][0][0] for page in tries], b, content, dehyph)
    return best


def lost_hyphens(result, pages, texts, b, content, dehyph):
    """Okuma sırası kipi satır sonu tiresini siler; tire Markdown'da da yoksa fark görünmezdi. Tireyi koruyan sıradan aranır."""
    at, known = 0, {d["at"] for d in result["diffs"] if "-" in d["miss"]}
    for page, lines in zip(pages, texts):
        for ln in lines:
            at += len(ln)
            left, right = content[max(0, at - 9):at - 1], content[at:at + 8]
            if ln[-1] != "-" or len(left + right) < 16 or left + "-" + right in b or dehyph and right[0].islower():
                continue
            if b.count(left + right) > content.count(left + right):
                place = b.find(left + right) + 8
                if place not in known:
                    known.add(place)
                    result["diffs"].append({"page": page, "at": place, "miss": "-", "extra": "", "shown": ("-", "")})
                    result["loss"] += 1


def measure(pages, texts, removed, unfound, b, content, ignore, dehyph):
    """Sayfa sayfa seçilmiş başvuru satırları (texts) ile Markdown (b) arasındaki farkların dökümü: compare'in sonucu."""
    dots = ""
    for lines in texts:                 # clean() noktalı çizgiyi kısaltır; satır sonunda bölünmüş olanı da kısaltılır
        for k, ln in enumerate(lines):
            cut = len(dots) + len(ln) - len(ln.lstrip(dots[-1:] or ".")) - 3
            if dots and ln[0] == dots[-1] and cut > 0:
                lines[k] = ln[cut:]
            dots = re.search(r"([._])\1*$|$", lines[k] or dots).group()
        lines[:] = [ln for ln in lines if ln]
    starts, ends, total = [], set(), 0
    for lines in texts:
        starts.append(total)
        for ln in lines:
            total += len(ln)
            ends.add(total)
    diffs, joined, hyphens, left = [], 0, 0, collections.defaultdict(list)
    for d in unfound:
        left[d["p"]].append(clean(d["t"], ignore))
    for i, j, miss, extra in differences([ln for lines in texts for ln in lines], b):
        page = pages[max(0, bisect.bisect_right(starts, i) - 1)]
        if dehyph and miss == "-" and not extra and i + 1 in ends and b[j - 1:j].isalnum() and b[j:j + 1].islower():
            joined += 1                 # convert yalnız satır sonunda, küçük harften önce birleştirir
            continue
        if extra == "-" and not miss and j >= 6 and b[j - 6:j + 1] in content:
            hyphens += 1                # pdftotext okuma sırası kipinde satır sonu tiresini siler
            continue
        for t in sorted(left[page], key=len, reverse=True):
            if t in miss:               # atılan satır başvuruda gövdenin arasındaymış
                miss = miss.replace(t, "", 1)
                left[page].remove(t)
                unfound = [d for d in unfound if d["p"] != page or clean(d["t"], ignore) != t]
        if miss or extra:
            diffs.append({"page": page, "at": j, "miss": miss, "extra": extra})
    moved = cancel_moved(diffs, b)
    diffs = [d for d in diffs if d["miss"] or d["extra"]]
    return {"a": total, "diffs": diffs, "moved": moved, "loss": sum(len(d["miss"]) + len(d["extra"]) for d in diffs),
            "joined": joined, "hyphens": hyphens, "removed": removed, "unfound": unfound}
