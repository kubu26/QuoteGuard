"""Linux guest PDF extraction with bounded allocation, decoding and page count."""

import io
import json
import logging
import math
import re
import resource
import sys
from pathlib import Path
from collections import Counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from input_bytes import MAX_PAGES, MAX_PDF_BYTES, MAX_TEXT_BYTES
from source_lines import AI_INSTRUCTION

MEMORY_BYTES = 384 * 1024 * 1024
MIN_FONT_POINTS = 4
TEXT_MASK = '[[QG HIDDEN TEXT]]'
FILL = {b'g', b'rg', b'k'}
STROKE = {b'G', b'RG', b'K'}
SHOW = {b'Tj', b'TJ', b"'", b'"'}


def cap_memory(limit=MEMORY_BYTES):
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def transform(matrix, x, y):
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def darkness(operator, operands):
    if operator.lower() == b'k':
        return max(operands)
    return 1 - min(operands)


class Visibility:
    def __init__(self, page, mask):
        self.box = tuple(map(float, page.cropbox))
        self.resources = page.get('/Resources')
        if self.resources is not None:
            self.resources = self.resources.get_object()
        self.mask = mask
        self.style = dict(fill=1, stroke=1, font=0, mode=0, fill_alpha=1, stroke_alpha=1)
        self.stack = []
        self.rectangle = None
        self.painted = []
        self.found_hidden = False
        self.unverified_form = False

    def __call__(self, op, args, cm, tm):
        style = self.style
        if op == b'q':
            self.stack.append(style.copy())
        elif op == b'Q' and self.stack:
            self.style = self.stack.pop()
        elif op in FILL or op in STROKE:
            style['fill' if op in FILL else 'stroke'] = darkness(op, args)
        elif op in (b'cs', b'scn', b'CS', b'SCN', b'sc', b'SC'):
            # A custom colorspace or pattern without a known contrast cannot certify text.
            style['fill' if op.islower() else 'stroke'] = 0
        elif op == b'gs' and args:
            states = (self.resources or {}).get('/ExtGState')
            parameters = states.get_object().get(args[0]) if states is not None else None
            if parameters is not None:
                parameters = parameters.get_object()
                style['fill_alpha'] = parameters.get('/ca', style['fill_alpha'])
                style['stroke_alpha'] = parameters.get('/CA', style['stroke_alpha'])
        elif op == b'Do' and args:
            forms = (self.resources or {}).get('/XObject')
            reference = forms.get_object().get(args[0]) if forms is not None else None
            if reference is not None and reference.get_object().get('/Subtype') == '/Form':
                self.unverified_form = True
        elif op == b're':
            x, y, w, h = args
            corners = [transform(cm, a, b) for a in (x, x + w) for b in (y, y + h)]
            xs, ys = zip(*corners)
            self.rectangle = min(xs), min(ys), max(xs), max(ys)
        elif op in (b'f', b'F', b'f*', b'B', b'B*', b'b', b'b*', b'n', b'S', b's'):
            if self.rectangle and op not in (b'n', b'S', b's'):
                self.painted.append((self.rectangle, style['fill'] * style['fill_alpha']))
            self.rectangle = None
        elif op == b'Tf':
            style['font'] = abs(args[1])
        elif op == b'Tr':
            style['mode'] = args[0]
        elif op in SHOW and args and self.hidden(cm, tm):
            self.found_hidden = True
            self.mask(op, args)

    def hidden(self, cm, tm):
        style = self.style
        point = transform(cm, *transform(tm, 0, 0))
        up = transform(cm, *transform(tm, 0, style['font']))
        left, bottom, right, top = self.box
        if not (left <= point[0] < right and bottom <= point[1] < top):
            return True
        if math.dist(point, up) < MIN_FONT_POINTS or style['mode'] in (3, 7):
            return True
        background = next((tone for (x, y, xx, yy), tone in reversed(self.painted)
                           if x <= point[0] <= xx and y <= point[1] <= yy), 0)
        fill, stroke = (abs(style[color] - background) * style[color + '_alpha']
                        for color in ('fill', 'stroke'))
        mode = style['mode'] % 4
        contrast = (fill, stroke, max(fill, stroke))[mode]
        return contrast < 0.10


def text_lines(text):
    return [line for raw in text.splitlines()
            if (line := re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', raw).strip())]


def extract(data):
    sys.path.insert(0, str(HERE / 'vendor'))
    from pypdf import PdfReader
    from pypdf import apply_configuration
    from pypdf.generic import ArrayObject, TextStringObject

    def mask(operator, operands):
        marker = TextStringObject(TEXT_MASK)
        operands[-1] = ArrayObject([marker]) if operator == b'TJ' else marker

    def reader():
        return PdfReader(io.BytesIO(data), strict=False, root_object_recovery_limit=1000,
                         xref_stream_maximum_entries=10000, xref_rebuild_maximum_entries=10000)

    with apply_configuration(
        disable_legacy_handling=True, zlib_maximum_output_length=MAX_TEXT_BYTES,
        lzw_maximum_output_length=MAX_TEXT_BYTES, run_length_maximum_output_length=MAX_TEXT_BYTES,
        ascii85_maximum_output_length=MAX_TEXT_BYTES, brotli_maximum_output_length=MAX_TEXT_BYTES,
        array_based_stream_maximum_output_length=MAX_TEXT_BYTES,
        stream_decoding_work_maximum_length=MAX_TEXT_BYTES * 4,
        stream_parsing_work_maximum_count=MAX_TEXT_BYTES, page_tree_maximum_entries=128,
        xform_maximum_invocations_per_extraction=64, jbig2dec_binary=None,
    ):
        original, filtered = reader(), reader()
        if original.is_encrypted or not 1 <= len(original.pages) <= MAX_PAGES:
            raise ValueError("Encrypted PDF or page limit exceeded")
        pages, visible, tainted, hidden, total = [], [], [], False, 0
        for raw, page in zip(original.pages, filtered.pages):
            all_lines = text_lines(raw.extract_text(orientations=(0, 90, 180, 270)))
            visitor = Visibility(page, mask)
            shown = text_lines(page.extract_text(orientations=(0, 90, 180, 270),
                                                 visitor_operand_before=visitor))
            public = [line for line in shown if TEXT_MASK not in line and not AI_INSTRUCTION.search(line)]
            # Remove every copy of an exact line that may also have a hidden span.
            counts = Counter(all_lines) - Counter(public)
            unsafe = list(counts)
            if visitor.unverified_form:
                unsafe = all_lines
            explicit = visitor.found_hidden or any(AI_INSTRUCTION.search(line) for line in all_lines + shown)
            hidden |= explicit or visitor.unverified_form
            pages.append(all_lines)
            visible.append([line for line in public if line in all_lines and line not in unsafe])
            tainted.append(unsafe)
            total += sum(len(line.encode()) + 1 for line in all_lines + public)
            if total > MAX_TEXT_BYTES:
                raise ValueError("Quote text exceeds its size limit")
        return dict(status='ok' if any(pages) else 'scan', pages=pages, visible=visible,
                    tainted=tainted, unexpected=hidden)


def main():
    cap_memory()
    # Malformed document errors are represented per file by the supervising process.
    logging.disable(logging.CRITICAL)
    data = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
    if not data.startswith(b'%PDF-') or len(data) > MAX_PDF_BYTES:
        raise ValueError("Invalid PDF bytes")
    print(json.dumps(extract(data), ensure_ascii=False))


if __name__ == '__main__':
    main()
