"""PDF'ten konumlu ve stilli metin çıkaran motor.

Dosyayı PDFium (BSD/Apache) çözer; harfleri satır parçalarına toplamak, stili belirlemek ve
PDFium'un atladığı ya da değiştirdiği harfleri geri getirmek bu modülün işidir.

    with Document("belge.pdf") as doc:
        for page in doc.pages():
            for piece in page.pieces: ...

Koordinatlar punto cinsindendir; başlangıç noktası, sayfanın göründüğü yöndeki sol üst köşesidir.
"""
import atexit, bisect, collections, ctypes, functools, hashlib, io, itertools, math, operator, os, re, struct, threading, unicodedata

import pypdfium2 as pdfium
import pypdfium2.raw as c

__version__ = "0.5.1"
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
    rotated: yatay olmayan metinler. images: [(sayfanın kapladığı oranı, kimliği)]; kimlik alınamazsa None.
    hidden: görünmez basılmış harflerin oranı (taranmış sayfanın OCR katmanı). grids: çizgili
    tablo adayı sayısı. grid_bounds: adayların alanı [(x0, y0, x1, y1), ...].
    column_barriers: sütunları ayırırken bölünmemesi gereken çizim alanları.
    horizontal_rules: görünür, kesilmemiş yatay çizgiler [(y, x0, x1), ...].
    grid_boxes: tam ızgaraların sütun ve satır sınırları [(xs, ys), ...], artan sırada.
    merged_grids: yalnız birleşimli tablolar [(xs, ys, spans), ...]. spans sözlüğü her birleşimin
    sol üst (satır, sütun) konumunu (satır sayısı, sütun sayısı) ile eşler. Konumlar sıfırdan başlar.
    broken: sayfa bozuk olduğu için okunamadı; öbür alanlar boştur, boyutu A4 varsayılır.
    """
    __slots__ = ("number", "width", "height", "pieces", "rotated", "images", "hidden", "grids",
                 "grid_bounds", "grid_boxes", "merged_grids", "horizontal_rules", "column_barriers", "broken")


def _bare(name, ret=None, *args):
    """Harf ve nesne başına çağrılan işlev: pypdfium2'nin tür denetimi yapılmaz, GIL bırakılıp geri alınmaz.

    args verilmezse sayılar C int olarak gider; adres tamsayı değil, ctypes nesnesi olmalıdır."""
    return ctypes.PYFUNCTYPE(ret, *args)(ctypes.cast(getattr(c, name), ctypes.c_void_p).value)


_count = _bare("FPDFText_CountChars", ctypes.c_int)
_unicode = _bare("FPDFText_GetUnicode", ctypes.c_uint)
_bulk = _bare("FPDFText_GetText", ctypes.c_int)
_owner = _bare("FPDFText_GetTextObject", ctypes.c_void_p)
_origin = _bare("FPDFText_GetCharOrigin")
_box = _bare("FPDFText_GetLooseCharBox")
_matrix = _bare("FPDFText_GetMatrix")
_points = _bare("FPDFText_GetFontSize", ctypes.c_double)
_font_of = _bare("FPDFTextObj_GetFont", ctypes.c_void_p, ctypes.c_void_p)
_mode = _bare("FPDFTextObj_GetTextRenderMode", ctypes.c_int)
_page_object = _bare("FPDFPage_GetObject", c.FPDF_PAGEOBJECT)
_form_object = _bare("FPDFFormObj_GetObject", c.FPDF_PAGEOBJECT, ctypes.c_void_p, ctypes.c_ulong)
_kind = _bare("FPDFPageObj_GetType", ctypes.c_int)
_activate = _bare("FPDFPageObj_SetIsActive")
_count_marks = _bare("FPDFPageObj_CountMarks", ctypes.c_int)
_segment = _bare("FPDFPath_GetPathSegment", c.FPDF_PATHSEGMENT)
_segment_kind = _bare("FPDFPathSegment_GetType", ctypes.c_int)
_segment_point = _bare("FPDFPathSegment_GetPoint")
_segment_closes = _bare("FPDFPathSegment_GetClose", ctypes.c_int)

# Harf başına yeniden ayrılmayan bellek; _LOCK altında kullanılır. Bir harfin yeri: x, y, kutunun solu, üstü, sağı, altı.
_MEMORY, _place = ctypes.create_string_buffer(32), struct.Struct("2d4f").unpack_from
_X, _Y, _BOX = (ctypes.byref(_MEMORY, at) for at in (0, 8, 16))


def _address(ptr):
    return ctypes.addressof(ptr.contents)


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


def has_eof(stream):
    """PDFium yarım belgeyi sessizce onarabilir. Son satırdaki işaret önceki kayda ait olmamalı."""
    end = stream.seek(0, os.SEEK_END)
    while end:
        start = max(0, end - 2048)
        stream.seek(start)
        tail = stream.read(end - start).rstrip(b"\x00\t\n\f\r ")
        if not start or len(tail) >= 6:       # en az bir satır sonu ve %%EOF
            return re.search(rb"[\r\n][ \t]*%%EOF\Z", tail) is not None
        end = start + len(tail)              # boşluklar işareti iki okuma arasına taşımış olabilir
    return False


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
        self._fonts, self._styles, self._redraw, self._path, self._sheet = {}, {}, None, path, None
        self._drawn, self._scratch = {}, None      # _drawn: sayfa -> görünümü kayıtlı notu var mı
        with open(path, "rb") as f:
            self.truncated = not has_eof(f)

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
            if self._scratch is not None:
                self._scratch.close()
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

    def pages(self, first=1, last=None, grids=False, *, table_gaps=False):
        """first ile last arasındaki sayfalar (ikisi de dahil), sırayla."""
        for number in range(first, (len(self) if last is None else last) + 1):
            yield self.page(number, grids, table_gaps=table_gaps)

    @_guarded
    def page(self, number, grids=False, *, table_gaps=False):
        """Bir sayfanın metni. Olmayan sayfa IndexError yükseltir.

        grids ile çizgili tabloları say, hücre sınırlarını ve birleşimleri bul.
        table_gaps ile yatay çizgili sayfalarda geniş sözcük aralarını da kaydet.
        Parçanın isteğe bağlı gaps listesi (span sırası, karakter kesimi, sol
        sözcüğün bitişi, sağ sözcüğün başlangıcı) tutar. Metin değişmez.
        """
        out = Page()
        out.number, out.pieces, out.rotated, out.images, out.hidden, out.grids = number, [], [], [], 0, 0
        out.grid_bounds, out.grid_boxes, out.merged_grids, out.horizontal_rules = [], [], [], []
        out.column_barriers = []
        out.width, out.height, out.broken = 595.0, 842.0, False
        try:
            page = self._load(number)
        except pdfium.PdfiumError:
            out.broken = True       # boş döner, belge okunmaya devam eder
            return out
        try:
            view = _View(page)
            out.width, out.height = view.width, view.height
            leaves = list(_leaves(page.raw, c.FPDFPage_CountObjects, _page_object))
            out.images = [_image(o, view, form) for o, kind, form in leaves if kind == c.FPDF_PAGEOBJ_IMAGE]
            if grids:
                paths = [(o, form) for o, kind, form in leaves if kind == c.FPDF_PAGEOBJ_PATH]
                (out.grid_bounds, out.grid_boxes, out.merged_grids, out.horizontal_rules,
                 out.column_barriers) = _grids(view, paths)
                out.grids = len(out.grid_bounds)
            texts = [o for o, kind, _ in leaves if kind == c.FPDF_PAGEOBJ_TEXT]
            unseen = {_address(o) for o in texts if _mode(o) == c.FPDF_TEXTRENDERMODE_INVISIBLE}
            chars = self._chars(page, texts)
            for column, extra in zip(chars, zip(*self._values[number])):
                column += extra
            out.hidden = sum(ptr in unseen for ptr in chars[3]) / max(1, len(chars[3])) if unseen else 0.0
            if not view.turn:
                chars = _attach_accents(chars, unseen, view)
            gaps = table_gaps and len(out.horizontal_rules) >= 3
            out.pieces, out.rotated = _assemble(chars, view, gaps=gaps)
            cuts = _cuts(out.pieces)
            if cuts:
                out.pieces, out.rotated = _assemble(chars, view, cuts, gaps=gaps)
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
        page, drawn, first, gone = self._open(number), False, number not in self._values, []
        form, fields = self._form, page
        if first and form and self._unlisted(page):
            if self._scratch is None:
                self._scratch = pdfium.PdfDocument(self._path)
                self._scratch.init_forms()
            form, fields = self._scratch.formenv, self._scratch[number - 1]
        values, turn = self._values.setdefault(number, []), page.get_rotation() // 90 % 4
        for i in range(c.FPDFPage_GetAnnotCount(page.raw)):
            note = c.FPDFPage_GetAnnot(page.raw, i)
            if not note:
                gone.append(i)
                continue
            flags = c.FPDFAnnot_GetFlags(note)
            if flags & c.FPDF_ANNOT_FLAG_INVISIBLE and c.FPDFAnnot_GetSubtype(note) != c.FPDF_ANNOT_UNKNOWN:
                flags ^= c.FPDF_ANNOT_FLAG_INVISIBLE    # yalnız tanınmayan türleri gizler, ama Flatten ötekileri de atlar
                c.FPDFAnnot_SetFlags(note, flags)
            if flags & c.FPDF_ANNOT_FLAG_NOVIEW:        # Flatten yalnız "gizli" işaretine bakar, "ekranda gösterme"yi katardı
                c.FPDFAnnot_SetFlags(note, flags | c.FPDF_ANNOT_FLAG_HIDDEN)
            if first:
                field = c.FPDFPage_GetAnnot(fields.raw, i)
                values += self._value(note, i, turn, form, field)
                c.FPDFPage_CloseAnnot(field)
            # görünümü olan her not ekranda çizilir, türü ne olursa olsun; açılır pencereyi Flatten kendisi atlar
            drawn |= c.FPDFAnnot_GetAP(note, c.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None, 0) > 2
            c.FPDFPage_CloseAnnot(note)
        if fields is not page:
            fields.close()
        if self._drawn.setdefault(number, drawn):       # is_blank sayfayı çizdirince PDFium eksik görünümleri de yazar
            # Flatten sayfanın sözlüğünü değiştirir: ağaçtan miras alınan yazı tiplerini ve kutuyu örter, sayfaların
            # ortak kullandığı içeriğe yazar. Kopyada miras alınanlar sayfanın kendisindedir, ortak olan da ayrılır.
            for i in reversed(gone):    # silinmiş nota başvuru kalırsa PDFium kopyaya notların hiçbirini almaz
                c.FPDFPage_RemoveAnnot(page.raw, i)
            box, body = page.get_bbox(), c.FPDFPage_CountObjects(page.raw)
            self._sheet = _single(self._pdf, number - 1)
            page.close()
            page = self._sheet[0]
            missing = body and not c.FPDFPage_CountObjects(page.raw)
            page.set_mediabox(*box)
            page.set_cropbox(*box)
            c.FPDFPage_Flatten(page.raw, c.FLAT_NORMALDISPLAY)
            page.close()
            page = self._sheet[0]
            if missing:                 # içerik dizisinde de silinmiş nesne var: gövde sayfadan, notların metni kopyadan
                if first:
                    leaves = _leaves(page.raw, c.FPDFPage_CountObjects, _page_object)
                    values += zip(*self._chars(page, [o for o, kind, _ in leaves if kind == c.FPDF_PAGEOBJ_TEXT]))
                page.close()
                page = self._open(number)
        return page

    def _stale(self):
        """Belge alanların kayıtlı görünümünü eski sayıyor mu (NeedAppearances)? Okur, değeri yeniden çizer."""
        if self._redraw is None:
            copy = io.BytesIO()
            self._pdf.save(copy)        # PDFium'da sorgusu yoktur; ama kaydederken sözlükleri açık yazar
            self._redraw = b"/NeedAppearances true" in copy.getvalue()
        return self._redraw

    def _unlisted(self, page):
        """AcroForm/Fields'te yazılı olmayan, görünümü eksik ya da eskimiş bir alan var mı? PDFium onun türünü ancak sayfa
        form ortamıyla açılınca öğrenir, ama o sırada notları ve düğmeleri de çizip "İ", "ğ", "ı" harflerini düşürür;
        bu yüzden sayfa, belgenin ikinci bir kopyasında (_scratch) açılır."""
        found = False
        for i in range(c.FPDFPage_GetAnnotCount(page.raw)):
            note = c.FPDFPage_GetAnnot(page.raw, i)
            found = found or c.FPDFAnnot_GetSubtype(note) == c.FPDF_ANNOT_WIDGET \
                and c.FPDFAnnot_GetFormFieldType(self._form, note) == -1 \
                and (c.FPDFAnnot_GetAP(note, c.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None, 0) <= 2 or self._stale())
            c.FPDFPage_CloseAnnot(note)
        return found

    def _value(self, note, i, turn, form, field):
        """Görünümü kaydedilmemiş ya da eskimiş metin ve seçim alanının değeri: [(kod, yer, stil, nesne)], bkz. _read.
        form, field: alanın türünü bilen form ortamı ve notun oradaki eşi."""
        unseen, free = c.FPDF_ANNOT_FLAG_HIDDEN | c.FPDF_ANNOT_FLAG_NOVIEW, c.FPDFAnnot_GetSubtype(note) == c.FPDF_ANNOT_FREETEXT
        kind = c.FPDFAnnot_GetFormFieldType(form, field) if form and not free else -1
        if c.FPDFAnnot_GetFlags(note) & unseen or not free and (
                kind not in TEXT_FIELDS or c.FPDFAnnot_GetFormFieldFlags(form, field) & 1 << 13):       # parola alanı
            return []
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
        options = [k for k in range(0 if free else c.FPDFAnnot_GetOptionCount(form, field))
                   if c.FPDFAnnot_IsOptionSelected(form, field, k)
                   or kind == c.FPDF_FORMFIELD_LISTBOX and (k + 1) * (points or 10) <= high]
        rows = [_string(lambda *to: c.FPDFAnnot_GetOptionLabel(form, field, k, *to)) for k in options] \
            or (_string(c.FPDFAnnot_GetStringValue, note, b"Contents") if free       # görünümsüz serbest notun metni
                else _string(c.FPDFAnnot_GetFormFieldValue, form, field)).splitlines()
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
                place = (x, y, min(x, ex), max(y, ey) + abs(way[0]), max(x, ex) + abs(way[1]), min(y, ey))
                out.append((ord(ch), place, style, ("alan", i)))
        return out

    @_guarded
    def is_blank(self, number, margin=0.12):
        """Sayfanın üst ve alt kenar kuşağı dışında görünen bir şey yok mu? Okunamayan sayfaya boş denmez."""
        try:
            page = self._load(number)       # dolu form alanı ancak içeriğe katılınca çizilir
        except pdfium.PdfiumError:
            return False
        view = _View(page)
        fields = [view.point(*ch[1][:2])[1] / view.height for ch in self._values[number]]      # görünümsüz alanlar
        bitmap = page.render(scale=0.5, grayscale=True)
        cut = int(bitmap.height * margin)
        rows = bytes(bitmap.buffer)[cut * bitmap.stride:(bitmap.height - cut) * bitmap.stride]
        inked = {b for i in range(0, len(rows), bitmap.stride) for b in set(rows[i:i + bitmap.width])}
        page.close()
        return len(inked) <= 1 and not any(margin < y < 1 - margin for y in fields)

    @_guarded
    def save_visible(self, path):
        """Sayfa kutusu görünen alana indirilmiş kopya yazar; hiçbir sayfa kesilmemişse yazmaz ve False döner.
        Hedef kaynak dosyanın kendisiyse ValueError yükseltir."""
        source = os.stat(self._path)

        def check(target):
            if os.path.samestat(source, target):
                raise ValueError("kopya kaynak PDF'in üzerine yazılamaz")

        is_path = isinstance(path, (str, os.PathLike))
        if is_path:
            try:
                check(os.stat(path))
            except FileNotFoundError:
                pass
        else:
            try:
                check(os.fstat(path.fileno()))
            except (AttributeError, io.UnsupportedOperation):      # BytesIO gibi bellekteki akışlar
                pass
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
                    try:
                        single = _single(copy, index)
                    except pdfium.PdfiumError:
                        continue        # açılıyor ama kopyalanamıyor: bozuk sayfa
                    leaf = single[0]
                    # PDFium kutuyu ağaçta bulamazsa Letter sayar. Sayfaya dokunulmaz: başvuru metni bu yanlışı
                    # paylaşırsa Letter'ın dışında kalan satırların kaybı görünmez.
                    known = c.FPDFPage_GetMediaBox(leaf.raw, *sheet) and leaf.get_bbox() == box
                    single.close()
                if known and any(abs(a - b.value) > 0.5 for a, b in zip(box, sheet)):
                    page.set_mediabox(*box)
                    cropped = True
            if cropped:                 # şifreli belgenin kopyası şifresiz yazılır; PDFium kimi kopyada anahtarı yitirir
                if is_path:
                    # İlk denetimden sonra bağlantı değişmiş olabilir. Dosyayı boşaltmadan açıp kendisini denetle.
                    with open(path, "ab") as out:
                        check(os.fstat(out.fileno()))
                        out.truncate(0)
                        copy.save(out, flags=c.FPDF_REMOVE_SECURITY)
                else:
                    copy.save(path, flags=c.FPDF_REMOVE_SECURITY)
        finally:
            copy.close()
        return cropped

    def _font(self, key):
        if key not in self._fonts:
            font, buf = ctypes.cast(key, c.FPDF_FONT), ctypes.create_string_buffer(256)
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

    def _style(self, matrix, size, font):
        """Harfin nesnesine ait (punto, yazı tipi bilgisi, yön)."""
        ma, mb, mc, md = struct.unpack("4f", matrix)
        norm = math.copysign(math.hypot(ma, mb) or 1, size)     # eksi punto yazıyı ters çevirir
        return abs(size) * math.sqrt(abs(ma * md - mb * mc)), self._font(font), (ma / norm, mb / norm)

    def _read(self, text):
        """Harfler dört koşut listede, içerik sırasında: kodları, yerleri, stilleri, nesneleri.
        Yer, PDF koordinatlarında (x, y, kutunun solu, üstü, sağı, altı)."""
        total = _count(text)
        owners = list(map(_owner, itertools.repeat(text), range(total)))
        codes, order = _codes(text, total), range(total)
        if None in owners:          # PDFium'un eklediği boşluk ya da satır sonu
            codes, order = list(itertools.compress(codes, owners)), list(itertools.compress(order, owners))
            owners = list(filter(None, owners))
        # Stil, nesnenin ilk harfinden okunur: PDFium'un nesnenin içine eklediği boşluğun matrisi başkadır.
        styles, turns = [], itertools.compress(range(1, len(owners)), map(operator.ne, owners, owners[1:]))
        for first, stop in itertools.pairwise([0, *turns, len(owners)] if owners else ()):
            _matrix(text, order[first], _MEMORY)
            size = _points(text, order[first])
            key = _MEMORY[:16], size or str(size), _font_of(owners[first])      # -0.0 ile 0.0 eşittir ama yönleri terstir
            style = self._styles.get(key) or self._styles.setdefault(key, self._style(key[0], size, key[2]))
            styles += [style] * (stop - first)
        if any(0xDC00 <= code < 0xE000 for code in set(codes)):
            codes, order, styles, owners = _pair(codes, order, styles, owners)
        # İlk ikisi belleğe yazar ve None verir; değeri _place okur.
        places = [_origin(text, i, _X, _Y) or _box(text, i, _BOX) or _place(_MEMORY) for i in order]
        return codes, places, styles, owners

    def _chars(self, page, objects):
        """Sayfanın harfleri, _read'in verdiği biçimde."""
        self._styles.clear()            # anahtarında yazı tipinin adresi var; sayfa kapanınca başkasının olabilir
        text = c.FPDFText_LoadPage(page.raw)
        try:
            chars = codes, places, styles, owners = self._read(text)
        finally:
            c.FPDFText_ClosePage(text)
        ends = [i for i in itertools.compress(range(len(owners)), map(operator.ne, owners, owners[1:]))
                if abs(places[i + 1][1] - places[i][1]) + abs(places[i + 1][0] - places[i][0]) > 0.8 * styles[i][0]]
        ends += [len(codes) - 1] if codes else []
        # PDFium satır sonundaki boşluğu siler, tireyi değiştirir, kimi nesneyi atlar. Doğrusu, nesne tek
        # başına okununca görülür: sayfadaki öteki metinler geçici olarak kapatılır.
        for o in objects:
            _activate(o, False)
        after = collections.defaultdict(list)       # harf sırası -> arkasına eklenecekler
        for i in ends:
            if codes[i] != 32 and self._last_code(page, owners[i]) == 32:
                x, y, *box = places[i]
                after[i].append((32, (box[2] if styles[i][2][0] > 0.9 else x, y, *box), styles[i], owners[i]))
        while LINE_HYPHEN in codes:
            i = codes.index(LINE_HYPHEN)
            alone = self._alone(page, ctypes.c_void_p(owners[i]))[0]
            codes[i] = next((k for k in reversed(alone) if k in (0x2D, 0xAD)), 0x2D)
        for ch, i in self._recover(page, objects, codes, places, owners):
            after[i].append(ch)
        for i in sorted(after, reverse=True):
            for column, extra in zip(chars, zip(*after[i])):
                column[i + 1:i + 1] = extra
        return chars

    def _last_code(self, page, ptr):
        obj = ctypes.c_void_p(ptr)
        _activate(obj, True)
        text = c.FPDFText_LoadPage(page.raw)
        count = _count(text)
        code = _unicode(text, count - 1) if count > 0 else 0
        c.FPDFText_ClosePage(text)
        _activate(obj, False)
        return code

    def _alone(self, page, obj):
        _activate(obj, True)
        text = c.FPDFText_LoadPage(page.raw)
        try:
            return self._read(text)
        finally:
            c.FPDFText_ClosePage(text)
            _activate(obj, False)

    def _recover(self, page, objects, codes, places, owners):
        """PDFium'un atladığı metin nesneleri: [(harf, içerik sırasında önündeki harfin yeri)].

        PDFium, genişliği sıfır çıkan nesneyi okumaz. Gömülü olmayan yazı tipinin yerine konan tipte
        harf yoksa ("İ", "ş", "ğ") genişlik sıfırdır. Nesneye kontur verilince sınırları genişler ve
        okunur. Kalın görünsün diye üst üste basılmış harfler de atlananlar arasındadır; onlar
        yerlerindeki eşlerinden tanınır ve eklenmez.
        """
        final = dict(zip(owners, range(len(owners))))       # nesne -> son harfinin sırası
        if len(final) == len(objects):
            return []                   # atlanan yok
        out, place, spots = [], -1, collections.defaultdict(list)       # harf -> yerleri
        for code, spot in zip(codes, places):
            spots[code].append(spot)

        @functools.cache
        def columns(code):              # harfin yerleri, 8 puntoluk sütunlarda
            split = collections.defaultdict(list)
            for spot in spots[code]:
                split[spot[0] // 8].append(spot)
            return split

        found = [final.get(_address(o)) for o in objects]
        # etiketler baştan okunur: birinden sökülen, onu paylaşan öbür nesnelerden de gider
        told, tags = None, [_labels(o) if at is None else {} for o, at in zip(objects, found)]
        for o, at, labels in zip(objects, found, tags):
            if at is not None:
                place = at
                continue
            if labels:
                if told is None:
                    told = set().union(*(_labels(k) for k, at in zip(objects, found) if at is not None))
                if labels.keys() & told:
                    continue            # etiketin metni ilk nesnesiyle okundu
                told.update(labels)
            c.FPDFTextObj_SetTextRenderMode(o, c.FPDF_TEXTRENDERMODE_STROKE)
            c.FPDFPageObj_SetStrokeWidth(o, 1.0)
            c.FPDFPageObj_Transform(o, 1, 0, 0, 1, 0, 0)
            chars = list(zip(*self._alone(page, o)))
            # PDFium etiketteki U+FFFF üstü harfi (matematik harfi, emoji) atlar. Etikette başka harf yoksa harfin yeri ve
            # stili, etiket sökülüp alttaki harflerden okunur.
            skipped = _astral([*labels.values()][-1]) if labels and not chars else []
            if skipped:
                for mark in labels.values():
                    c.FPDFPageObj_RemoveMark(o, mark)
                under = list(zip(*self._alone(page, o)))
                chars = [(ord(ch), *under[min(k, len(under) - 1)][1:]) for k, ch in enumerate(skipped) if under]
            new = [ch for ch in chars if ch[0] and not _twin(ch, columns(ch[0]))]
            for ch in new:              # nesnenin kendi harfleri birbirinin eşi sayılmaz
                out.append((ch, place))
                columns(ch[0])[ch[1][0] // 8].append(ch[1])
        return out


def _codes(text, total):
    """Harf kodları. Toplu metinde her harf bir birim tutar; yalnız PDFium'un değiştirdiği tire orada 0xFFFE'dir."""
    units = bytearray(2 * total + 2) if total > 9 else b""      # kısa metinde harf harf sormak daha ucuz
    if not units or _bulk(text, 0, total, ctypes.byref(ctypes.c_char.from_buffer(units))) != total + 1:
        return [_unicode(text, i) for i in range(total)]
    codes = struct.unpack(f"{total}H", units[:-2])
    return [_unicode(text, i) if code == 0xFFFE else code for i, code in enumerate(codes)] if 0xFFFE in codes else list(codes)


def _pair(*chars):
    """PDFium matematik harfi ve emojiyi iki yarım kod olarak verir; ikinci yarı birinciye katılır."""
    out = []
    for code, *rest in zip(*chars):
        if 0xDC00 <= code < 0xE000 and out and 0xD800 <= out[-1][0] < 0xDC00:
            out[-1][0] = 0x10000 + (out[-1][0] - 0xD800 << 10) + code - 0xDC00
        else:
            out.append([code, *rest])
    return map(list, zip(*out))


def _twin(ch, columns):
    """Harfin aynısı aynı yere basılmış mı? columns: o harfin yerleri, 8 puntoluk sütunlarda."""
    (x, y, *_), reach = ch[1], 0.15 * ch[2][0]
    keys = [x // 8 - 1, x // 8, x // 8 + 1] if reach < 8 else list(columns)
    return any(abs(x - k[0]) + abs(y - k[1]) < reach for key in keys for k in columns.get(key, ()))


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
    for obj in map(get, itertools.repeat(container), range(count(container))):
        kind = _kind(obj)
        if kind == c.FPDF_PAGEOBJ_FORM:
            m = c.FS_MATRIX()
            c.FPDFPageObj_GetMatrix(obj, m)
            yield from _leaves(obj, c.FPDFFormObj_CountObjects, _form_object,
                               pdfium.PdfMatrix.from_raw(m).multiply(form))
        else:
            yield obj, kind, form


def _labels(obj):
    """Nesnenin ActualText etiketleri (metnin asıl yazımı): adresi -> etiket. Aynı etiketi birkaç nesne paylaşabilir."""
    marks = [c.FPDFPageObj_GetMark(obj, i) for i in range(_count_marks(obj))]
    size = ctypes.c_ulong()         # boş etiketi PDFium saymaz, harfleri nesne nesne okur
    return {_address(m): m for m in marks if c.FPDFPageObjMark_GetParamValueType(m, b"ActualText") == c.FPDF_OBJECT_STRING
            and c.FPDFPageObjMark_GetParamStringValue(m, b"ActualText", None, 0, size) and size.value > 2}


def _astral(mark):
    """Etiketteki U+FFFF üstü harfler. Ham baytlardan okunur: PDFium'un metin işlevi UTF-16'yı UTF-8 sanıp bozar."""
    buf, size = ctypes.create_string_buffer(4096), ctypes.c_ulong()
    c.FPDFPageObjMark_GetParamBlobValue(mark, b"ActualText", ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)), 4096, size)
    raw = buf.raw[:min(size.value, 4096)]
    return [ch for ch in raw.decode("utf-16", "ignore") if ch > "\uffff"] if raw[:2] == b"\xfe\xff" else []


def _image(obj, view, form):
    box = [ctypes.c_float() for _ in range(4)]
    c.FPDFPageObj_GetBounds(obj, *box)
    left, bottom, right, top = form.on_rect(*(v.value for v in box))
    (ax, ay), (bx, by) = view.point(left, bottom), view.point(right, top)
    wide = min(max(ax, bx), view.width) - max(min(ax, bx), 0)
    high = min(max(ay, by), view.height) - max(min(ay, by), 0)
    share = max(0, wide) * max(0, high) / (view.width * view.height or 1)
    # Aynı çözünürlükteki sıkıştırılmamış taramaların bayt sayısı da aynıdır. PDFium ham veriyi
    # tek parçada verir. Çok büyük ya da okunamayan görsellerin kimliğini bilinmiyor say.
    w, h = ctypes.c_uint(), ctypes.c_uint()
    if not c.FPDFImageObj_GetImagePixelSize(obj, w, h) or not w.value or not h.value:
        return share, None
    size = c.FPDFImageObj_GetImageDataRaw(obj, None, 0)
    if not 0 < size <= 32 * 1024 * 1024:
        return share, None
    try:
        data = ctypes.create_string_buffer(size)
    except MemoryError:
        return share, None
    if c.FPDFImageObj_GetImageDataRaw(obj, data, size) != size:
        return share, None
    return share, (w.value, h.value, hashlib.sha256(data).hexdigest())


def _cuts(pieces):
    """Bir parçanın içinden başlayan başka parçalar: [(taban çizgisi, x)].

    Dipnot işareti ya da virgül, satırın boş bırakılmış aralığına sonradan basılmış olabilir."""
    rows = collections.defaultdict(list)
    for p in pieces:
        rows[int(p["base"] // 8)].append(p)
    return [(p["base"], p["x0"]) for p in pieces for k in (-1, 0, 1) for q in rows.get(int(p["base"] // 8) + k, ())
            if q["x0"] + 1 < p["x0"] < q["x1"] - 1 and abs(p["base"] - q["base"]) < 0.6 * q["size"]]


_ACCENTS = {0xA8: "\u0308", 0xB4: "\u0301"}   # ayrı basılmış iki nokta ve akut aksan


def _attach_accents(chars, unseen, view):
    """Ayrı bir nesne olarak harfin tam ortasına basılan aksanı harfle birlikte oku."""
    codes, places, styles, owners = chars
    if not any(mark in codes for mark in _ACCENTS):
        return chars
    matches = collections.defaultdict(list)
    for i, code in enumerate(codes):
        if code not in _ACCENTS or not owners[i] or owners[i] in unseen:
            continue
        if (i and owners[i - 1] == owners[i]) or (i + 1 < len(codes) and owners[i + 1] == owners[i]):
            continue
        size, _, direction = styles[i]
        _, y, left, _, right, _ = places[i]
        if not (view.left <= left < right <= view.left + view.w and view.bottom <= y <= view.bottom + view.h):
            continue
        if direction != (1.0, 0.0) or not 0 < right - left < 0.65 * size:
            continue
        # PDFium aksanı sözcüğün başına, hatta satır sonuna koyabilir.
        candidates = []
        for j in range(max(0, i - 96), min(len(codes), i + 97)):
            if j == i or styles[j] != styles[i] or not owners[j] or owners[j] in unseen:
                continue
            _, base, a, _, b, _ = places[j]
            if (view.left <= a < b <= view.left + view.w and view.bottom <= base <= view.bottom + view.h
                    and abs(y - base) <= 0.03 * size and b - a < size
                    and abs((left + right) - (a + b)) <= 0.08 * size):
                candidates.append(j)
        if len(candidates) == 1:
            matches[candidates[0]].append(i)

    skip, replacements = set(), {}
    for j, marks in matches.items():
        if len(marks) != 1 or chr(codes[j]) not in "aeiouyAEIOUYı":
            continue
        i = marks[0]
        # Noktasız ı kendi kodunu korur. Birleşik biçimi yoksa işaret aynı konuma eklenir.
        replacements[j] = unicodedata.normalize("NFC", chr(codes[j]) + _ACCENTS[codes[i]])
        skip.add(i)
    if not skip:
        return chars
    result = ([], [], [], [])
    start = 0
    for j in sorted(skip | replacements.keys()):
        for column, source in zip(result, chars):
            column.extend(source[start:j])
        if j in replacements:
            result[0].extend(map(ord, replacements[j]))
            for column, source in zip(result[1:], chars[1:]):
                column.extend([source[j]] * len(replacements[j]))
        start = j + 1
    for column, source in zip(result, chars):
        column.extend(source[start:])
    return result


def _assemble(chars, view, cuts=(), *, gaps=False):
    """Harfleri parçalara toplar: taban çizgisi değişince, büyük boşlukta ya da cuts'taki yerde yeni parça başlar."""
    # Sözlükteki değerlerin yerel eşleri (right: x1, base, tall: size) harf başına sözlüğe bakmamak içindir.
    pieces, rotated, cur, last_obj, last_style, spot_x, spot_y, spot_obj = [], [], None, None, None, None, None, None
    upright, cutting, left, top = not view.turn, bool(cuts), view.left, view.bottom + view.h
    right_most, low_most = view.width + 1, view.height + 1
    for code, (px, py, x0, y1, x1, y0), style, obj in zip(*chars):
        if style is not last_style:
            last_style = style
            size, (name, bold, ital, asc, desc), way = style
            dx, dy = view.direction(*way)
            level = abs(dx - 1) <= 0.05 and abs(dy) <= 0.05
            asc, desc, wide, broad, back = asc * size, desc * size, SPACE_GAP * size, BREAK_GAP * size, -0.5 * size
        if upright:
            x, y, end = px - left, top - py, x1 - left
        else:
            x, y = view.point(px, py)
            end = max(view.point(x0, y0)[0], view.point(x1, y1)[0])
        if not (-1.0 <= x <= right_most and -1.0 <= y <= low_most):
            continue                # kesim alanı dışındaki metin sayfada görünmez
        if 31 < code < 0xD800:
            text = chr(code)
        elif 0 < code < 32 and code != 9:
            continue                # yazı tipinin harf yerine koyduğu denetim karakteri
        else:
            text = chr(code) if code and not 0xD800 <= code < 0xE000 else "\ufffd"
        if not level:
            if obj == last_obj:
                rotated[-1] += text
            else:
                rotated.append(text)
            last_obj = obj
            continue
        if px == spot_x and py == spot_y and obj == spot_obj:   # birleşik harf ya da ActualText: tek yere basılmış birkaç harf
            texts.append(text)
            if end > right:
                right = cur["x1"] = end
            if not text.isspace():
                ink = end
            continue
        if y1 > y0:
            spot_x, spot_y, spot_obj = px, py, obj
        else:
            spot_x = None           # PDFium'un araya koyduğu boşluğun kutusu boştur
        if cur is not None:
            gap = x - right
            if cutting and not text.isspace() and x - ink > wide \
                    and any(ink - 1 <= at < x and abs(line - y) < 0.6 * size for line, at in cuts):
                gap = broad         # bu aralığa başka bir parça basılmış
        # Tarama katmanında satır hafif eğik olabilir; punto değişmişse kayma üst ya da alt simgedir.
        if cur is None or not back < gap < broad \
                or y != base and abs(y - base) >= (0.3 if abs(tall - size) < 0.1 * size else 0.1) * size:
            texts, right, base, tall, ink, span_size, span_font = [text], end, y, size, end, size, name
            span = {"text": texts, "size": size, "font": name, "bold": bold, "ital": ital}
            cur = {"x0": x, "y0": y - asc, "x1": end, "y1": y - desc, "base": y, "size": size, "spans": [span]}
            pieces.append(cur)
            continue
        # PDFium aralığa sıfır genişlikli bir boşluk koyabilir. Son görünür
        # harfin kenarını kullan, boşluğun konumunu sütun sınırı sayma.
        if gaps and not text.isspace() and x - ink >= 0.55 * size and ink > cur["x0"]:
            cur.setdefault("gaps", []).append((len(cur["spans"]) - 1, len(texts), ink, x))
        if gap > wide and not text.isspace() and not texts[-1].isspace():
            texts.append(" ")
        if span_size == size and span_font == name:
            texts.append(text)
        else:
            texts, span_size, span_font = [text], size, name
            cur["spans"].append({"text": texts, "size": size, "font": name, "bold": bold, "ital": ital})
            cur["y0"], cur["y1"] = min(cur["y0"], y - asc), max(cur["y1"], y - desc)
            tall = cur["size"] = max(tall, size)
        if end > right:
            right = cur["x1"] = end
        if (cutting or gaps) and not text.isspace():
            ink = end
    for piece in pieces:
        for span in piece["spans"]:
            span["text"] = "".join(span["text"])
    return pieces, [t.strip() for t in rotated if t.strip()]


def _grid_axis(lines):
    """Aynı sınırı oluşturan hücre kenarlarını birleştir. Ayrı parçalar arasında birleşik hücre olabilir."""
    bounds = []
    for at, low, high, drawn, _ in sorted(lines):
        if not bounds or at - bounds[-1][0] > 1:
            bounds.append((at, []))
        if drawn:
            bounds[-1][1].append((low, high))
    # Bütün eksen kesik veya görünmezse onu atlamak iki sütunu ya da satırı tek hücre gibi gösterir.
    if len(bounds) < 3 or any(not pieces for _, pieces in bounds):
        return []
    if any(b[0] - a[0] <= 8 for a, b in zip(bounds, bounds[1:])):
        return []
    return bounds


def _grid_edges(axis, cross):
    """Her parça, diğer eksende iki sınır arasındaki kenarları tam kaplamalı."""
    edges = []
    for _, pieces in axis:
        joined = []
        for low, high in sorted(pieces):
            if joined and low <= joined[-1][1] + 1:
                joined[-1][1] = max(joined[-1][1], high)
            else:
                joined.append([low, high])
        row = [False] * (len(cross) - 1)
        for low, high in joined:
            i, j = bisect.bisect_left(cross, low - 1), bisect.bisect_left(cross, high - 1)
            if i >= j or j >= len(cross) or cross[i] > low + 1 or cross[j] > high + 1:
                return None
            row[i:j] = [True] * (j - i)
        edges.append(row)
    return edges


def _grid_gap_marked(lines, axis, cross, edges):
    """Kesişmeyen bir parça veya çok kısa bir çizgi de silik bir iç kenara işaret edebilir."""
    fragments = []
    for at, low, high, _, _ in lines:
        if not axis[0] + 1 < at < axis[-1] - 1 or high <= cross[0] or low >= cross[-1]:
            continue
        i = bisect.bisect_left(axis, at - 1)
        if axis[i] > at + 1:
            fragments.append((at, max(low, cross[0]), min(high, cross[-1])))
            continue
        start = max(0, bisect.bisect_right(cross, low + 1) - 1)
        stop = bisect.bisect_left(cross, high - 1)
        if not all(edges[i][start:stop]):
            return True
    # Bazı PDF'ler kesik sınırı tek bir nesne yerine kısa çizgilerle çizer.
    # Tek bir işaret yüzünden tabloyu bozma, aynı hizada ayrı parçalar ara.
    position = None
    for at, low, high in sorted(fragments):
        if position is None or at > position + 1:
            position, first_end, last_start = at, high, low
        else:
            first_end, last_start = min(first_end, high), max(last_start, low)
            if last_start > first_end + 1:
                return True
    return False


def _grid_cells(rows, columns, spans):
    """Boş hücreler ile birleşimlerin devamını ayır. Devam hücreleri sol üst köşeye aittir."""
    cells, owners = [[""] * columns for _ in range(rows)], {}
    for (r, c), (h, w) in spans.items():
        for i in range(r, r + h):
            for j in range(c, c + w):
                if (i, j) != (r, c):
                    owners[i, j] = r, c
                    cells[i][j] = None
    return cells, owners


def _grid_spans(horizontal, vertical):
    """Her birleşim kapalı, içi bölünmemiş bir dikdörtgen olmalı. Açık dış kenarda tahmin etme."""
    if any(not all(axis[0]) or not all(axis[-1]) for axis in (horizontal, vertical)):
        return None
    if all(all(line) for axis in (horizontal, vertical) for line in axis):
        return {}
    spans, used = {}, set()
    for r in range(len(horizontal) - 1):
        for c in range(len(vertical) - 1):
            if (r, c) in used:
                continue
            right, bottom = c + 1, r + 1
            while not vertical[right][r]:
                right += 1
            while not horizontal[bottom][c]:
                bottom += 1
            for y in range(r, bottom):
                for x in range(c, right):
                    if (horizontal[y][x] != (y == r) or horizontal[y + 1][x] != (y + 1 == bottom)
                            or vertical[x][y] != (x == c) or vertical[x + 1][y] != (x + 1 == right)):
                        return None
                    used.add((y, x))
            if right > c + 1 or bottom > r + 1:
                spans[r, c] = bottom - r, right - c
    return spans


def _grids(view, paths):
    """En az üç yatay ve üç dikey çizginin kesiştiği öbekleri say. Tam ve birleşimli tabloları ayır."""
    x, y = ctypes.c_float(), ctypes.c_float()
    px, py = ctypes.byref(x), ctypes.byref(y)
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    color = [ctypes.c_uint() for _ in range(4)]
    across, down, limited = [], [], False
    short_h, short_v = [], []
    strokes = set()
    for obj, form in paths:
        m = c.FS_MATRIX()
        c.FPDFPageObj_GetMatrix(obj, m)
        drawn = (c.FPDFPath_GetDrawMode(obj, fill, stroke) and stroke.value
                 and c.FPDFPageObj_GetStrokeColor(obj, *color) and color[3].value
                 and any(channel.value < 255 for channel in color[:3]))
        dotted = drawn and c.FPDFPageObj_GetDashCount(obj) != 0
        count = c.FPDFPath_CountSegments(obj)
        limited |= count > 2000
        prev = start = None
        for i in range(min(count, 2000)):
            seg = _segment(obj, i)
            _segment_point(seg, px, py)
            point = view.point(*form.on_point(m.a * x.value + m.c * y.value + m.e, m.b * x.value + m.d * y.value + m.f))
            kind = _segment_kind(seg)
            if kind == c.FPDF_SEGMENT_MOVETO:
                start = point
            ends = [(prev, point)] if kind == c.FPDF_SEGMENT_LINETO and prev else []
            if _segment_closes(seg) and start:
                ends.append((point, start))
            for (ax, ay), (bx, by) in ends:
                level = abs(ay - by) < 1
                at, low, high, long = (ay, *sorted((ax, bx)), view.width) if level else (ax, *sorted((ay, by)), view.height)
                clipped = low < -1 or high > long + 1 or not 0 <= at <= (view.height if level else view.width)
                low, high = max(low, 0), min(high, long)        # kesim alanının dışı görünmez, orada kesişim aranmaz
                if (level or abs(ax - bx) < 1) and high - low >= 1:
                    if high - low > 8:
                        lines = across if level else down
                    else:
                        lines = short_h if level else short_v
                    if len(lines) < 1500:
                        lines.append((at, low, high, drawn and not dotted, clipped))
                        if drawn:
                            strokes.add(id(lines[-1]))
                    else:
                        limited = True
            prev = point
    group = list(range(len(across) + len(down)))

    def find(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    # Üç hücreyi aşan bir başlığın dış kenarı parça parça çizilebilir. Ortadaki
    # parça karşı eksene hiç değmese bile iki komşusuyla aynı tabloya aittir.
    for base, lines in ((0, across), (len(across), down)):
        order = sorted(range(len(lines)), key=lambda i: lines[i][0])
        for pos, i in enumerate(order):
            at, low, high, _, _ = lines[i]
            for j in range(pos + 1, len(order)):
                k = order[j]
                if lines[k][0] > at + 1:
                    break
                if lines[k][1] <= high + 1 and lines[k][2] >= low - 1:
                    group[find(base + i)] = find(base + k)
    for i, (y, x0, x1, _, _) in enumerate(across):
        for j, (x, y0, y1, _, _) in enumerate(down, len(across)):
            if x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2:
                group[find(i)] = find(j)
    sets = collections.defaultdict(lambda: ([], []))
    for i, line in enumerate(across + down):
        sets[find(i)][i >= len(across)].append(line)
    bounds, candidates, barriers = [], [], []
    for pair in sets.values():
        if any(len({round(line[0] / 3) for line in lines}) < 3 for lines in pair):
            continue
        # Tam hücre düzeni belirlenemese de tabloyu üstbilgiden ayıran alanı koru.
        bounds.append((min(ln[1] for ln in pair[0]), min(ln[1] for ln in pair[1]),
                       max(ln[2] for ln in pair[0]), max(ln[2] for ln in pair[1])))
        # Sayfa dışına uzanan görünmez çerçeve, yan yana iki şekli ve
        # altlarındaki metni tek tablo gibi çevreleyebilir. Sadece kısa
        # dikey işaretler varsa sütunları geçen yatay çizgileri koru.
        clipped = any(line[4] for lines in pair for line in lines)
        _, top, _, bottom = bounds[-1]
        short = min(15, (bottom - top) / 10)
        if (not limited and any(line[4] and id(line) not in strokes for line in pair[1])
                and all(line[2] - line[1] <= short for line in pair[1] if id(line) in strokes)):
            barriers.extend((line[1], top, line[2], bottom) for line in pair[0] if id(line) in strokes)
        else:
            barriers.append(bounds[-1])
        if limited or clipped:
            continue        # çizimin yalnız bir bölümüne bakarak hücre sınırı çıkarılmaz
        h, v = map(_grid_axis, pair)
        if not h or not v or (len(h) - 1) * (len(v) - 1) > 10000:
            continue
        xs, ys = [x for x, _ in v], [y for y, _ in h]
        horizontal, vertical = _grid_edges(h, xs), _grid_edges(v, ys)
        if horizontal is None or vertical is None:
            continue
        spans = _grid_spans(horizontal, vertical)
        if spans is None:
            continue
        if (_grid_gap_marked(itertools.chain(across, short_h), ys, xs, horizontal)
                or _grid_gap_marked(itertools.chain(down, short_v), xs, ys, vertical)):
            continue
        candidates.append((xs, ys, spans, bounds[-1]))
    # Küçük bir tablo büyük bir tablonun içinde kalabilir. Aynı metni iki kez alma.
    boxes, merged = [], []
    for xs, ys, spans, own in sorted(candidates, key=lambda b: (b[1][0], b[0][0])):
        if any(other is not own and xs[0] < other[2] and other[0] < xs[-1]
               and ys[0] < other[3] and other[1] < ys[-1] for other in bounds):
            continue
        if spans:
            merged.append((xs, ys, spans))
        else:
            boxes.append((xs, ys))
    rules = [] if limited else [(y, a, b) for y, a, b, drawn, clipped in across if drawn and not clipped]
    return bounds, boxes, merged, rules, barriers
