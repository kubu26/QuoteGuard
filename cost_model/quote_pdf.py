"""Read the single-page text layout used by QuoteGuard's invented quotes."""

import base64
import os
import re
import stat
import zlib
from pathlib import Path

MAX_PDF_BYTES = 256 * 1024
MAX_TEXT_BYTES = 64 * 1024
PAGE = re.compile(rb"/Type\s*/Page\b")
OBJECT = re.compile(rb"^(\d+) 0 obj\r?\n(.*?)\r?\nendobj\b", re.M | re.S)
STREAM = re.compile(
    rb"<<\s*(?:/Filter\s*\[\s*/ASCII85Decode\s*/FlateDecode\s*\]\s*)?"
    rb"/Length\s+(\d+)\s*>>\s*stream\r?\n(.*?)\r?\n?endstream\s*\Z",
    re.S,
)
COORD = rb"(-?\d+(?:\.\d+)?)"
TEXT_CELL = re.compile(
    rb"^BT 1 0 0 1 " + COORD + rb" " + COORD +
    rb" Tm \(((?:[^()\\]|\\(?:[0-7]{1,3}|[()\\]))*)\) Tj T\* ET$",
    re.M,
)
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?"
FIELD_PATTERNS = {
    "quantity": rf"({NUMBER}) pcs per year",
    "unit_price": rf"EUR ({NUMBER})",
    "tooling": rf"EUR ({NUMBER}) one-time",
    "lead_time_days": rf"({NUMBER}) calendar days?",
}


def read_regular_bytes(path: Path, max_bytes: int = MAX_PDF_BYTES) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Input is not a regular file")
        data = source.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Input exceeds its size limit")
    return data


def parse_page_cells(pdf: bytes) -> list[tuple[float, float, str]]:
    if len(pdf) > MAX_PDF_BYTES or not pdf.startswith(b"%PDF-") or pdf.count(b"%%EOF") != 1:
        raise ValueError("Unsupported quote PDF")
    objects = list(OBJECT.findall(pdf))
    if len({number for number, _ in objects}) != len(objects):
        raise ValueError("Duplicate PDF object")
    pages = [obj for _, obj in objects if PAGE.search(obj)]
    contents = re.search(rb"/Contents\s+(\d+)\s+0\s+R\b", pages[0]) if len(pages) == 1 else None
    stream = STREAM.fullmatch(dict(objects).get(contents[1], b"")) if contents else None
    if not stream or len(stream[2]) != int(stream[1]):
        raise ValueError("Unsupported quote content stream")
    content = stream[2]
    if b"/FlateDecode" in stream[0][:stream.start(2)]:
        compressed = base64.a85decode(content, adobe=True)
        decoder = zlib.decompressobj()
        content = decoder.decompress(compressed, MAX_TEXT_BYTES + 1)
        if not decoder.eof or len(content) > MAX_TEXT_BYTES or decoder.unused_data:
            raise ValueError("Unsupported quote stream compression")
    elif len(content) > MAX_TEXT_BYTES:
        raise ValueError("Quote text exceeds its size limit")
    cells = []
    for x, y, literal in TEXT_CELL.findall(content):
        literal = re.sub(rb"\\([0-7]{1,3}|[()\\])",
                         lambda match: bytes([int(match[1], 8)]) if match[1][:1].isdigit() else match[1],
                         literal)
        cells.append((float(x), float(y), literal.decode("cp1252")))
    if not cells or len(cells) != content.count(b") Tj T* ET"):
        raise ValueError("Unsupported quote text layout")
    return cells


def read_page_cells(path: Path) -> list[tuple[float, float, str]]:
    return parse_page_cells(read_regular_bytes(path))


def field_text(cells):
    """Use labels and cell positions so an unrelated number cannot verify a field."""
    def value_at(label, below=False):
        labels = [(x, y) for x, y, text in cells if text == label]
        if len(labels) != 1:
            return None
        x, y = labels[0]
        if below:
            candidates = [text for cx, cy, text in cells
                          if abs(cx - x) <= 16 and 0 < y - cy <= 55]
        else:
            candidates = [text for cx, cy, text in cells if cy == y and cx > x]
        return candidates[0] if len(candidates) == 1 else None

    title_row = max((y for x, y, _ in cells if x == 48), default=None)
    sources = {"supplier": next((text for x, y, text in cells if x == 48 and y == title_row), None),
               "currency": value_at("Currency"), "payment_terms": value_at("Payment terms")}
    for field, label, below in (
        ("quantity", "Annual quantity", True), ("unit_price", "Unit price", True),
        ("tooling", "Tooling", False), ("lead_time_days", "Lead time", False),
    ):
        match = re.fullmatch(FIELD_PATTERNS[field], value_at(label, below) or "")
        sources[field] = match[1].replace(",", "") if match else None
    return sources


def page_text(path):
    return '\n'.join(text for _, _, text in read_page_cells(path))


def unexpected_text(cells):
    fields = field_text(cells)
    fixed = {
        'Quotation', 'Machined aluminium bracket', 'Material: EN AW-6082',
        'Item', 'Annual quantity', 'Unit price', 'Quotation details', 'Tooling',
        'Lead time', 'Currency', 'Payment terms', 'Fictional supplier quotation',
        'Page 1 of 1',
    }
    for x, y, text in cells:
        if re.search(r'(?i)https?://|www\.', text):
            return True
        if y < 40:
            # Anything in the reserved area below the printed footer is unexpected.
            return True
        if text in fixed or text in (fields['supplier'], fields['currency'], fields['payment_terms']):
            continue
        if y == 779 and re.fullmatch(r'[A-Z]{2,4}-[0-9]{4}', text):
            continue
        if y == 761 and re.fullmatch(r'[0-9]{1,2} [A-Z][a-z]{2} [0-9]{4}', text):
            continue
        if any(re.fullmatch(pattern, text) for pattern in FIELD_PATTERNS.values()):
            continue
        return True
    return False
