"""PDF'ten konumlu ve stilli metin çıkaran motor.

Dosyayı PDFium (BSD/Apache) çözer; harfleri satır parçalarına toplamak, stili belirlemek ve
PDFium'un atladığı ya da değiştirdiği harfleri geri getirmek bu modülün işidir.

    with Document("belge.pdf") as doc:
        for page in doc.pages():
            for piece in page.pieces: ...

Koordinatlar punto cinsindendir; başlangıç noktası, sayfanın göründüğü yöndeki sol üst köşesidir.
"""
import atexit, collections, ctypes, functools, io, math, os, re, threading

import pypdfium2 as pdfium
import pypdfium2.raw as c

__version__ = "0.1.0"
__all__ = ["Document", "Page", "PdfError"]

BOLD_NAME = re.compile(r"bold|black|heavy|semibd|demi(?!r)|kal.{0,2}n\b|(?:^|-)medi(?:$|[^u])"
                       r"|^(?:cm|sf|lm|ec)[a-z]*bx|[-,]bd", re.I)
ITAL_NAME = re.compile(r"ital|obli|slant|e[gğ]ik", re.I)
TEXT_FIELDS = (c.FPDF_FORMFIELD_TEXTFIELD, c.FPDF_FORMFIELD_COMBOBOX, c.FPDF_FORMFIELD_LISTBOX)
LINE_HYPHEN = 2         # PDFium satır sonundaki '-' ve yumuşak tireyi bu koda çevirir
SPACE_GAP, BREAK_GAP = 0.15, 0.8        # punto oranı: sözcük arası boşluk, yeni parça


class PdfError(Exception):
    """reason: 'password' ya da 'broken'."""

    def __init__(self, reason, detail=""):
        super().__init__(detail or reason)
        self.reason = reason


class Page:
    """pieces: aynı taban çizgisinde kesintisiz duran metin parçaları.

    Her parça {"x0","y0","x1","y1","base","size","spans"}; her span {"text","size","font","bold","ital"}.
    rotated: yatay olmayan metinler. images: [(sayfanın kapladığı oranı, kimliği)]; aynı görsel her sayfada aynı
    kimliği taşır. hidden: görünmez basılmış harflerin oranı (taranmış sayfanın OCR katmanı). grids: çizgili
    tablo sayısı. broken: sayfa bozuk olduğu için okunamadı; öbür alanlar boştur, boyutu A4 varsayılır.
    """
    __slots__ = ("number", "width", "height", "pieces", "rotated", "images", "hidden", "grids", "broken")


def _fast(name, *args):
    """Harf başına çağrılan işlevler: pypdfium2'nin tür sarmalayıcısı yerine çıplak işaretçi."""
    ret = ctypes.c_void_p if name == "FPDFText_GetTextObject" else ctypes.c_uint
    return ctypes.CFUNCTYPE(ret, ctypes.c_void_p, ctypes.c_int, *args)(ctypes.cast(getattr(c, name), ctypes.c_void_p).value)


_unicode, _object = _fast("FPDFText_GetUnicode"), _fast("FPDFText_GetTextObject")
_origin = _fast("FPDFText_GetCharOrigin", ctypes.c_void_p, ctypes.c_void_p)
_box = _fast("FPDFText_GetLooseCharBox", ctypes.c_void_p)


def _address(ptr):
    return ctypes.cast(ptr, ctypes.c_void_p).value


_LOCK = threading.RLock()       # PDFium aynı anda tek iş parçacığında çalışabilir; ayrı süreçler birbirini beklemez
if hasattr(os, "register_at_fork"):     # başka iş parçacığı kilidi tutarken çatallanan süreç onu hiç alamazdı
    os.register_at_fork(before=_LOCK.acquire, after_in_parent=_LOCK.release, after_in_child=_LOCK.release)


def _guarded(method):
    """PDFium'a dokunan işlev: iş parçacıklarını sıraya sokar, kapatılmış belgede açık bir hata verir."""
    @functools.wraps(method)
    def call(self, *args, **kwargs):
        with _LOCK:
            if self._pdf.raw is None:
                raise ValueError("belge kapatılmış")
            return method(self, *args, **kwargs)
    return call


class Document:
    """Yolu verilen PDF. Dosya PDF olarak açılamazsa PdfError yükseltir. Sayfa numaraları 1'den başlar.

    truncated: dosyanın sonu eksik (yarım inmiş olabilir)."""

    def __init__(self, path):
        with _LOCK:
            self._load_file(os.path.abspath(os.path.expanduser(path)))

    def _load_file(self, path):
        try:
            self._pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            raise PdfError("password" if "password" in str(exc).lower() else "broken", str(exc)) from exc
        atexit.unregister(_LOCK.acquire)        # çıkışta pypdfium2'nin temizliğinden önce: süren okuma biter,
        atexit.register(_LOCK.acquire)          # arka plandaki iş parçacığı yenisine başlayamaz
        # Form ortamı yalnız alanın değerini okumak içindir. Sayfa onunla açılırsa PDFium, NeedAppearances işaretli
        # belgede alanın hazır görünümünü yeniden çizer ve yazı tipinde bulamadığı "İ", "ğ", "ı" harflerini siler.
        self._pdf.init_forms()
        self._form, self._values = self._pdf.formenv, {}
        self._fonts, self._redraw, self._path, self._sheet = {}, None, path, None
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 2048))
            self.truncated = b"%%EOF" not in f.read()       # PDFium yarım inmiş dosyayı da sessizce onarır

    @_guarded
    def __len__(self):
        return len(self._pdf)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with _LOCK:
            self._drop_sheet()
            self._pdf.close()

    def _drop_sheet(self):
        """Son okunan sayfanın kopyasını kapatır. Yazı tipleri de onunla gider; adresleri yenilerine verilebilir."""
        if self._sheet is not None:
            self._sheet.close()
            self._sheet = None
            self._fonts.clear()

    def __del__(self):
        if hasattr(self, "_pdf"):       # kapatılmadan bırakılan belge de sırasını bekler
            self.close()

    @property
    @_guarded
    def metadata(self):
        return {key.lower(): _string(c.FPDF_GetMetaText, self._pdf.raw, key.encode()) for key in self._pdf.METADATA_KEYS}

    @_guarded
    def toc(self):
        """Yer imleri: [(düzey, başlık, sayfa)]. Sayfası olmayanlar atlanır."""
        out = []
        for mark in self._pdf.get_toc(max_depth=30):
            dest = mark.get_dest()
            index = dest.get_index() if dest else None
            if index is not None:
                out.append((mark.level + 1, _string(c.FPDFBookmark_GetTitle, mark.raw).strip(), index + 1))
        return out

    def pages(self, first=1, last=None, grids=False):
        """first ile last arasındaki sayfalar (ikisi de dahil), sırayla."""
        for number in range(first, (len(self) if last is None else last) + 1):
            yield self.page(number, grids)

    @_guarded
    def page(self, number, grids=False):
        """Bir sayfanın metni. grids: çizgili tabloları da say. Olmayan sayfa IndexError yükseltir."""
        out = Page()
        out.number, out.pieces, out.rotated, out.images, out.hidden, out.grids = number, [], [], [], 0, 0
        out.width, out.height, out.broken = 595.0, 842.0, False
        try:
            page = self._load(number)
        except pdfium.PdfiumError:
            out.broken = True       # boş döner, belge okunmaya devam eder
            return out
        try:
            view = _View(page)
            out.width, out.height = view.width, view.height
            leaves = list(_leaves(page.raw, c.FPDFPage_CountObjects, c.FPDFPage_GetObject))
            out.images = [_image(o, view, form) for o, kind, form in leaves if kind == c.FPDF_PAGEOBJ_IMAGE]
            if grids:
                out.grids = _count_grids(view, [(o, form) for o, kind, form in leaves if kind == c.FPDF_PAGEOBJ_PATH])
            texts = [o for o, kind, _ in leaves if kind == c.FPDF_PAGEOBJ_TEXT]
            unseen = {_address(o) for o in texts if c.FPDFTextObj_GetTextRenderMode(o) == c.FPDF_TEXTRENDERMODE_INVISIBLE}
            chars = self._chars(page, texts) + self._values[number]
            out.hidden = sum(ch[5] in unseen for ch in chars) / max(1, len(chars))
            out.pieces, out.rotated = _assemble(chars, view)
            cuts = _cuts(out.pieces)
            if cuts:
                out.pieces, out.rotated = _assemble(chars, view, cuts)
        finally:
            page.close()
        return out

    def _open(self, number):
        """Sayfayı form ortamına bağlamadan açar (bkz. _load_file)."""
        if not 1 <= number <= len(self._pdf):
            raise IndexError(f"sayfa {number} yok; belge {len(self._pdf)} sayfa")
        self._pdf.formenv = None
        try:
            return self._pdf[number - 1]
        finally:
            self._pdf.formenv = self._form

    def _load(self, number):
        """Sayfayı açar. Form alanları ve notlar (damga, serbest metin) sayfada görünür ama sayfa içeriğinde değildir;
        varsa sayfanın bellekteki kopyasında içeriğe katılırlar."""
        self._drop_sheet()
        page, drawn, first = self._open(number), False, number not in self._values
        bare = self._undrawn(page) if self._form and first else ()
        if bare:                        # PDFium bunları ancak sayfa bir kez form ortamıyla açılınca tanır
            page.close()
            self._pdf[number - 1].close()
            page = self._open(number)
            for i in bare:              # türü artık bellidir; çizilende "İ", "ğ", "ı" yoktur, değeri _value yazar
                note = c.FPDFPage_GetAnnot(page.raw, i)
                if c.FPDFAnnot_GetFormFieldType(self._form, note) in TEXT_FIELDS:
                    c.FPDFAnnot_SetAP(note, c.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None)
                c.FPDFPage_CloseAnnot(note)
        values, turn = self._values.setdefault(number, []), page.get_rotation() // 90 % 4
        for i in range(c.FPDFPage_GetAnnotCount(page.raw)):
            note = c.FPDFPage_GetAnnot(page.raw, i)
            flags = c.FPDFAnnot_GetFlags(note)
            if flags & c.FPDF_ANNOT_FLAG_NOVIEW:        # Flatten yalnız "gizli" işaretine bakar, "ekranda gösterme"yi katardı
                c.FPDFAnnot_SetFlags(note, flags | c.FPDF_ANNOT_FLAG_HIDDEN)
            if first:
                values += self._value(note, i, turn)
            # görünümü olan her not ekranda çizilir, türü ne olursa olsun; açılır pencereyi Flatten kendisi atlar
            drawn |= c.FPDFAnnot_GetAP(note, c.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None, 0) > 2
            c.FPDFPage_CloseAnnot(note)
        if drawn:
            # Flatten sayfanın sözlüğünü değiştirir: ağaçtan miras alınan yazı tiplerini ve kutuyu örter, sayfaların
            # ortak kullandığı içeriğe yazar. Kopyada miras alınanlar sayfanın kendisindedir, ortak olan da ayrılır.
            box = page.get_bbox()
            self._sheet = _single(self._pdf, number - 1)
            page.close()
            page = self._sheet[0]
            page.set_mediabox(*box)
            page.set_cropbox(*box)
            c.FPDFPage_Flatten(page.raw, c.FLAT_NORMALDISPLAY)
            page.close()
            page = self._sheet[0]
        return page

    def _stale(self):
        """Belge alanların kayıtlı görünümünü eski sayıyor mu (NeedAppearances)? Okur, değeri yeniden çizer."""
        if self._redraw is None:
            copy = io.BytesIO()
            self._pdf.save(copy)        # PDFium'da sorgusu yoktur; ama kaydederken sözlükleri açık yazar
            self._redraw = b"/NeedAppearances true" in copy.getvalue()
        return self._redraw

    def _undrawn(self, page):
        """AcroForm/Fields'te yazılı olmayan, görünümsüz bir alan varsa: sayfadaki bütün görünümsüz alanların sırası."""
        found, bare = False, []
        for i in range(c.FPDFPage_GetAnnotCount(page.raw)):
            note = c.FPDFPage_GetAnnot(page.raw, i)
            if c.FPDFAnnot_GetSubtype(note) == c.FPDF_ANNOT_WIDGET \
                    and c.FPDFAnnot_GetAP(note, c.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None, 0) <= 2:
                bare.append(i)
                found |= c.FPDFAnnot_GetFormFieldType(self._form, note) == -1
            c.FPDFPage_CloseAnnot(note)
        return bare if found else []

    def _value(self, note, i, turn):
        """Görünümü kaydedilmemiş ya da eskimiş metin ve seçim alanının değeri, _read'in verdiği harfler biçiminde."""
        form, unseen = self._form, c.FPDF_ANNOT_FLAG_HIDDEN | c.FPDF_ANNOT_FLAG_NOVIEW
        free = c.FPDFAnnot_GetSubtype(note) == c.FPDF_ANNOT_FREETEXT        # görünümsüzse metni Contents'tedir
        if c.FPDFAnnot_GetFlags(note) & unseen or not free and (not form or c.FPDFAnnot_GetSubtype(note) != c.FPDF_ANNOT_WIDGET):
            return []
        # Fields'te yazılı olmayan alanın türünü PDFium bilmez (-1). Değeri dizgeyse metin ya da seçim alanıdır; sayfa form
        # ortamıyla açılsa türü öğrenilirdi, ama PDFium o zaman düğme yazılarını da yeniden çizip "ı", "ş", "ğ"yi silerdi.
        lost = not free and c.FPDFAnnot_GetFormFieldType(form, note) == -1 and self._stale() \
            and c.FPDFAnnot_GetValueType(note, b"V") == c.FPDF_OBJECT_STRING
        if not free and not lost and c.FPDFAnnot_GetFormFieldType(form, note) not in TEXT_FIELDS:
            return []
        bits = ctypes.c_float()
        if not free and (c.FPDFAnnot_GetNumberValue(note, b"Ff", bits) and int(bits.value) if lost
                         else c.FPDFAnnot_GetFormFieldFlags(form, note)) & 1 << 13:
            return []                   # parola alanı
        drawn = re.search(r"T[jJ]\b|[)>]\s*['\"]|/\S+\s+Do\b", _string(c.FPDFAnnot_GetAP, note, c.FPDF_ANNOT_APPEARANCEMODE_NORMAL))
        if drawn and (free or not self._stale()) or free and c.FPDFAnnot_HasKey(note, b"AP"):
            return []
        rect = c.FS_RECTF()
        c.FPDFAnnot_GetRect(note, rect)
        x0, x1, y0, y1 = sorted((rect.left, rect.right)) + sorted((rect.bottom, rect.top))
        if min(x1 - x0, y1 - y0) < 1:
            return []                   # sıfır boyutlu alan sayfada görünmez
        wide, high = (y1 - y0, x1 - x0) if turn % 2 else (x1 - x0, y1 - y0)
        points = re.search(r"(\d*\.?\d+|\d+\.)\s+Tf\b", _string(c.FPDFAnnot_GetStringValue, note, b"DA"))   # GetFontSize bu sayfada 0 verir
        points = float(points[1]) if points else 0
        # V seçeneğin kodudur ("34"); görünen, adıdır. Liste kutusunda seçili olanla birlikte kutuya sığanlar görünür.
        listed = not free and c.FPDFAnnot_GetFormFieldType(form, note) == c.FPDF_FORMFIELD_LISTBOX
        options = [k for k in range(0 if free or lost else c.FPDFAnnot_GetOptionCount(form, note))
                   if c.FPDFAnnot_IsOptionSelected(form, note, k) or listed and (k + 1) * (points or 10) <= high]
        rows = [_string(lambda *to: c.FPDFAnnot_GetOptionLabel(form, note, k, *to)) for k in options] \
            or (_string(c.FPDFAnnot_GetStringValue, note, b"Contents" if free else b"V") if free or lost
                else _string(c.FPDFAnnot_GetFormFieldValue, form, note)).splitlines()
        rows = [row for row in rows if row.strip()]
        if drawn:                       # eskimiş görünüm; alan boşaltılmışsa da eski değer sayfaya girmez
            c.FPDFAnnot_SetAP(note, c.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None)
        step = high / max(1, len(rows))
        size = min(points, 1.2 * step) or max(4, min(10, 0.7 * step))
        out, way = [], ((1, 0), (0, 1), (-1, 0), (0, -1))[turn]
        cx, cy = ((x0, y1), (x0, y0), (x1, y0), (x1, y1))[turn]          # görünen sol üst köşe
        style = (size, ("", False, False, 0.8, -0.2), way)
        for n, row in enumerate(rows):
            down, pace = (n + 0.5) * step + 0.35 * size, min(0.5 * size, wide / (len(row) + 1))
            for k, ch in enumerate(row, 1):
                x, y = cx + way[0] * k * pace + way[1] * down, cy + way[1] * k * pace - way[0] * down
                ex, ey = x + way[0] * pace, y + way[1] * pace
                box = (min(x, ex), min(y, ey), max(x, ex) + abs(way[1]), max(y, ey) + abs(way[0]))
                out.append([ord(ch), x, y, box, style, ("alan", i)])
        return out

    @_guarded
    def is_blank(self, number, margin=0.12):
        """Sayfanın üst ve alt kenar kuşağı dışında görünen bir şey yok mu? Okunamayan sayfaya boş denmez."""
        try:
            page = self._load(number)       # dolu form alanı ancak içeriğe katılınca çizilir
        except pdfium.PdfiumError:
            return False
        view = _View(page)
        fields = [view.point(ch[1], ch[2])[1] / view.height for ch in self._values[number]]      # görünümsüz alanlar
        bitmap = page.render(scale=0.5, grayscale=True)
        cut = int(bitmap.height * margin)
        rows = bytes(bitmap.buffer)[cut * bitmap.stride:(bitmap.height - cut) * bitmap.stride]
        inked = {b for i in range(0, len(rows), bitmap.stride) for b in set(rows[i:i + bitmap.width])}
        page.close()
        return len(inked) <= 1 and not any(margin < y < 1 - margin for y in fields)

    @_guarded
    def save_visible(self, path):
        """Sayfa kutusu görünen alana indirilmiş kopya yazar; hiçbir sayfa kesilmemişse yazmaz ve False döner."""
        cropped, copy = False, pdfium.PdfDocument(self._path)       # okunan sayfalar bellekte değişmiştir
        try:
            for index in range(len(copy)):
                try:
                    page = copy[index]
                except pdfium.PdfiumError:
                    continue
                box, sheet = page.get_bbox(), [ctypes.c_float() for _ in range(4)]
                known = c.FPDFPage_GetMediaBox(page.raw, *sheet)
                if not known:           # kutu sayfa ağacındadır; PDFium onu sayfanın kopyasına yazar
                    single = _single(copy, index)
                    leaf = single[0]
                    # PDFium kutuyu ağaçta bulamazsa Letter sayar. Sayfaya dokunulmaz: başvuru metni bu yanlışı
                    # paylaşırsa Letter'ın dışında kalan satırların kaybı görünmez.
                    known = c.FPDFPage_GetMediaBox(leaf.raw, *sheet) and leaf.get_bbox() == box
                    single.close()
                if known and any(abs(a - b.value) > 0.5 for a, b in zip(box, sheet)):
                    page.set_mediabox(*box)
                    cropped = True
            if cropped:                 # şifreli belgenin kopyası şifresiz yazılır; PDFium kimi kopyada anahtarı yitirir
                copy.save(path, flags=c.FPDF_REMOVE_SECURITY)
        finally:
            copy.close()
        return cropped

    def _font(self, obj):
        font = c.FPDFTextObj_GetFont(obj)
        key = _address(font)
        if key not in self._fonts:
            buf = ctypes.create_string_buffer(256)
            c.FPDFFont_GetBaseFontName(font, buf, 256)
            name = re.sub(r"^[A-Z]{6}\+", "", buf.value.decode("utf-8", "replace"))
            flags, up, down = max(0, c.FPDFFont_GetFlags(font)), ctypes.c_float(), ctypes.c_float()
            c.FPDFFont_GetAscent(font, 1.0, up)
            c.FPDFFont_GetDescent(font, 1.0, down)
            asc, desc = up.value, down.value
            if not 0.3 < asc < 2 or not -1 < desc <= 0:
                asc, desc = 0.8, -0.2
            self._fonts[key] = (name, bool(flags & 1 << 18 or BOLD_NAME.search(name)),
                                bool(flags & 1 << 6 or ITAL_NAME.search(name)), asc, desc)
        return self._fonts[key]

    def _style(self, text, i, ptr):
        """Harfin nesnesine ait (punto, yazı tipi bilgisi, yön). Bir nesnenin tüm harflerinde aynıdır."""
        m = c.FS_MATRIX()
        c.FPDFText_GetMatrix(text, i, m)
        size = c.FPDFText_GetFontSize(text, i)
        norm = math.copysign(math.hypot(m.a, m.b) or 1, size)       # eksi punto yazıyı ters çevirir
        size = abs(size) * math.sqrt(abs(m.a * m.d - m.b * m.c))
        return (size, self._font(ctypes.cast(ptr, c.FPDF_PAGEOBJECT)), (m.a / norm, m.b / norm))

    def _read(self, text):
        """[harf, x, y, sağ ucun x ve y'si, stil, nesne] — PDF koordinatlarında, içerik sırasında."""
        out, last, style = [], None, None
        x, y, box = ctypes.c_double(), ctypes.c_double(), c.FS_RECTF()
        px, py, pb = ctypes.byref(x), ctypes.byref(y), ctypes.byref(box)
        raw = _address(text)
        for i in range(c.FPDFText_CountChars(text)):
            ptr = _object(raw, i)
            if not ptr:
                continue            # PDFium'un eklediği boşluk ya da satır sonu
            if ptr != last:
                last, style = ptr, self._style(text, i, ptr)
            code = _unicode(raw, i)
            if 0xDC00 <= code < 0xE000 and out and 0xD800 <= out[-1][0] < 0xDC00:
                out[-1][0] = 0x10000 + (out[-1][0] - 0xD800 << 10) + code - 0xDC00
                continue            # PDFium matematik harfi ve emojiyi iki yarım kod olarak verir
            _origin(raw, i, px, py)
            _box(raw, i, pb)
            out.append([code, x.value, y.value, (box.left, box.bottom, box.right, box.top), style, ptr])
        return out

    def _chars(self, page, objects):
        text = c.FPDFText_LoadPage(page.raw)
        try:
            chars = self._read(text)
        finally:
            c.FPDFText_ClosePage(text)
        ends = [i for i, ch in enumerate(chars) if i + 1 == len(chars) or chars[i + 1][5] != ch[5]
                and abs(chars[i + 1][2] - ch[2]) + abs(chars[i + 1][1] - ch[1]) > 0.8 * ch[4][0]]
        # PDFium satır sonundaki boşluğu siler, tireyi değiştirir, kimi nesneyi atlar. Doğrusu, nesne tek
        # başına okununca görülür: sayfadaki öteki metinler geçici olarak kapatılır.
        for o in objects:
            c.FPDFPageObj_SetIsActive(o, False)
        after = collections.defaultdict(list)       # harf sırası -> arkasına eklenecekler
        for i in ends:
            ch = chars[i]
            if ch[0] != 32 and self._last_code(page, ch[5]) == 32:
                after[i].append([32, (ch[3][2] if ch[4][2][0] > 0.9 else ch[1]), ch[2], ch[3], ch[4], ch[5]])
        for ch in chars:
            if ch[0] == LINE_HYPHEN:
                codes = [k[0] for k in self._alone(page, ctypes.cast(ch[5], c.FPDF_PAGEOBJECT))]
                ch[0] = next((k for k in reversed(codes) if k in (0x2D, 0xAD)), 0x2D)
        final = {ch[5]: i for i, ch in enumerate(chars)}
        for ch, place in self._recover(page, objects, final, chars):
            after[place].append(ch)
        if not after:
            return chars
        out = after.pop(-1, [])
        for i, ch in enumerate(chars):
            out.append(ch)
            out += after.get(i, ())
        return out

    def _last_code(self, page, ptr):
        obj = ctypes.cast(ptr, c.FPDF_PAGEOBJECT)
        c.FPDFPageObj_SetIsActive(obj, True)
        text = c.FPDFText_LoadPage(page.raw)
        count = c.FPDFText_CountChars(text)
        code = c.FPDFText_GetUnicode(text, count - 1) if count > 0 else 0
        c.FPDFText_ClosePage(text)
        c.FPDFPageObj_SetIsActive(obj, False)
        return code

    def _alone(self, page, obj):
        c.FPDFPageObj_SetIsActive(obj, True)
        text = c.FPDFText_LoadPage(page.raw)
        try:
            return self._read(text)
        finally:
            c.FPDFText_ClosePage(text)
            c.FPDFPageObj_SetIsActive(obj, False)

    def _recover(self, page, objects, final, chars):
        """PDFium'un atladığı metin nesneleri: [(harf, içerik sırasında önündeki harfin yeri)].

        PDFium, genişliği sıfır çıkan nesneyi okumaz. Gömülü olmayan yazı tipinin yerine konan tipte
        harf yoksa ("İ", "ş", "ğ") genişlik sıfırdır. Nesneye kontur verilince sınırları genişler ve
        okunur. Kalın görünsün diye üst üste basılmış harfler de atlananlar arasındadır; onlar
        yerlerindeki eşlerinden tanınır ve eklenmez.
        """
        out, place, spots = [], -1, collections.defaultdict(list)
        for ch in chars:
            spots[ch[0]].append(ch)
        told = set().union(*(_labels(o) for o in objects if _address(o) in final))
        for o in objects:
            if (at := final.get(_address(o))) is not None:
                place = at
                continue
            labels = _labels(o)
            if labels & told:
                continue                # etiketin metni ilk nesnesiyle okundu
            told |= labels
            c.FPDFTextObj_SetTextRenderMode(o, c.FPDF_TEXTRENDERMODE_STROKE)
            c.FPDFPageObj_SetStrokeWidth(o, 1.0)
            c.FPDFPageObj_Transform(o, 1, 0, 0, 1, 0, 0)
            new = [ch for ch in self._alone(page, o) if ch[0] and not any(
                abs(ch[1] - k[1]) + abs(ch[2] - k[2]) < 0.15 * ch[4][0] for k in spots[ch[0]])]
            for ch in new:              # nesnenin kendi harfleri birbirinin eşi sayılmaz
                out.append((ch, place))
                spots[ch[0]].append(ch)
        return out


def _single(pdf, index):
    """Sayfanın tek sayfalık belge olarak kopyası; sayfa ağacından miras alınanlar sayfanın kendisine yazılır."""
    single = pdfium.PdfDocument.new()
    single.import_pages(pdf, [index])
    return single


class _View:
    """PDF koordinatını (sol alt, döndürülmemiş) görünen sayfanın koordinatına çevirir."""

    def __init__(self, page):
        left, bottom, right, top = page.get_bbox()
        self.turn = page.get_rotation() // 90 % 4
        self.left, self.bottom, self.w, self.h = left, bottom, right - left, top - bottom
        self.width, self.height = (self.h, self.w) if self.turn % 2 else (self.w, self.h)

    def point(self, x, y):
        x, y = x - self.left, y - self.bottom
        if self.turn == 0:
            return x, self.h - y
        return ((y, x), (self.w - x, y), (self.h - y, self.w - x))[self.turn - 1]

    def direction(self, dx, dy):
        """Yazı yönü; (1, 0) soldan sağa yatay metindir."""
        return ((dx, -dy), (dy, dx), (-dx, dy), (-dy, -dx))[self.turn]


def _string(get, *args):
    """PDFium'un UTF-16 metin veren işlevini okur; yarım kalmış harf hataya yol açmaz."""
    size = get(*args, None, 0)
    buf = ctypes.create_string_buffer(size + 2)
    get(*args, ctypes.cast(buf, ctypes.POINTER(c.FPDF_WCHAR)), size)
    return buf.raw[:max(0, size - 2)].decode("utf-16-le", "replace")


def _leaves(container, count, get, form=pdfium.PdfMatrix()):
    """Sayfadaki nesneler, içine alınmış (form) nesnelerin içindekilerle: (nesne, türü, sayfaya taşıyan matris)."""
    for i in range(count(container)):
        obj = get(container, i)
        kind = c.FPDFPageObj_GetType(obj)
        if kind == c.FPDF_PAGEOBJ_FORM:
            m = c.FS_MATRIX()
            c.FPDFPageObj_GetMatrix(obj, m)
            yield from _leaves(obj, c.FPDFFormObj_CountObjects, c.FPDFFormObj_GetObject,
                               pdfium.PdfMatrix.from_raw(m).multiply(form))
        else:
            yield obj, kind, form


def _labels(obj):
    """Nesnenin ActualText etiketleri: metnin asıl yazımı. Aynı etiketi birkaç nesne paylaşabilir."""
    marks = [c.FPDFPageObj_GetMark(obj, i) for i in range(c.FPDFPageObj_CountMarks(obj))]
    size = ctypes.c_ulong()         # boş etiketi PDFium saymaz, harfleri nesne nesne okur
    return {_address(m) for m in marks if c.FPDFPageObjMark_GetParamValueType(m, b"ActualText") == c.FPDF_OBJECT_STRING
            and c.FPDFPageObjMark_GetParamStringValue(m, b"ActualText", None, 0, size) and size.value > 2}


def _image(obj, view, form):
    box = [ctypes.c_float() for _ in range(4)]
    c.FPDFPageObj_GetBounds(obj, *box)
    left, bottom, right, top = form.on_rect(*(v.value for v in box))
    (ax, ay), (bx, by) = view.point(left, bottom), view.point(right, top)
    wide = min(max(ax, bx), view.width) - max(min(ax, bx), 0)
    high = min(max(ay, by), view.height) - max(min(ay, by), 0)
    w, h = ctypes.c_uint(), ctypes.c_uint()
    c.FPDFImageObj_GetImagePixelSize(obj, w, h)
    return (max(0, wide) * max(0, high) / (view.width * view.height or 1),
            (w.value, h.value, c.FPDFImageObj_GetImageDataRaw(obj, None, 0)))


def _cuts(pieces):
    """Bir parçanın içinden başlayan başka parçalar: [(taban çizgisi, x)].

    Dipnot işareti ya da virgül, satırın boş bırakılmış aralığına sonradan basılmış olabilir."""
    rows = collections.defaultdict(list)
    for p in pieces:
        rows[int(p["base"] // 8)].append(p)
    return [(p["base"], p["x0"]) for p in pieces for k in (-1, 0, 1) for q in rows.get(int(p["base"] // 8) + k, ())
            if q["x0"] + 1 < p["x0"] < q["x1"] - 1 and abs(p["base"] - q["base"]) < 0.6 * q["size"]]


def _assemble(chars, view, cuts=()):
    """Harfleri parçalara toplar: taban çizgisi değişince, büyük boşlukta ya da cuts'taki yerde yeni parça başlar."""
    pieces, rotated, cur, span, last_obj, last_style, spot = [], [], None, None, None, None, None
    upright, left, top, right_most, low_most = not view.turn, view.left, view.bottom + view.h, view.width + 1, view.height + 1
    for code, px, py, box, style, obj in chars:
        if style is not last_style:
            last_style = style
            size, (name, bold, ital, asc, desc), way = style
            dx, dy = view.direction(*way)
            level = abs(dx - 1) <= 0.05 and abs(dy) <= 0.05
            asc, desc, wide, broad = asc * size, desc * size, SPACE_GAP * size, BREAK_GAP * size
        if upright:
            x, y, end = px - left, top - py, box[2] - left
        else:
            x, y = view.point(px, py)
            end = max(view.point(box[0], box[1])[0], view.point(box[2], box[3])[0])
        if not (-1 <= x <= right_most and -1 <= y <= low_most):
            continue                # kesim alanı dışındaki metin sayfada görünmez
        if 0 < code < 32 and code != 9:
            continue                # yazı tipinin harf yerine koyduğu denetim karakteri
        text = chr(code) if code and not 0xD800 <= code < 0xE000 else "\ufffd"
        if not level:
            if obj == last_obj:
                rotated[-1] += text
            else:
                rotated.append(text)
            last_obj = obj
            continue
        if cur and spot == (obj, px, py):       # birleşik harf ya da ActualText: tek yere basılmış birkaç harf
            span["text"] += text
            cur["x1"] = max(cur["x1"], end)
            if not text.isspace():
                ink = end
            continue
        spot = (obj, px, py) if box[3] > box[1] else None       # PDFium'un araya koyduğu boşluğun kutusu boştur
        if cur:
            gap = x - cur["x1"]
            # Tarama katmanında satır hafif eğik olabilir; punto değişmişse kayma üst ya da alt simgedir.
            slack = 0.3 if abs(cur["size"] - size) < 0.1 * size else 0.1
            if cuts and not text.isspace() and x - ink > wide \
                    and any(ink - 1 <= at < x and abs(base - y) < 0.6 * size for base, at in cuts):
                gap = broad         # bu aralığa başka bir parça basılmış
        if not cur or not -0.5 * size < gap < broad or abs(y - cur["base"]) >= slack * size:
            span = {"text": text, "size": size, "font": name, "bold": bold, "ital": ital}
            cur = {"x0": x, "y0": y - asc, "x1": end, "y1": y - desc, "base": y, "size": size, "spans": [span]}
            pieces.append(cur)
            ink = end
            continue
        if gap > wide and not text.isspace() and not span["text"][-1].isspace():
            span["text"] += " "
        if span["size"] == size and span["font"] == name:
            span["text"] += text
        else:
            span = {"text": text, "size": size, "font": name, "bold": bold, "ital": ital}
            cur["spans"].append(span)
            cur["y0"], cur["y1"] = min(cur["y0"], y - asc), max(cur["y1"], y - desc)
            cur["size"] = max(cur["size"], size)
        if end > cur["x1"]:
            cur["x1"] = end
        if not text.isspace():
            ink = end
    return pieces, [t.strip() for t in rotated if t.strip()]


def _count_grids(view, paths):
    """Çizgili tablo sayısı: en az üç yatay ve üç dikey çizginin kesiştiği öbekler."""
    lines = []          # (yatay mı, sabit koordinat, baş, son)
    for obj, form in paths:
        m = c.FS_MATRIX()
        c.FPDFPageObj_GetMatrix(obj, m)
        prev = start = None
        for i in range(min(c.FPDFPath_CountSegments(obj), 2000)):
            seg = c.FPDFPath_GetPathSegment(obj, i)
            x, y = ctypes.c_float(), ctypes.c_float()
            c.FPDFPathSegment_GetPoint(seg, x, y)
            point = view.point(*form.on_point(m.a * x.value + m.c * y.value + m.e, m.b * x.value + m.d * y.value + m.f))
            kind = c.FPDFPathSegment_GetType(seg)
            if kind == c.FPDF_SEGMENT_MOVETO:
                start = point
            ends = [(prev, point)] if kind == c.FPDF_SEGMENT_LINETO and prev else []
            if c.FPDFPathSegment_GetClose(seg) and start:
                ends.append((point, start))
            for (ax, ay), (bx, by) in ends:
                level = abs(ay - by) < 1
                at, low, high, long = (ay, *sorted((ax, bx)), view.width) if level else (ax, *sorted((ay, by)), view.height)
                low, high = max(low, 0), min(high, long)        # kesim alanının dışı görünmez, orada kesişim aranmaz
                if (level or abs(ax - bx) < 1) and high - low > 8:
                    lines.append((level, at, low, high))
            prev = point
    across, down = [ln for ln in lines if ln[0]][:1500], [ln for ln in lines if not ln[0]][:1500]
    group = list(range(len(across) + len(down)))

    def find(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    for i, (_, y, x0, x1) in enumerate(across):
        for j, (_, x, y0, y1) in enumerate(down, len(across)):
            if x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2:
                group[find(i)] = find(j)
    sets = collections.defaultdict(lambda: (set(), set()))
    for i, (_, at, *_rest) in enumerate(across + down):
        sets[find(i)][i >= len(across)].add(round(at / 3))
    return sum(len(h) >= 3 and len(v) >= 3 for h, v in sets.values())
