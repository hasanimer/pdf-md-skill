"""Üretilen Markdown'un, PDF'ten bağımsız çıkarılmış başvuru metniyle karakter karakter karşılaştırılması."""
import bisect, collections, functools, itertools, re, unicodedata

BULLET_CHARS = "•▪◦■●○‣⁃∙◆◇▸►➢❖"
LIGATURES = {0xFB00: "ff", 0xFB01: "fi", 0xFB02: "fl", 0xFB03: "ffi", 0xFB04: "ffl", 0xFB05: "st", 0xFB06: "st"}


def is_pua(ch):
    return 0xE000 <= ord(ch) <= 0xF8FF


class Dropped(dict):
    """clean()'in str.translate tablosu. Her karaktere belgede ilk görüldüğünde bir kez karar verilir."""

    def __init__(self, ignore):
        self.drop = set(BULLET_CHARS) | set(ignore)

    def __missing__(self, code):
        ch = chr(code)
        gone = ch.isspace() or ch in self.drop or is_pua(ch) or unicodedata.category(ch) in ("Cf", "Cc")
        self[code] = None if gone else code
        return self[code]


dropped_chars = functools.lru_cache(Dropped)


def clean(text, ignore=""):
    """Boşluksuz, madde imsiz, birleşik harfleri açılmış (NFKC) metin: iki taraf bu biçimde karşılaştırılır."""
    text = unicodedata.normalize("NFKC", text).translate(dropped_chars(ignore))
    if "...." in text or "____" in text:                # noktalı çizginin uzunluğu motordan motora değişir
        text = re.sub(r"([._])\1{3,}", r"\1\1\1", text)
    return text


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
    md = re.sub(r"(?m)^(?:#{1,6} |- )", "", md)       # tek geçiş: "# - KARAR -" başlığının tiresi madde imi değildir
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


def restore_colons(md, colons):
    """--strip-colon'un sildiği iki noktaları başlıklara geri koyar. colons: başlık -> her geçişinde silinen son ek."""
    left = {text: list(ends) for text, ends in colons.items()}

    def back(m):
        ends = left.get(m.group(1))
        return m.group() + (ends.pop(0) if ends else "")
    return re.sub(r"(?m)^#{1,6} (.*)$", back, md) if left else md


def strip_dropped(text, dropped, ignore):
    """Bilerek atılan satırları başvuru sayfasından çıkarır.

    Dönen: (kalan satırlar, tür -> çıkarılan karakter, bulunamayanlar)."""
    pairs = [(ln, t) for ln in text.split("\n") if (t := clean(ln, ignore))]
    source, lines, removed, unfound = [ln for ln, _ in pairs], [t for _, t in pairs], collections.Counter(), []

    def words(line):
        return collections.Counter(w for w in (clean(w, ignore) for w in line.split()) if w)

    for t, d in sorted(((clean(d["t"], ignore), d) for d in dropped), key=lambda x: (x[1]["k"] != "cift", -len(x[0]))):
        if not t or d["k"] == "cift" and (len(t) < 4 or "".join(lines).count(t) < 2):
            continue                    # üst üste iki kez basılmış metnin kopyasını pdftotext her zaman yazmaz
        order = range(len(lines)) if d["top"] else range(len(lines) - 1, -1, -1)
        whole, hit = "".join(lines), [i for i in order if lines[i] == t]
        if d["k"] == "cift":            # kopya çoğu kez eşinin yanındadır; sayfadaki aynı sözlü başlık değil, o çıkarılır
            hit.sort(key=lambda i: t not in lines[max(0, i - 1):i] + lines[i + 1:i + 2])
        hit = hit[:1]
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


@functools.lru_cache(1)
def places(heads, b):
    """12 harflik parçaların b'deki yerleri. Uzun metni taramak pahalıdır: compare'in soracağı her parça bir kerede aranır."""
    at = collections.defaultdict(list)
    for j in range(len(b) - 11):
        if (head := b[j:j + 12]) in heads:
            at[head].append(j)
    return at


def anchors(lines, b, heads=frozenset()):
    """İki tarafta da tam bir kez geçen satırlar, sıraları bozulmayacak biçimde: [(satır no, b'deki yeri)].
    heads: b'de yerleri zaten aranmış satır başları; burada eksiği yoksa b yeniden taranmaz.

    Karar derlemelerinde kalıp cümleler yinelenir; hizalama ancak tek geçen satırlara güvenebilir."""
    seen, spots = collections.Counter(lines), {}
    lone = [(i, ln) for i, ln in enumerate(lines) if len(ln) >= 12 and seen[ln] == 1]
    at = places(heads.union(ln[:12] for _, ln in lone), b)
    for i, ln in lone:
        found = [j for j in at.get(ln[:12], ()) if b.startswith(ln, j)]
        if len(found) == 1:
            spots[i] = found[0]
    ends, before = [], {}               # en uzun artan altdizi
    for i, j in spots.items():
        k = bisect.bisect_left(ends, (j, -1))
        before[i] = ends[k - 1][1] if k else None
        ends[k:k + 1] = [(j, i)]
    chain, i = [], ends[-1][1] if ends else None
    while i is not None:
        chain.append((i, spots[i]))
        i = before[i]
    return chain[::-1]


def differences(lines, b, heads=frozenset()):
    """Başvuru satırları ile b arasındaki farklar: [(başvurudaki yeri, b'deki yeri, b'de olmayan, b'de fazla olan)]."""
    starts, total, out, at, end = [], 0, [], 0, 0
    for ln in lines:
        starts.append(total)
        total += len(ln)
    a = "".join(lines)
    if a == b:
        return []
    for i, j in anchors(lines, b, heads) + [(None, len(b))]:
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


def longest_common(a, b, size):
    """a ile b'nin size'dan uzun en uzun ortak parçası: (uzunluk, a'daki yeri, b'deki yeri), yoksa None.

    Eşit uzunluktakilerden a'da, sonra b'de önce geleni verir; difflib'in find_longest_match'i ile aynı sonuçtur."""
    least = size
    for y in range(len(b)):
        while y + size < len(b) and b[y:y + size + 1] in a:
            size += 1
    if size == least:
        return None
    x = min(at for y in range(len(b) - size + 1) if (at := a.find(b[y:y + size])) >= 0)
    return size, x, b.find(a[x:x + size])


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
                if len(d["miss"]) * len(e["extra"]) <= 1e6 and (found := longest_common(d["miss"], e["extra"], size)):
                    (size, x, y), twin = found, e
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

    def still_there(lines_out, text, first):
        """Üst üste basılmış kopyalardan (cift) yalnız başvuruda duranlar: n, metnin sayfaya kaç kez basıldığıdır.
        pdftotext kopyayı çoğu kez kendisi siler; o zaman kalan, üstbilgiyle aynı sözlü başlık olabilir ve çıkarılmaz."""
        out, spare = [], {}
        for d in lines_out:
            if d["k"] == "cift":
                if d["t"] not in spare:
                    printed = max(d.get("n", 0), times(d["t"], first))
                    spare[d["t"]] = printed - times(d["t"], text)
                spare[d["t"]] -= 1
                if spare[d["t"]] >= 0:
                    continue
            out.append(d)
        return out

    pages = [number for number, _ in orders[0]]
    tries = []                          # sayfa -> okuma sırası -> atılanlar çıkarılmış hâl
    for k, number in enumerate(pages):
        lines_out = dropped_by_page.get(number, [])
        tries.append([strip_dropped(order[k][1], still_there(lines_out, order[k][1], orders[0][k][1]), ignore)
                      for order in orders])

    def joints(before, lines):
        """Satırların ve sayfaların birleştiği yerler (iki yandan 8'er karakter) okuma sırasını ele verir."""
        text, at, out = before + "".join(lines), len(before), []
        for ln in lines:
            out.append(text[max(0, at - 8):at + 8])
            at += len(ln)
        return [x for x in out if len(x) == 16]

    wanted = {x for back, page in zip([[]] + tries, tries) for t in page for u in back or [([],)]
              for x in joints("".join(u[0])[-8:], t[0])}
    heads = frozenset(x[:12] for x in itertools.chain(wanted, *(t[0] for page in tries for t in page)) if len(x) >= 12)
    at = places(heads, b)
    seen = {x: any(b.startswith(x, j) for j in at.get(x[:12], ())) for x in wanted}
    # Satır sonunda harfe bitişik tire (convert yalnız onu birleştirir): boşluklar atılmadan önce aranır
    tight = {number: {clean(ln, ignore)[-8:] for order in orders for ln in order[k][1].split("\n") if re.search(r"\w-\s*$", ln)}
             for k, number in enumerate(pages)}
    # tireleri koruyan sıra; onun tirelerinden (sayfası, sonu) ve harfe bitişik satır sonu tirelerinin yerleri
    parts, spans, breaks, glued, total = [], [], collections.Counter(), set(), 0
    for number, page in zip(pages, tries if len(orders) > 1 else ()):
        spans.append((number, total))
        for ln in page[0][0]:
            parts.append(ln)
            total += len(ln)
            if ln[-1] == "-" and ln[-8:] in tight[number]:
                glued.add(total - 1)
    content = "".join(parts)
    for (number, start), (_, end) in zip(spans, spans[1:] + [(0, total)]):
        breaks.update((number, content[max(0, i - 6):i + 1]) for i in hyphens(content, start, end))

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

    best = measure(pages, *pick(tries), b, breaks, ignore, dehyph and tight, heads)
    if best["diffs"] and len(orders) > 1:
        # Seçim zincirlemedir: bir sayfadaki yanlış sıra sonrakileri de sürükleyebilir. Tek sıra daha iyi uyuyorsa odur.
        best = min([best] + [measure(pages, *pick([page[n:n + 1] for page in tries]), b, breaks, ignore, dehyph and tight, heads)
                             for n in range(len(orders))], key=lambda r: (r["loss"], sum(len(m["text"]) for m in r["moved"])))
    if len(orders) > 1 and not foreign:      # başka araçlar heceleme tiresini kendileri birleştirir
        lost_hyphens(best, pages, [page[0][0] for page in tries], b, content, glued if dehyph else ())
    return best


def hyphens(text, start=0, end=None):
    return [m.start() for m in re.compile("-").finditer(text, start, len(text) if end is None else end)]


def lost_hyphens(result, pages, texts, b, content, glued):
    """Okuma sırası kipi satır sonu tiresini siler; tire Markdown'da da yoksa fark görünmezdi. Tireyi koruyan sıradan aranır:
    aynı çevre (iki yandan 8'er karakter) belgede yinelenebildiği için geçiş sayıları karşılaştırılır.

    glued: --dehyphenate ile convert'in birleştirebileceği tirelerin content'teki yerleri."""
    def around(text):
        spots = collections.defaultdict(list)
        for i in hyphens(text):
            spots[text[max(0, i - 8):i], text[i + 1:i + 9]].append(i)
        return spots

    here, known = around(b), {d["at"] for d in result["diffs"] if "-" in d["miss"]}
    ends = list(itertools.accumulate(sum(map(len, lines)) for lines in texts))
    for (left, right), spots in around(content).items():
        joined = {i for i in spots if i in glued and right[:1].islower()}
        gone = len(spots) - len(joined) - len(here.get((left, right), ()))
        if gone <= 0 or not right or any(p in glued for i in spots for p in range(i - 8, i + 9) if p != i):
            continue                    # çevresinde birleştirilmiş başka tire varsa karşılaştırılamaz
        bare = [[m.start() + len(left) for m in re.finditer(re.escape(left + right), text)] for text in (content, b)]
        gone = min(gone, len(bare[1]) - len(bare[0]))
        ref, md = (sorted([(i, True) for i in kept] + [(i, False) for i in lost])
                   for kept, lost in ((spots, bare[0]), (here.get((left, right), ()), bare[1])))
        if len(ref) == len(md):         # geçişler sırayla eşlenir: hangi sayfadakinin yittiği anlaşılır
            pairs = [(i, j) for (i, x), (j, y) in zip(ref, md) if x and not y and i not in joined]
        else:
            pairs = [(spots[0], j) for j in bare[1]]
        for i, j in sorted(pairs, key=lambda p: p[1] not in known)[:max(0, gone)]:
            if j not in known:
                page = pages[bisect.bisect_right(ends, i)]
                result["diffs"].append({"page": page, "at": j, "miss": "-", "extra": "", "shown": ("-", "")})
                result["loss"] += 1


def measure(pages, texts, removed, unfound, b, breaks, ignore, tight, heads):
    """Sayfa sayfa seçilmiş başvuru satırları (texts) ile Markdown (b) arasındaki farkların dökümü: compare'in sonucu.

    tight: --dehyphenate'te sayfa -> harfe bitişik tireyle biten satırların sonu; heads: bkz. anchors."""
    dots = ""
    for lines in texts:                 # clean() noktalı çizgiyi kısaltır; satır sonunda bölünmüş olanı da kısaltılır
        for k, ln in enumerate(lines):
            if dots and ln[0] == dots[-1] and (cut := len(dots) + len(ln) - len(ln.lstrip(dots[-1])) - 3) > 0:
                lines[k] = ln[cut:]
            tail = lines[k] or dots
            dots = re.search(r"([._])\1*$", tail).group() if tail.endswith((".", "_")) else ""
        lines[:] = [ln for ln in lines if ln]
    starts, ends, total, tail, breaks = [], set(), 0, "", breaks.copy()
    for number, lines in zip(pages, texts):
        starts.append(total)
        for ln in lines:
            total += len(ln)
            if tight and ln[-8:] in tight[number]:
                ends.add(total)
        text = tail + "".join(lines)    # bu sırada duran tire silinmiş sayılıp başka yerdekini hoş göstermesin
        breaks.subtract((number, text[max(0, i - 6):i + 1]) for i in hyphens(text, len(tail)))
        tail = text[-6:]
    diffs, joined, deleted, left = [], 0, 0, collections.defaultdict(list)
    for d in unfound:
        left[d["p"]].append(clean(d["t"], ignore))
    for i, j, miss, extra in differences([ln for lines in texts for ln in lines], b, heads):
        page = pages[max(0, bisect.bisect_right(starts, i) - 1)]
        for t in sorted(left[page], key=len, reverse=True):
            if t in miss:               # atılan satır başvuruda gövdenin arasındaymış
                miss = miss.replace(t, "", 1)
                left[page].remove(t)
                unfound = [d for d in unfound if d["p"] != page or clean(d["t"], ignore) != t]
        if miss == "-" and not extra and i + 1 in ends and b[j - 1:j].isalnum() and b[j:j + 1].islower():
            joined += 1                 # convert yalnız satır sonunda, küçük harften önce birleştirir
            continue
        if extra == "-" and not miss:   # pdftotext okuma sırası kipinde satır sonu tiresini siler; her satır sonu bir kez sayılır
            end = next((k for p in (page, page - 1, page + 1) if breaks[k := (p, b[max(0, j - 6):j + 1])] > 0), None)
            if end:
                breaks[end] -= 1
                deleted += 1
                continue
        if miss or extra:
            diffs.append({"page": page, "at": j, "miss": miss, "extra": extra})
    moved = cancel_moved(diffs, b)
    diffs = [d for d in diffs if d["miss"] or d["extra"]]
    return {"a": total, "diffs": diffs, "moved": moved, "loss": sum(len(d["miss"]) + len(d["extra"]) for d in diffs),
            "joined": joined, "hyphens": deleted, "removed": removed, "unfound": unfound}
