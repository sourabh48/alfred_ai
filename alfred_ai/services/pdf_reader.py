"""ALFRED's own PDF reader, on PDFium (the engine in Chrome; BSD and Apache licences). Everything stays on this PC.

- text(): the typed text of a page, in the file's own order or in reading order, with what was filled into a form.
- blocks(): the same text as paragraphs and table cells, from the top down.
- image(): the page as a picture, for text recognition and for the phone.
- unlocked(): a copy without the password, once the person has typed it. The password is never stored.
"""
from __future__ import annotations

import ctypes
from io import BytesIO
from math import pi
import re
import threading

from PIL import Image
import pypdfium2 as pdfium
import pypdfium2.raw as raw

_LOCK = threading.RLock()  # PDFium is not thread-safe and the web server has several threads
_FILLED = {raw.FPDF_ANNOT_WIDGET, raw.FPDF_ANNOT_FREETEXT, raw.FPDF_ANNOT_STAMP}
_HYPHENS = {0x02, 0xFFFE}  # how PDFium marks a hyphen at the end of a line


class PdfUnreadable(ValueError):
    """Not a PDF, or too damaged to open."""


class PdfNeedsPassword(PdfUnreadable):
    """Locked: no password, or not the right one."""


class Pdf:
    """One open PDF; use it with `with`. Pages are counted from 0."""

    def __init__(self, data: bytes, password: str | None = None):
        try:
            with _LOCK:
                self._document = pdfium.PdfDocument(data, password=password)
        except Exception as error:
            locked = getattr(error, "err_code", None) == raw.FPDF_ERR_PASSWORD
            raise (PdfNeedsPassword if locked else PdfUnreadable)("This PDF could not be opened.") from None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with _LOCK:
            self._document.close()

    def __len__(self):
        with _LOCK:
            return len(self._document)

    def size(self, index: int) -> tuple[float, float]:
        """Width and height in points, as the page is shown."""
        with _LOCK:
            try:
                return self._document.get_page_size(index)
            except pdfium.PdfiumError:
                return 0.0, 0.0

    def _page(self, index):
        """The page, or None for one that is missing or broken: it counts as empty, and the other pages are still read."""
        try:
            page = self._document[index]
        except pdfium.PdfiumError:
            return None
        if any(annotation in _FILLED for annotation in self._annotations(page)):
            raw.FPDFPage_Flatten(page, raw.FLAT_NORMALDISPLAY)  # in memory only: filled fields become part of the page
            page.close()
            page = self._document[index]
        return page

    @staticmethod
    def _annotations(page):
        for number in range(raw.FPDFPage_GetAnnotCount(page)):
            annotation = raw.FPDFPage_GetAnnot(page, number)
            if annotation:
                yield raw.FPDFAnnot_GetSubtype(annotation)
                raw.FPDFPage_CloseAnnot(annotation)

    def image(self, index: int, scale: float = 1.0):
        """The page as a picture (RGB); scale 1 is 72 dots an inch."""
        with _LOCK:
            page = self._page(index)
            if page is None:
                return Image.new("RGB", (round(595 * scale), round(842 * scale)), "white")
            try:
                return page.render(scale=scale).to_pil().convert("RGB")
            finally:
                page.close()

    def _cells(self, index):
        """[(left, top, right, bottom, size, text)]: pieces of text without a wide gap, in the file's order."""
        with _LOCK:
            page = self._page(index)
            if page is None:
                return []
            try:
                text = page.get_textpage()
                try:
                    return _join(_characters(text, _placing(page)))
                finally:
                    text.close()
            finally:
                page.close()

    def text(self, index: int, *, sort: bool = False) -> str:
        """In the file's own order each cell is a line; sorted, cells side by side share one line, from left to right."""
        cells = self._cells(index)
        if not sort:
            return "\n".join(cell[5] for cell in cells)
        return "\n".join(" ".join(cell[5] for cell in row) for row in _rows(cells))

    def blocks(self, index: int) -> list[str]:
        """Paragraphs and cells: lines that stand right under each other belong together."""
        blocks = []
        for cell in self._cells(index):
            last = blocks[-1][-1] if blocks else None
            if last and cell[1] - last[1] > 0 and cell[1] - last[3] < 0.6 * cell[4] and cell[0] < last[2] and cell[2] > last[0]:
                blocks[-1].append(cell)
            else:
                blocks.append([cell])
        blocks.sort(key=lambda block: (round(min(cell[1] for cell in block), 1), round(min(cell[0] for cell in block), 1)))
        return ["\n".join(cell[5] for cell in block) for block in blocks]


def unlocked(data: bytes, password: str) -> bytes:
    """The same PDF without its password. PdfNeedsPassword when the password is wrong."""
    with _LOCK, Pdf(data, password) as pdf:
        out = BytesIO()
        pdf._document.save(out, flags=raw.FPDF_REMOVE_SECURITY)
        # PDFium writes a new second half of the file's ID each time; with a fixed one the same file is still seen as a duplicate.
        return re.sub(rb"(/ID ?\[<([0-9A-F]+)><)[0-9A-F]+(>\])", rb"\1\2\3", out.getvalue())


def _placing(page):
    """A function from the file's coordinates to points from the top left of the page as shown, also when it is turned."""
    width, height = page.get_size()
    x, y = ctypes.c_int(), ctypes.c_int()
    fine = 100

    def shown(px, py):
        raw.FPDF_PageToDevice(page, 0, 0, round(width * fine), round(height * fine), 0, px, py, ctypes.byref(x), ctypes.byref(y))
        return x.value / fine, y.value / fine
    x0, y0 = shown(0, 0)
    (x1, y1), (x2, y2) = shown(1000, 0), shown(0, 1000)
    a, b, c, d = (x1 - x0) / 1000, (y1 - y0) / 1000, (x2 - x0) / 1000, (y2 - y0) / 1000

    def place(left, bottom, right, top):
        xs = (x0 + a * left + c * bottom, x0 + a * right + c * top)
        ys = (y0 + b * left + d * bottom, y0 + b * right + d * top)
        return min(xs), min(ys), max(xs), max(ys)
    return place


def _characters(text, place):
    """(letter, box, direction, piece) for each character; a space or a new line that PDFium adds itself has no box.
    Direction: the quarter turn the letter is read in as shown (0 is from left to right). Piece: which string of the file a
    real space, or the letter after it, belongs to; columns lined up with spaces are one string."""
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    loose = raw.FS_RECTF()
    origin, along = place(0, 0, 0, 0), place(100, 0, 100, 0)
    turned = 0 if along[0] > origin[0] else 2 if along[0] < origin[0] else 1 if along[1] > origin[1] else 3
    spaced = False
    for index in range(raw.FPDFText_CountChars(text)):
        code = raw.FPDFText_GetUnicode(text, index)
        if code in _HYPHENS:
            code = 0x2D
        if raw.FPDFText_IsGenerated(text, index) == 1 and code != 0x2D:
            yield " ", None, 0, None
            continue
        if not code or 0xD800 <= code < 0xE000:
            continue
        blank = chr(code).isspace()
        piece = ctypes.cast(raw.FPDFText_GetTextObject(text, index), ctypes.c_void_p).value if blank or spaced else None
        spaced = blank
        turn = (turned + round(raw.FPDFText_GetCharAngle(text, index) / (pi / 2))) % 4
        if raw.FPDFText_GetLooseCharBox(text, index, loose):
            yield chr(code), place(loose.left, loose.bottom, loose.right, loose.top), turn, piece
        elif raw.FPDFText_GetCharBox(text, index, left, right, bottom, top):
            yield chr(code), place(left.value, bottom.value, right.value, top.value), turn, piece


def _along(box, turn):
    """The box as (start, top, end, bottom) for someone reading in that direction."""
    left, top, right, bottom = box
    return (box, (top, -right, bottom, -left), (-right, -bottom, -left, -top), (-bottom, left, -top, right))[turn]


def _join(characters):
    cells, letters, box, line, before, string = [], [], None, None, None, None
    turned = space = blank = 0
    wider = lambda a, b: (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))

    def finish():
        if letters:
            cells.append((*box, line[3] - line[1], "".join(letters)))
            letters.clear()
    for letter, at, turn, piece in characters:
        if at is None or letter.isspace():
            space, string = space or 1, piece or string
            blank = at[3] - at[1] if at and turn % 2 else at[2] - at[0] if at else blank
            continue
        here = _along(at, turn)
        if letters:
            size = max(line[3] - line[1], here[3] - here[1], 1)
            same_line = turn == turned and min(line[3], here[3]) - max(line[1], here[1]) > 0.4 * min(line[3] - line[1], here[3] - here[1])
            joined = at == before  # "ffi" drawn as one letter: PDFium gives all three the same box
            gap = here[0] - line[2]
            padded = string is not None and string == piece and gap > 0
            if not joined and (not same_line or not padded and not -0.5 * size < gap < 1.2 * size):
                finish()
            elif space:
                letters.append(" " * max(1, round(gap / blank)) if padded and blank else " ")
        box, line = (wider(box, at), wider(line, here)) if letters else (at, here)
        letters.append(letter)
        turned, space, string, before = turn, 0, None, at
    finish()
    return cells


def _rows(cells):
    """Cells on one line of the page, from the top down and from left to right."""
    rows = []
    for cell in sorted(cells, key=lambda cell: ((cell[1] + cell[3]) / 2, cell[0])):
        middle = (cell[1] + cell[3]) / 2
        if rows and middle < rows[-1][0][3] and middle - (rows[-1][0][1] + rows[-1][0][3]) / 2 < 0.4 * min(cell[4], rows[-1][0][4]):
            rows[-1].append(cell)
        else:
            rows.append([cell])
    return [sorted(row, key=lambda cell: cell[0]) for row in rows]
