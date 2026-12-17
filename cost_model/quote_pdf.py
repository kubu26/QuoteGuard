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
HIDDEN_RENDER_MODE = re.compile(rb"(?<!\S)[+]?0*[37](?:\.0*)?\s+Tr\b")
OTHER_TEXT_OPERATOR = re.compile(rb"(?:^|[\s)\]>])(?:Tj|TJ|'|\x22)(?=$|\s)")
URL = re.compile(r'(?i)[a-z][a-z0-9+.-]*://|\b(?:https?|mailto|file):|www\.')
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?"
FIELD_PATTERNS = {
    "quantity": rf"({NUMBER}) pcs per year",
    "unit_price": rf"EUR ({NUMBER})",
    "tooling": rf"EUR ({NUMBER}) one-time",
    "lead_time_days": rf"({NUMBER}) calendar days?",
}


class PageCells(list):
    """Extracted cells and text operators outside the supported cell syntax."""

    def __init__(self, unexpected_operators):
        super().__init__()
        self.unexpected_operators = unexpected_operators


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
    operators = TEXT_CELL.sub(b'', content)
    operators = re.sub(rb'(?m)%[^\r\n]*', b'', operators)
    cells = PageCells(bool(HIDDEN_RENDER_MODE.search(operators) or OTHER_TEXT_OPERATOR.search(operators)))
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
    if getattr(cells, 'unexpected_operators', False):
        return True

    def short_text(text):
        return bool(text.strip()) and len(text) <= 90 and text.isprintable()

    fixed = {
        (48, 691): 'Quotation',
        (63, 564): 'Item',
        (328, 564): 'Annual quantity',
        (48, 465): 'Quotation details',
        (63, 423): 'Tooling',
        (63, 390): 'Lead time',
        (63, 357): 'Currency',
        (63, 310): 'Payment terms',
        (48, 54): 'Fictional supplier quotation',
    }
    values = {
        (328, 525): FIELD_PATTERNS['quantity'],
        (194, 423): FIELD_PATTERNS['tooling'],
        (194, 390): FIELD_PATTERNS['lead_time_days'],
        (194, 357): r'[A-Z]{3}',
    }
    right = {
        779: r'[A-Z]{2,4}-[0-9]{4}',
        761: r'[0-9]{1,2} [A-Z][a-z]{2} [0-9]{4}',
        564: 'Unit price',
        525: FIELD_PATTERNS['unit_price'],
        54: 'Page 1 of 1',
    }
    seen = set()
    for x, y, text in cells:
        if URL.search(text):
            return True
        pos = (x, y)
        if pos in fixed:
            valid = text == fixed[pos]
        elif pos in values:
            valid = re.fullmatch(values[pos], text)
        elif pos in {(48, 776), (48, 654), (63, 525), (194, 310)}:
            valid = short_text(text)
        elif pos == (48, 632):
            prefix, colon, material = text.partition(':')
            valid = prefix.casefold() == 'material' and colon and short_text(material)
        elif 430 <= x <= 550 and y in right:
            valid = re.fullmatch(right[y], text)
            pos = ('right', y)
        else:
            valid = False
        if not valid or pos in seen:
            return True
        seen.add(pos)
    return False
