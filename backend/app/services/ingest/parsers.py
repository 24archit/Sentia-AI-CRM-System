"""Turn any business file into ordered blocks: headings, paragraphs and tables.

Tables stay tables (as Markdown) so prices and slabs keep their column meaning.
Scanned pages and photos go through OCR.
"""

import csv
import email
import email.policy
import io
import re
import statistics
import threading
import zipfile
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

from charset_normalizer import from_bytes

from ...config import get_settings
from ..jobs import PermanentError

MAX_TABLE_ROWS = 20_000
MAX_UNZIPPED = 300 * 1024 * 1024


@dataclass
class Block:
    kind: str  # heading | text | table
    text: str
    level: int = 0
    page: int | None = None
    ocr: bool = False


def _cell(value) -> str:
    return re.sub(r"\s+", " ", "" if value is None else str(value)).replace("|", "\\|").strip()


def markdown_table(rows: list[list]) -> str:
    rows = [[_cell(c) for c in row] for row in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    keep = [i for i in range(width) if any(r[i] for r in rows)]
    lines = ["| " + " | ".join(r[i] for i in keep) + " |" for r in rows]
    return "\n".join([lines[0], "|" + " --- |" * len(keep), *lines[1:]])


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        best = from_bytes(data[:200_000]).best()
        return data.decode(best.encoding if best else "utf-8", errors="replace")


# --- OCR -------------------------------------------------------------------

_ocr_lock = threading.Lock()
_ocr_engines: dict[str, object] = {}


def _ocr_engine(lang: str):
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    if lang not in _ocr_engines:
        params = {"Global.log_level": "error"}
        if lang != "en":
            params |= {"Rec.lang_type": LangRec(lang), "Rec.ocr_version": OCRVersion.PPOCRV5,
                       "Rec.model_type": ModelType.MOBILE}  # fmt: skip
        _ocr_engines[lang] = RapidOCR(params=params)
    return _ocr_engines[lang]


# Set while a document is being read: (PIL image) -> text or None. Used for unsure pages.
better_reader: ContextVar[Callable | None] = ContextVar("better_reader", default=None)


def ocr_image(image) -> str:
    """Read an image with each configured script and keep the most confident result."""
    import numpy as np

    pixels = np.asarray(image.convert("RGB"))
    best, best_score = "", 0.0
    # The models are not thread safe and use every core, so one page at a time.
    with _ocr_lock:
        for lang in [x.strip() for x in get_settings().ocr_languages.split(",") if x.strip()]:
            # The upside-down classifier flips short Hindi words, so it stays off.
            result = _ocr_engine(lang)(pixels, use_cls=False)
            if not result.txts:
                continue
            score = statistics.fmean(result.scores)
            if score > best_score:
                best, best_score = _reading_order(result.boxes, result.txts), score
    ask = better_reader.get()
    if ask and best_score < get_settings().ocr_min_confidence:
        return ask(image) or best
    return best


def _reading_order(boxes, texts) -> str:
    items = sorted(
        (float(b[:, 1].mean()), float(b[:, 0].min()), float(b[:, 1].max() - b[:, 1].min()), t)
        for b, t in zip(boxes, texts, strict=True)
    )
    rows: list[list] = []
    for y, x, height, text in items:
        if rows and abs(rows[-1][0][0] - y) < height * 0.5:
            rows[-1].append((y, x, text))
        else:
            rows.append([(y, x, text)])
    return "\n".join("   ".join(t for _, _, t in sorted(r, key=lambda c: c[1])) for r in rows)


# --- Formats ---------------------------------------------------------------


def parse_pdf(data: bytes) -> list[Block]:
    import pdfplumber
    import pypdfium2

    s = get_settings()
    blocks: list[Block] = []
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as exc:
        raise PermanentError("This PDF is damaged or password protected") from exc
    renderer = None
    with pdf:
        if len(pdf.pages) > s.max_pdf_pages:
            raise PermanentError(f"PDF has more than {s.max_pdf_pages} pages; please split it")
        for number, page in enumerate(pdf.pages, 1):
            tables = page.find_tables()
            boxes = [t.bbox for t in tables]

            def outside(obj, boxes=boxes):
                x, y = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
                return not any(a <= x <= c and b <= y <= d for a, b, c, d in boxes)

            lines = page.filter(outside).extract_text_lines(return_chars=True)
            if not tables and sum(len(ln["text"]) for ln in lines) < 20:
                renderer = renderer or pypdfium2.PdfDocument(data)
                text = ocr_image(renderer[number - 1].render(scale=2.5).to_pil())
                if text:
                    blocks.append(Block("text", text, page=number, ocr=True))
                page.close()
                continue
            items = [(t.bbox[1], Block("table", markdown_table(t.extract()), page=number))
                     for t in tables]  # fmt: skip
            sizes = [c["size"] for ln in lines for c in ln["chars"]]
            body = statistics.median(sizes) if sizes else 0
            paragraph, last_bottom, top = [], None, 0.0
            for ln in lines:
                size = statistics.median(c["size"] for c in ln["chars"])
                gap = last_bottom is not None and ln["top"] - last_bottom > size * 0.8
                crosses = any(top < b[1] < ln["top"] for b in boxes)
                is_heading = size > body * 1.15 and len(ln["text"]) < 140
                if paragraph and (gap or is_heading or crosses):
                    items.append((top, Block("text", "\n".join(paragraph), page=number)))
                    paragraph = []
                if is_heading:
                    level = 1 if size > body * 1.5 else 2
                    items.append((ln["top"], Block("heading", ln["text"], level, number)))
                else:
                    if not paragraph:
                        top = ln["top"]
                    paragraph.append(ln["text"])
                last_bottom = ln["bottom"]
            if paragraph:
                items.append((top, Block("text", "\n".join(paragraph), page=number)))
            blocks += [b for _, b in sorted(items, key=lambda i: i[0]) if b.text]
            page.close()
    if renderer:
        renderer.close()
    return blocks


def parse_docx(data: bytes) -> list[Block]:
    import docx
    from docx.table import Table

    blocks = []
    for item in docx.Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(item, Table):
            blocks.append(Block("table", markdown_table([[c.text for c in r.cells] for r in item.rows])))
            continue
        text = item.text.strip()
        style = (item.style.name if item.style else "") or ""
        if text and (style.startswith("Heading") or style == "Title"):
            digits = re.sub(r"\D", "", style)
            blocks.append(Block("heading", text, int(digits) if digits else 1))
        elif text:
            blocks.append(Block("text", f"- {text}" if "List" in style else text))
    return blocks


def parse_xlsx(data: bytes) -> list[Block]:
    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    blocks = []
    for sheet in book.worksheets:
        rows = []
        for i, row in enumerate(sheet.iter_rows(values_only=True)):
            if i >= MAX_TABLE_ROWS:
                raise PermanentError(f"Sheet '{sheet.title}' has over {MAX_TABLE_ROWS} rows")
            rows.append(row)
        table = markdown_table(rows)
        if table:
            blocks += [Block("heading", sheet.title, 1), Block("table", table)]
    return blocks


def parse_pptx(data: bytes) -> list[Block]:
    from pptx import Presentation

    blocks = []
    for number, slide in enumerate(Presentation(io.BytesIO(data)).slides, 1):
        title = slide.shapes.title
        heading = title.text_frame.text.strip() if title is not None else ""
        blocks.append(Block("heading", heading or f"Slide {number}", 1, number))
        for shape in slide.shapes:
            if title is not None and shape.shape_id == title.shape_id:
                continue
            if shape.has_text_frame and shape.text_frame.text.strip():
                blocks.append(Block("text", shape.text_frame.text.strip(), page=number))
            elif getattr(shape, "has_table", False) and shape.has_table:
                rows = [[c.text for c in r.cells] for r in shape.table.rows]
                blocks.append(Block("table", markdown_table(rows), page=number))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                blocks.append(Block("text", f"Notes: {notes}", page=number))
    return blocks


def parse_csv(data: bytes) -> list[Block]:
    text = decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:8000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if len(rows) > MAX_TABLE_ROWS:
        raise PermanentError(f"File has over {MAX_TABLE_ROWS} rows")
    return [Block("table", markdown_table(rows))]


def parse_html(data: bytes | str) -> list[Block]:
    from bs4 import BeautifulSoup
    from markdownify import markdownify

    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "aside", "form", "noscript", "svg",
                     "iframe", "header"]):  # fmt: skip
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    return parse_markdown(markdownify(str(root), heading_style="ATX", strip=["img", "a"]))


def parse_markdown(text: str) -> list[Block]:
    blocks, buffer, kind, fenced = [], [], "text", False

    def flush():
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            blocks.append(Block(kind, body))
        buffer = []

    for line in text.replace("\r\n", "\n").split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        heading = None if fenced else re.match(r"^(#{1,6})\s+(.+?)\s*#*$", line)
        line_kind = "table" if not fenced and line.lstrip().startswith("|") else "text"
        if heading:
            flush()
            blocks.append(Block("heading", heading[2], len(heading[1])))
        elif not line.strip() and not fenced:
            flush()
        else:
            if line_kind != kind:
                flush()
                kind = line_kind
            buffer.append(line)
    flush()
    return blocks


def parse_email(data: bytes) -> list[Block]:
    msg = email.message_from_bytes(data, policy=email.policy.default)
    head = "\n".join(f"{h}: {msg[h]}" for h in ("From", "To", "Date") if msg[h])
    blocks = [Block("heading", str(msg["Subject"] or "Email"), 1), Block("text", head)]
    body = msg.get_body(preferencelist=("plain", "html"))
    if body:
        content = body.get_content()
        blocks += parse_html(content) if body.get_content_type() == "text/html" else parse_markdown(content)
    for part in msg.iter_attachments():
        name = part.get_filename() or ""
        if extension(name) in PARSERS and extension(name) != "eml":
            blocks.append(Block("heading", f"Attachment: {name}", 1))
            blocks += parse(name, part.get_payload(decode=True) or b"")
    return blocks


def parse_image(data: bytes) -> list[Block]:
    from PIL import Image, ImageOps, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = 60_000_000
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.thumbnail((3500, 3500))
        text = ocr_image(image)
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise PermanentError("This image could not be opened") from exc
    return [Block("text", text, ocr=True)] if text else []


PARSERS = {
    "pdf": parse_pdf, "docx": parse_docx, "xlsx": parse_xlsx, "xlsm": parse_xlsx,
    "pptx": parse_pptx, "csv": parse_csv, "tsv": parse_csv, "html": parse_html, "htm": parse_html,
    "md": lambda d: parse_markdown(decode(d)), "txt": lambda d: parse_markdown(decode(d)),
    "eml": parse_email, "png": parse_image, "jpg": parse_image, "jpeg": parse_image,
    "webp": parse_image, "tif": parse_image, "tiff": parse_image, "bmp": parse_image,
}  # fmt: skip


def extension(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def parse(filename: str, data: bytes) -> list[Block]:
    ext = extension(filename)
    if ext not in PARSERS:
        raise PermanentError(f"'.{ext}' files are not supported")
    if ext in {"docx", "xlsx", "xlsm", "pptx"}:
        try:
            size = sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(data)).infolist())
        except zipfile.BadZipFile as exc:
            raise PermanentError("This Office file is damaged or password protected") from exc
        if size > MAX_UNZIPPED:
            raise PermanentError("This file expands to an unsafe size")
    return PARSERS[ext](data)


def to_markdown(blocks: list[Block]) -> str:
    return "\n\n".join(
        f"{'#' * max(1, min(b.level, 6))} {b.text}" if b.kind == "heading" else b.text for b in blocks
    )
