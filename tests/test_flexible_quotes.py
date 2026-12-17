import base64
import hashlib
import json
import re
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

from quote_fixtures import ROOT, write_quote

sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from live import snapshot_quotes
from model import QUOTE_LABELS, build_report, check_question, findings, runtime_sources
from quote_pdf import MAX_PDF_BYTES, MAX_TEXT_BYTES, field_text, read_page_cells

ASSUMPTIONS = json.loads((ROOT / 'cost_model/assumptions.json').read_text())
NAMES = ('Precision Bellwick', 'Precision Copperfen', 'Northlake Fabrication', 'Seabrook Machining',
         'Cedarvale Components', 'Hollowmere Works', 'Wrenfield Systems', 'Brightmarsh Engineering')


class FlexibleQuotesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / '.openclaw', prefix='flex-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def fixture(self, count, *, volume=1250):
        folder = self.root / f'set-{count}'
        folder.mkdir()
        for i in reversed(range(count)):
            write_quote(folder / f'{i + 10:02d}-quote with spaces.PDF', NAMES[i],
                        f'{14 + i}.25', 10000 - i * 1000,
                        volume=volume + i if volume != 1250 else volume, days=25 + i)
        return folder

    def test_sorted_runtime_uploads_for_supported_counts(self):
        for count in (2, 3, 5, 8):
            with self.subTest(count=count):
                folder = self.fixture(count)
                manifest, data = snapshot_quotes(folder)
                self.assertEqual(list(manifest), list(QUOTE_LABELS[:count]))
                self.assertEqual(manifest['A']['filename'], '10-quote with spaces.PDF')
                run = str(count) * 24
                for label, (raw, _) in data.items():
                    (self.root / f'quote-{run}-{label}.pdf').write_bytes(raw)
                rows, receipts = runtime_sources(self.root, run, manifest)
                self.assertEqual(receipts, {k: v['sha256'] for k, v in manifest.items()})
                claims = {k: field_text(cells) for k, (_, cells) in rows.items()}
                result = findings(claims, None, ASSUMPTIONS, sources=rows)
                self.assertEqual(len(result['quotes']), count)
                if count > 3:
                    winner = min(result['quotes'], key=lambda q: q['computed']['year_one'])['label']
                    self.assertTrue(all(winner in (p['lower'], p['higher']) for p in result['payback']))
                output = build_report(claims, {k: ['What payment terms can you offer?'] for k in claims},
                                      None, ASSUMPTIONS, 'absent', sources=rows).decode()
                self.assertIn(f'<h2>Quote {QUOTE_LABELS[count - 1]}', output)
                peer = findings(claims, None, sources=rows)
                self.assertEqual(len(peer['quotes']), count)
                self.assertTrue(all('reference' in q['computed'] for q in peer['quotes']))
                named = build_report(claims, {k: ['What payment terms can you offer?'] for k in claims},
                                     None, ASSUMPTIONS, 'absent', sources=rows,
                                     assumptions_name='customer-model.json').decode()
                self.assertIn('Illustrative should-cost EUR 16.33 per piece using customer-model.json', named)

    def test_unreadable_and_tamper_detection(self):
        folder = self.fixture(2)
        (folder / '99-broken.pdf').write_bytes(b'X' * (MAX_PDF_BYTES + 1))
        manifest, data = snapshot_quotes(folder)
        self.assertIsNone(manifest['C']['sha256'])
        run = 'a' * 24
        for label, (raw, _) in data.items():
            (self.root / f'quote-{run}-{label}.pdf').write_bytes(raw)
        sources, _ = runtime_sources(self.root, run, manifest)
        claims = {k: field_text(cells) for k, (_, cells) in sources.items() if cells}
        report = build_report(claims, dict.fromkeys(claims, ['What payment terms can you offer?']),
                              None, ASSUMPTIONS, 'absent', sources=sources).decode()
        self.assertIn('99-broken.pdf', report)
        self.assertIn('Could not be read', report)
        (self.root / f'quote-{run}-A.pdf').write_bytes(b'mutated bytes')
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            runtime_sources(self.root, run, manifest)

    def test_shared_supplier_word_is_not_a_leak(self):
        folder = self.fixture(8)
        claims = {p.name: field_text(read_page_cells(p)) for p in folder.iterdir()}
        result = findings(claims, folder, ASSUMPTIONS)
        first = result['quotes'][0]
        for question in ('Can Precision Bellwick confirm the full scope?', 'Could machining precision improve?'):
            self.assertEqual(check_question(question, first, result), question)
        for supplier in NAMES[1:]:
            self.assertEqual(check_question(f'Could you match {supplier}?', first, result), 'blocked')
        self.assertEqual(check_question('Could Copperfen match the scope?', first, result), 'blocked')

    def test_decompression_limit_on_both_sides(self):
        folder = self.fixture(2)
        template = (ROOT / 'workspace/quote_A.pdf').read_bytes()
        stream = re.search(rb'/Length \d+\s*>>\s*stream\n(.*?)endstream', template, re.S)
        expanded = base64.a85encode(zlib.compress(b'x' * (MAX_TEXT_BYTES + 1)), adobe=True)[2:]
        oversized = (template[:stream.start()] + f'/Length {len(expanded)} >>\nstream\n'.encode()
                     + expanded + b'endstream' + template[stream.end():])
        path = folder / '99-expanded.pdf'
        path.write_bytes(oversized)
        manifest, data = snapshot_quotes(folder)
        self.assertIsNone(manifest['C']['sha256'])
        run = 'b' * 24
        for label, (pdf, _) in data.items():
            (self.root / f'quote-{run}-{label}.pdf').write_bytes(pdf)
        manifest['C']['sha256'] = hashlib.sha256(oversized).hexdigest()
        (self.root / f'quote-{run}-C.pdf').write_bytes(oversized)
        with self.assertRaisesRegex(ValueError, 'stream compression'):
            runtime_sources(self.root, run, manifest)

    def test_volume_mismatch_withholds_comparisons(self):
        folder = self.fixture(3, volume=1000)
        claims = {p.name: field_text(read_page_cells(p)) for p in folder.iterdir()}
        result = findings(claims, folder, ASSUMPTIONS)
        self.assertTrue(all(q['band'] == 'not stated' for q in result['quotes']))
        self.assertEqual(result['payback'], [])
        self.assertIn('not like for like', result['summary'][1])

    def test_demo_peers_and_private_reference_numbers(self):
        folder = ROOT / 'workspace'
        claims = {path.name: field_text(read_page_cells(path)) for path in folder.glob('quote_*.pdf')}
        result = findings(claims, folder)
        self.assertEqual([(q['variance'], q['band']) for q in result['quotes']],
                         [('+18.2%', 'HIGH'), ('-22.4%', 'LOW'), ('+7.2%', 'IN LINE')])
        self.assertEqual([q['label'] for q in result['quotes'] if 'tooling' in q['types']], ['B'])
        self.assertEqual([q['label'] for q in result['quotes'] if 'unit price flag' in q['types']], ['A'])
        a = result['quotes'][0]
        self.assertEqual(check_question('Can you price this at EUR 15.63?', a, result), 'blocked')
        output = build_report(claims, dict.fromkeys('ABC', ['What payment terms can you offer?']),
                              folder, None, 'ignored').decode()
        self.assertNotIn('Should-cost breakdown', output)
        self.assertIn('All quotes could be overpriced together.', output)
        self.assertIn('Vs other quotes’ median', output)
