"""Makes the synthetic PDFs the tests read: typed text, pictures, lines, turned pages and passwords."""
from io import BytesIO

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import StreamObject

FILE = open  # this module has an open() of its own
FONTS = {"helv": b"Helvetica", "cour": b"Courier"}


class Page:
    def __init__(self, document, page):
        self.document, self.page = document, page
        self.height = page.get_height()

    def insert_text(self, point, text, fontsize=11, fontname="helv", fontfile=None):
        """Text whose first line stands on the point, counted from the top left."""
        for number, line in enumerate(text.split("\n")):
            if not line:
                continue
            if fontfile:
                item = raw.FPDFPageObj_CreateTextObj(self.document.pdf, self.document.font(fontfile), fontsize)
            else:
                item = raw.FPDFPageObj_NewTextObj(self.document.pdf, FONTS[fontname], fontsize)
            letters = (line + "\0").encode("utf-16-le")
            assert raw.FPDFText_SetText(item, raw.cast(letters, raw.FPDF_WIDESTRING))
            raw.FPDFPageObj_Transform(item, 1, 0, 0, 1, point[0], self.height - point[1] - number * 1.2 * fontsize)
            raw.FPDFPage_InsertObject(self.page, item)

    def insert_image(self, box, picture):
        """A Pillow picture (stored as plain pixels) or the bytes of a JPEG (stored as they are)."""
        image = pdfium.PdfImage.new(self.document.pdf)
        if isinstance(picture, bytes):
            image.load_jpeg(BytesIO(picture), inline=True)
        else:
            image.set_bitmap(pdfium.PdfBitmap.from_pil(picture))
        left, top, right, bottom = box
        image.set_matrix(pdfium.PdfMatrix().scale(right - left, bottom - top).translate(left, self.height - bottom))
        self.page.insert_obj(image)

    def draw_line(self, start, end):
        path = raw.FPDFPageObj_CreateNewPath(start[0], self.height - start[1])
        raw.FPDFPath_LineTo(path, end[0], self.height - end[1])
        raw.FPDFPath_SetDrawMode(path, raw.FPDF_FILLMODE_NONE, True)
        raw.FPDFPage_InsertObject(self.page, path)

    def set_rotation(self, degrees):
        self.page.set_rotation(degrees)


class Document:
    def __init__(self):
        self.pdf, self.pages, self.fonts = pdfium.PdfDocument.new(), [], {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.pdf.close()

    def font(self, path):
        if path not in self.fonts:
            with FILE(path, "rb") as file:
                data = file.read()
            self.fonts[path] = raw.FPDFText_LoadFont(self.pdf, (raw.c_ubyte * len(data)).from_buffer_copy(data), len(data), raw.FPDF_FONT_TRUETYPE, True)
        return self.fonts[path]

    def new_page(self, width=595, height=842):
        self.pages.append(Page(self, self.pdf.new_page(width, height)))
        return self.pages[-1]

    def tobytes(self, **how):
        for page in self.pages:
            page.page.gen_content()
        out = BytesIO()
        self.pdf.save(out)
        return again(out.getvalue(), **how) if how else out.getvalue()


def open():
    return Document()


def again(data, packed=False, password=None, owner="owner-x"):
    """The same PDF with its streams packed small, or locked with a password ("" locks it against changes only)."""
    writer = PdfWriter(clone_from=PdfReader(BytesIO(data)))
    if packed:
        for number, item in enumerate(writer._objects):
            if isinstance(item, StreamObject) and "/Filter" not in item:
                writer._objects[number] = item.flate_encode()
    if password is not None:
        writer.encrypt(password, owner, algorithm="AES-256")
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def white(width, height):
    return Image.new("RGB", (width, height), "white")
