"""Üretilen Markdown'un, PDF'ten bağımsız çıkarılmış başvuru metniyle karakter karakter karşılaştırılması."""
import bisect, collections, functools, itertools, re, unicodedata

BULLET_CHARS = "•▪◦■●○‣⁃∙◆◇▸►➢❖"
SCRIPT_DIGITS = re.compile("([⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉]+)")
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
    # NFKC birleşik harfleri açarken 10² ile 102'yi de eşitler. Rakamların konumunu koru.
    if not text.isascii() and SCRIPT_DIGITS.search(text):
        text = "".join(part if i % 2 else unicodedata.normalize("NFKC", part)
                       for i, part in enumerate(SCRIPT_DIGITS.split(text)))
    else:
        text = unicodedata.normalize("NFKC", text)
    drop = dropped_chars(ignore)
    # İki sayı arasındaki nokta çarpma işareti olabilir. Satır başındaki madde imini koruma.
    if "∙" in text or "•" in text:
        parts = re.split(r"(?<=\d)[ \t]*([∙•])[ \t]*(?=\d)", text)
        text = "".join(part if i % 2 and part not in ignore else part.translate(drop)
                       for i, part in enumerate(parts))
    else:
        text = text.translate(drop)
    if "...." in text or "____" in text:                # noktalı çizginin uzunluğu motordan motora değişir
        text = re.sub(r"([._])\1{3,}", r"\1\1\1", text)
    return text


def md_plain(md, raw, foreign, kinds=""):
    """Markdown'dan işaretleri soyar; geriye PDF'ten gelmiş olması gereken metin kalır."""
    if md.startswith("---\n") and "\n---\n" in md:
        md = md.split("\n---\n", 1)[1]
    if foreign:
        md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    elif raw:
        md = re.sub(r"<!-- s\. \d+ -->", "", md)
    else:                               # PDF'teki gerçek '<' kaçışlıdır, sayfa işareti ve dipnot etiketi değildir.
        md = re.sub(r"(\\.)|<!-- s\. \d+ -->|</?sup>", r"\1", md)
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
        md = re.sub(r"(?<!\\)(?<!\s)\*+|(?<!\\)\*+(?!\s)", "", md)
    elif "*" in md:
        # render() vurguyu harf veya rakama bitişik yazar. Kalın yazı ikişer yıldız katar,
        # italik ise tek sayıda yıldızla açılıp kapanır (**12***500* gibi). Eşsiz '*' metindir.
        parts, start = re.split(r"(\\.|\*+)", md), None
        for i in range(1, len(parts), 2):
            if "\n" in parts[i - 1]:
                start = None
            mark = parts[i]
            if mark.startswith("\\"):
                continue
            if len(mark) > 1:
                parts[i] = ""
            if len(mark) % 2:
                if start is not None and parts[i - 1][-1:].isalnum():
                    parts[start] = parts[i] = ""
                    start = None
                elif parts[i + 1][:1].isalnum():
                    start = i
        md = "".join(parts)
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


def reordered(text, lines):
    """text, satırların başka sırada uç uca dizilmiş hâli mi? Tek harfi değişmiş satır varsa artık kalır, değildir."""
    left, sizes = collections.Counter(lines), sorted({len(ln) for ln in lines}, reverse=True)
    stack, used = [(0, iter(sizes))], []
    for _ in range(20000 if sum(map(len, lines)) == len(text) else 0):
        if not stack or stack[-1][0] == len(text):
            break
        at, options = stack[-1]
        part = next((text[at:at + size] for size in options if left[text[at:at + size]] > 0), None)
        if part:
            left[part] -= 1
            used.append(part)
            stack.append((at + len(part), iter(sizes)))
        else:                           # bu yere uyan satır kalmadı: bir önceki seçim değiştirilir
            stack.pop()
            if used:
                left[used.pop()] += 1
    return bool(stack) and stack[-1][0] == len(text)


def cancel_moved(diffs, b, intact=lambda page: False):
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
    # metin yine eksiksizdir. Kısa farkta uygulanmaz; orada rakam değişimi gerçek hata olabilir. Kısa kalan, ancak sayfanın
    # hiçbir satırının içi değişmemişse (intact) farktan sayılmaz.
    for page in {d["page"] for d in diffs}:
        here = [d for d in diffs if d["page"] == page]
        rest = [d for d in here if id(d) not in swapped]
        miss, extra = "".join(d["miss"] for d in rest), "".join(d["extra"] for d in rest)
        if len(miss) >= 30 and sorted(miss) == sorted(extra) or (miss or extra) and len(rest) == len(here) and intact(page):
            rest[0]["parts"] += [miss] if miss else []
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
    # Satır sonunda harfe bitişik tire (convert yalnız onu birleştirir; rakamdan sonraki eksi ya da aralıktır)
    tight = {number: {clean(ln, ignore)[-8:] for order in orders for ln in order[k][1].split("\n") if re.search(r"[^\W\d_]-\s*$", ln)}
             for k, number in enumerate(pages)}
    # tireleri koruyan sıra; onun tirelerinden (sayfası, sonu) ve Markdown'da aranmayacak tirelerin yerleri
    parts, spans, breaks, glued, listed, total = [], [], collections.Counter(), set(), set(), 0
    for number, page in zip(pages, tries if len(orders) > 1 else ()):
        spans.append((number, total))
        for ln in page[0][0]:
            if foreign and ln[0] == "-":
                listed.add(total)       # başka araç satır başındaki tireyi madde imi yazar, md_plain onu soyar
            parts.append(ln)
            total += len(ln)
            if ln[-1] == "-" and ln[-8:] in tight[number]:
                glued.add(total - 1)
    content = "".join(parts)
    joins = dehyph or foreign           # başka araçlar heceleme tiresini kendileri birleştirir
    skipped = listed | {i for i in glued if joins and content[i + 1:i + 2].islower()}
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

    def scored(tries, shuffled=()):
        return measure(pages, *pick(tries), b, breaks, ignore, joins and tight, heads, shuffled)

    def fit(result):
        return result["loss"], sum(len(m["text"]) for m in result["moved"])

    choices, results = [tries], [scored(tries)]
    if results[0]["diffs"] and len(orders) > 1:
        # Seçim zincirlemedir: bir sayfadaki yanlış sıra sonrakileri de sürükleyebilir. Tek sıra daha iyi uyuyorsa odur.
        choices += [[page[n:n + 1] for page in tries] for n in range(len(orders))]
        results += [scored(choice) for choice in choices[1:]]
    best = min(results, key=fit)
    # Her okuma sırasında çok metni yer değiştiren sayfalar; sıralardan biri Markdown'a uyuyorsa kalan fark gerçektir
    moved = [collections.Counter() for _ in results]
    for count, result in zip(moved, results):
        for m in result["moved"]:
            count[m["page"]] += len(m["text"])
    shuffled = {page for page in moved[0] if all(count[page] >= 30 for count in moved)}
    if any(d["page"] in shuffled for d in best["diffs"]):
        kept = choices[results.index(best)]             # öbür sayfaların sırası değişmez
        best = min([best] + [scored([page[n:n + 1] if number in shuffled else old for number, page, old in zip(pages, tries, kept)], shuffled)
                             for n in range(len(orders))], key=fit)
    if best["unseen"]:
        lost_hyphens(best, pages, [page[0][0] for page in tries], b, content, skipped)
    return best


def hyphens(text, start=0, end=None):
    return [m.start() for m in re.compile("-").finditer(text, start, len(text) if end is None else end)]


def lost_hyphens(result, pages, texts, b, content, skipped):
    """Okuma sırası kipi satır sonu tiresini siler; tire Markdown'da da yoksa fark görünmezdi. result["unseen"]'dekiler
    tireyi koruyan sıradan aranır: aynı çevre belgede yinelenebildiği için geçiş sayıları karşılaştırılır.

    Çevre, tiresiz metinde iki yandan 8'er karakterdir: komşu tire de yitmiş olabilir. Markdown'da hiç geçmiyorsa sıra
    başkadır (sütun sütun yazılmış tablo); satırın tireye kadarki bölümü aranır. skipped: aranmayacak tirelerin yerleri."""
    def bare(text):                     # tiresiz metin ve onda her yerdeki tirelerin text'teki yerleri
        spots = collections.defaultdict(list)
        for n, i in enumerate(hyphens(text)):
            spots[i - n].append(i)
        return text.replace("-", ""), spots

    def found(part, text):
        out, at = [], text.find(part)
        while at >= 0:
            out.append(at + len(part))
            at = text.find(part, at + 1)
        return out

    (ref, kept), (md, here) = bare(content), bare(b)
    ends = list(itertools.accumulate(sum(map(len, lines)) for lines in texts))
    begins = [0, *itertools.accumulate(len(ln) for lines in texts for ln in lines)]
    page = {i: pages[bisect.bisect_right(ends, i)] for spots in kept.values() for i in spots}
    head = {i: content[max(begins[bisect.bisect_right(begins, i) - 1], i - 8):i] for i in page if i not in skipped}
    groups, unseen, lost = collections.defaultdict(list), result["unseen"], []
    for k, spots in kept.items():
        groups[ref[max(0, k - 8):k], ref[k:k + 8]] += [
            i for i in spots if i in head and unseen[page[i], content[max(0, i - 6):i + 1]] > 0]
    for (left, right), spots in groups.items():
        if not spots:
            continue
        there, now = ([at - len(right) for at in found(left + right, text)] for text in (ref, md))
        want = [[i for i in kept.get(k, ()) if i in head] for k in there]
        if len(there) == len(now):      # geçişler sırayla eşlenir: hangi sayfadakinin yittiği anlaşılır
            lost += [(i, k) for old, k in zip(want, now) for i in old[len(here.get(k, ())):] if i in spots]
            continue
        if now:
            gone = sum(map(len, want)) - sum(len(here.get(k, ())) for k in now) - max(0, len(there) - len(now))
        elif len(part := head[spots[0]]) >= 3:
            now, whole = [at - b.count("-", 0, at) for at in found(part, b)], part + "-"
            gone = sum(text.endswith(part) for text in head.values()) - b.count(whole) - max(0, content.count(part) - len(now))
        else:
            continue
        lost += list(zip(spots, [k for k in now if k not in here]))[:max(0, gone)]
    before = [k for k, spots in here.items() for _ in spots]
    for i, k in lost:
        result["diffs"].append({"page": page[i], "at": k + bisect.bisect_right(before, k), "miss": "-", "extra": "", "shown": ("-", "")})
        result["loss"] += 1


def measure(pages, texts, removed, unfound, b, breaks, ignore, tight, heads, shuffled=()):
    """Sayfa sayfa seçilmiş başvuru satırları (texts) ile Markdown (b) arasındaki farkların dökümü: compare'in sonucu.

    tight: heceleme tiresi birleştirilmiş olabilirse sayfa -> harfe bitişik tireyle biten satırların sonu; heads: bkz. anchors."""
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
    changes = differences([ln for lines in texts for ln in lines], b, heads)
    for i, j, miss, extra in changes:
        page = pages[max(0, bisect.bisect_right(starts, i) - 1)]
        for t in sorted(left[page], key=len, reverse=True):
            if t in miss:               # atılan satır başvuruda gövdenin arasındaymış
                miss = miss.replace(t, "", 1)
                left[page].remove(t)
                unfound = [d for d in unfound if d["p"] != page or clean(d["t"], ignore) != t]
        if miss == "-" and not extra and i + 1 in ends and b[j - 1:j].isalpha() and b[j:j + 1].islower():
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

    def intact(page):
        """Sayfanın satırları Markdown'da eksiksiz, yalnız başka sırada mı? Değişiklik sayfa sınırına dayanıyorsa komşu
        sayfayla birlikte bakılır."""
        if page not in shuffled:
            return False

        def cut(at):                    # sayfa sınırının b'deki yeri
            n = bisect.bisect_left(changes, (at,))
            i, j, miss, extra = changes[n - 1] if n else (0, 0, "", "")
            if at in (0, total):
                return len(b) if at else 0
            if n and i + len(miss) >= at or n < len(changes) and changes[n][0] == at:
                return None
            return at - i - len(miss) + j + len(extra)

        first = last = pages.index(page)
        while (begin := cut(starts[first])) is None:
            first -= 1
        while (end := cut([*starts, total][last + 1])) is None:
            last += 1
        return reordered(b[begin:end], [ln for lines in texts[first:last + 1] for ln in lines])

    moved = cancel_moved(diffs, b, intact)
    diffs = [d for d in diffs if d["miss"] or d["extra"]]
    net = collections.Counter()
    for (number, _), n in breaks.items():
        net[number] += n
    return {"a": total, "diffs": diffs, "moved": moved, "loss": sum(len(d["miss"]) + len(d["extra"]) for d in diffs),
            "joined": joined, "hyphens": deleted, "removed": removed, "unfound": unfound,
            "unseen": collections.Counter({k: n for k, n in breaks.items() if n > 0 and net[k[0]] > 0})}      # silinmiş, MD'de de yok
