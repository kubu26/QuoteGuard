"""Generate fictional single-page PDF fixtures in QuoteGuard's supported layout."""

import base64
import re
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def write_quote(path, supplier, unit, tooling, volume=1250, days=37, *,
                part='Machined aluminium bracket', material='EN AW-6082', edit_page=None):
    template = (ROOT / 'workspace/quote_A.pdf').read_bytes()
    stream = re.search(rb'/Length \d+\s*>>\s*stream\n(.*?)endstream', template, re.S)
    page = zlib.decompress(base64.a85decode(stream[1], adobe=True))
    page = page.replace(b'(Norvane Precision Parts)', b'(' + supplier.encode('ascii') + b')')
    page = page.replace(b'(Machined aluminium bracket)', b'(' + part.encode('ascii') + b')')
    page = page.replace(b'(Material: EN AW-6082)', b'(Material: ' + material.encode('ascii') + b')')
    page = page.replace(b'(EUR 18.47)', f'(EUR {unit})'.encode())
    page = page.replace(b'(EUR 4,137 one-time)', f'(EUR {tooling:,} one-time)'.encode())
    page = page.replace(b'(1,250 pcs per year)', f'({volume:,} pcs per year)'.encode())
    page = page.replace(b'(37 calendar days)', f'({days} calendar days)'.encode())
    if edit_page:
        page = edit_page(page)
    data = base64.a85encode(zlib.compress(page), adobe=True)[2:]
    objects = template[:stream.start()] + f'/Length {len(data)} >>\nstream\n'.encode()
    objects += data + b'endstream\nendobj\n'
    offsets = [m.start() for m in re.finditer(rb'^\d+ 0 obj\n', objects, re.M)]
    xref = f'xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n'.encode()
    xref += b''.join(f'{start:010} 00000 n \n'.encode() for start in offsets)
    trailer = (f'trailer\n<< /Size {len(offsets) + 1} /Root 5 0 R /Info 6 0 R >>\n'
               f'startxref\n{len(objects)}\n%%EOF\n').encode()
    path.write_bytes(objects + xref + trailer)
