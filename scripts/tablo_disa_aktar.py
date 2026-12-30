"""Markdown'la aynı hücrelerden Excel çalışma kitabı ve tablo başına CSV üret."""
import csv
import io
import re
from collections import defaultdict


_PREFIX = re.compile(r"^[\s\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")


def _safe_csv(value):
    # Görünmez karakterleri yalnız denetimde atla. Alanı ve özgün boşluklarını koru.
    value = value or ""
    clean = _PREFIX.sub("", value)
    if clean.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) and not re.fullmatch(r"-[0-9]+([.,][0-9]+)?", clean):
        return "'" + value
    return value


def _csv(cells):
    data = io.StringIO(newline="")
    writer = csv.writer(data, quoting=csv.QUOTE_ALL)
    writer.writerows([_safe_csv(value) for value in row] for row in cells)
    return data.getvalue().encode("utf-8-sig")


def _notes(layout, page, local, checks):
    notes = {}
    offset = 0
    for part in layout.get("parts", [{"page": page}]):
        for check in checks[part["page"], local]:
            r, c = check["row"] - 1, check["column"] - 1
            if not r and offset:
                continue
            text = f"Kaynak sayfa {part['page']}, satır {r + 1}. OCR sonucunu denetleyin."
            if check["status"] == "skipped":
                text += "\nİkinci okuma atlandı."
            elif check["status"] == "unreadable":
                text += "\nİkinci okumada sayı okunamadı."
            elif "first" in check:
                text += f"\nİlk okuma  {check['first']}\nİkinci okuma  {check['second']}"
            if "corrected" in check:
                text += f"\nDüzeltme  {check['corrected']}"
            notes[r + offset, c] = text
        offset += part.get("data_rows", 0)
    return notes


def _xlsx(sheets):
    from xlsxwriter import Workbook

    data = io.BytesIO()
    with Workbook(data, {"in_memory": True, "strings_to_urls": False, "strings_to_formulas": False}) as book:
        common = dict(valign="vcenter", text_wrap=True, num_format="@")
        header = book.add_format(dict(common, bg_color="#164764", font_color="#FFFFFF", bold=True))
        stripe = [book.add_format(dict(common, bg_color=color, font_color="#143147")) for color in ("#EBF4F6", "#FFFFFF")]
        warning = book.add_format(dict(common, bg_color="#FFE9B6", font_color="#713C00"))
        for name, cells, layout, notes in sheets:
            if len(cells) > 1_048_576 or len(cells[0]) > 16_384:
                raise ValueError("Excel satır veya sütun sınırı aşıldı. CSV biçimini kullan.")
            sheet = book.add_worksheet(name)
            sheet.set_tab_color("#008679")
            sheet.freeze_panes(1, 0)
            merges = {(m["row"] - 1, m["column"] - 1): (m["rowspan"], m["colspan"])
                      for m in layout.get("merged_cells", [])}
            widths = [min(55, max(14, 3 + max(len(v or "") for v in column))) for column in zip(*cells)]
            for col, width in enumerate(widths):
                sheet.set_column(col, col, width)
            for r, row in enumerate(cells):
                lines = 1
                for c, value in enumerate(row):
                    if value is None:
                        continue
                    style = warning if (r, c) in notes else stripe[r % 2] if r else header
                    h, w = merges.get((r, c), (1, 1))
                    if h > 1 or w > 1:
                        sheet.merge_range(r, c, r + h - 1, c + w - 1, "", style)
                    if value:
                        # write_string, birleşik hücrelerde de formül, bağlantı veya sayı üretmez.
                        if len(value.encode("utf-16-le")) > 65534 or sheet.write_string(r, c, value, style):
                            raise ValueError(f"{name}, satır {r + 1}, sütun {c + 1} Excel sınırını aşıyor. CSV kullan.")
                        width = sum(widths[c:c+w]) - 2
                        lines = max(lines, sum(1 + len(part) // width for part in value.split("\n")))
                    else:
                        sheet.write_blank(r, c, None, style)
                    if (r, c) in notes:
                        # Excel yorumları da UTF-16 cinsinden sınırlı. Uzun okumalar raporda tam kalır.
                        note = notes[r, c]
                        if len(note.encode("utf-16-le")) > 65534:
                            note = note[:16000] + "\nAyrıntılar için raporu açın."
                        sheet.write_comment(r, c, note, {"author": "PDFMotor-MD"})
                sheet.set_row(r, min(380, 8 + 16 * lines + (4 if r == 0 else 0)))
    return data.getvalue()


def export_tables(base, blocks, mode, report):
    files, sheets, records = {}, [], []
    checks = defaultdict(list)
    for check in report.get("ocr_number_checks", []):
        if check["status"] != "match":
            checks[check["page"], check.get("table", 1)].append(check)
    for block in blocks:
        for local, (cells, layout) in enumerate(block.get("exports", []), 1):
            number = len(records) + 1
            record = dict(page=block["page"], last_page=block["last"], rows=len(cells),
                          columns=len(cells[0]), ocr=block["kind"] == "ocr")
            if mode in ("xlsx", "both"):
                record["sheet"] = f"Tablo {number:03}"
                notes = _notes(layout, block["page"], local, checks) if record["ocr"] else {}
                sheets.append((record["sheet"], cells, layout, notes))
            if mode in ("csv", "both"):
                record["csv"] = f"{base}-tablo-{number:03}.csv"
                files[record["csv"]] = _csv(cells)
            records.append(record)
    if sheets:
        files[base + ".xlsx"] = _xlsx(sheets)
    return files, records
