import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from quote_fixtures import ROOT, demo_batch, quote_record, write_quote

sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from live import snapshot_quotes
from model import QUOTE_LABELS, QUOTE_NAMES, build_report, check_question, euro, findings, question_context, runtime_sources
from input_bytes import MAX_PDF_BYTES
from report_html import HEAD, TAIL, validate

ASSUMPTIONS = json.loads((ROOT / 'cost_model/assumptions.json').read_text())
NAMES = ('Precision Bellwick', 'Precision Copperfen', 'Northlake Fabrication', 'Seabrook Machining',
         'Cedarvale Components', 'Hollowmere Works', 'Wrenfield Systems', 'Brightmarsh Engineering')


class FlexibleQuotesTests(unittest.TestCase):
    def setUp(self):
        (ROOT / '.openclaw').mkdir(exist_ok=True)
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

    def records(self, folder, *, volume=1250):
        sources, claims = {}, {}
        for i, path in enumerate(sorted(folder.iterdir())):
            label = QUOTE_LABELS[i]
            doc, claims[label] = quote_record(NAMES[i], f'{14 + i}.25', 10000 - i * 1000,
                                              volume=volume + i if volume != 1250 else volume, days=25 + i)
            sources[label] = (path.name, doc)
        return sources, claims

    def test_demo_snapshot_accepts_committed_workspace_pdfs(self):
        manifest, payloads = snapshot_quotes(ROOT / 'workspace', demo=True)
        self.assertEqual(list(manifest), ['A', 'B', 'C'])
        self.assertEqual([item['filename'] for item in manifest.values()], list(QUOTE_NAMES))
        for label, pdf in payloads.items():
            self.assertEqual(manifest[label]['sha256'], hashlib.sha256(pdf).hexdigest())

    def test_demo_snapshot_rejects_a_changed_but_readable_pdf(self):
        for name in QUOTE_NAMES:
            (self.root / name).write_bytes((ROOT / 'workspace' / name).read_bytes())
        changed = self.root / 'quote_B.pdf'
        write_quote(changed, 'Rellwick Fabrication', '13.91', 14800)
        with self.assertRaisesRegex(ValueError, 'Demo mode accepts only the committed synthetic PDFs'):
            snapshot_quotes(self.root, demo=True)

    def test_sorted_runtime_uploads_for_supported_counts(self):
        for count in (2, 3, 5, 8):
            with self.subTest(count=count):
                folder = self.fixture(count)
                manifest, data = snapshot_quotes(folder)
                self.assertEqual(list(manifest), list(QUOTE_LABELS[:count]))
                self.assertEqual(manifest['A']['filename'], '10-quote with spaces.PDF')
                run = str(count) * 24
                for label, raw in data.items():
                    (self.root / f'quote-{run}-{label}.pdf').write_bytes(raw)
                sources, claims = self.records(folder)
                returned = {data[k]: doc for k, (_, doc) in sources.items()}
                with patch('quote_pdf.read_pdf', side_effect=lambda pdf, **_: returned[pdf]):
                    rows, receipts = runtime_sources(self.root, run, manifest)
                self.assertEqual(rows, sources)
                self.assertEqual(receipts, {k: v['sha256'] for k, v in manifest.items()})
                result = findings(claims, ASSUMPTIONS, sources=rows)
                self.assertEqual(len(result['quotes']), count)
                if count > 3:
                    winner = min(result['quotes'], key=lambda q: q['computed']['year_one'])['label']
                    self.assertTrue(all(winner in (p['lower'], p['higher']) for p in result['payback']))
                output = build_report(claims, {k: ['What payment terms can you offer?'] for k in claims},
                                      ASSUMPTIONS, 'absent', sources=rows).decode()
                self.assertIn(f'<h2>Quote {QUOTE_LABELS[count - 1]}', output)
                peer = findings(claims, sources=rows)
                self.assertEqual(len(peer['quotes']), count)
                self.assertTrue(all('reference' in q['computed'] for q in peer['quotes']))
                peer_report = build_report(claims, {k: ['What payment terms can you offer?'] for k in claims},
                                           None, 'absent', sources=rows)
                validate(peer_report)
                self.assertEqual(peer_report.count(b'<div><span class='), count)
                named = build_report(claims, {k: ['What payment terms can you offer?'] for k in claims},
                                     ASSUMPTIONS, 'absent', sources=rows,
                                     assumptions_name='customer-model.json').decode()
                self.assertIn('Illustrative should-cost EUR 16.33 per piece using customer-model.json', named)

    def test_unreadable_and_tamper_detection(self):
        folder = self.fixture(2)
        sources, claims = self.records(folder)
        (folder / '99-broken.pdf').write_bytes(b'%PDF- broken')
        sources['C'] = ('99-broken.pdf', None)
        manifest, data = snapshot_quotes(folder)
        self.assertEqual(manifest['C']['sha256'], hashlib.sha256(data['C']).hexdigest())
        run = 'a' * 24
        for label, raw in data.items():
            (self.root / f'quote-{run}-{label}.pdf').write_bytes(raw)
        returned = {data[k]: doc for k, (_, doc) in sources.items()}
        with patch('quote_pdf.read_pdf', side_effect=lambda pdf, **_: returned[pdf]):
            actual, _ = runtime_sources(self.root, run, manifest)
        self.assertEqual(actual, sources)
        report = build_report(claims, dict.fromkeys(claims, ['What payment terms can you offer?']),
                              ASSUMPTIONS, 'absent', sources=sources).decode()
        self.assertIn('99-broken.pdf', report)
        self.assertIn('Could not be read', report)
        self.assertEqual(len(findings(claims, sources=sources)['quotes']), 3)
        (self.root / f'quote-{run}-A.pdf').write_bytes(b'mutated bytes')
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            runtime_sources(self.root, run, manifest)

    def test_shared_supplier_word_is_not_a_leak(self):
        folder = self.fixture(8)
        sources, claims = self.records(folder)
        result = findings(claims, ASSUMPTIONS, sources=sources)
        first = result['quotes'][0]
        for question in ('Can Precision Bellwick confirm the full scope?', 'Could machining precision improve?'):
            self.assertEqual(check_question(question, first, result), question)
        for supplier in NAMES[1:]:
            self.assertEqual(check_question(f'Could you match {supplier}?', first, result), 'blocked')
        self.assertEqual(check_question('Could Copperfen match the scope?', first, result), 'blocked')

    def test_mac_limits_bytes_without_parsing(self):
        folder = self.fixture(2)
        (folder / '99-oversized.pdf').write_bytes(b'x' * (MAX_PDF_BYTES + 1))
        manifest, data = snapshot_quotes(folder)
        self.assertIsNone(manifest['C']['sha256'])
        self.assertNotIn('C', data)

    def test_volume_mismatch_withholds_comparisons(self):
        folder = self.fixture(3, volume=1000)
        sources, claims = self.records(folder, volume=1000)
        result = findings(claims, ASSUMPTIONS, sources=sources)
        self.assertTrue(all(q['band'] == 'not stated' for q in result['quotes']))
        self.assertEqual(result['payback'], [])
        self.assertIn('not like for like', result['summary'][1])
        self.assertEqual(result['display']['spend_winners'], {})
        self.assertTrue(all(q['vs_lowest'] == '—' for q in result['quotes']))
        self.assertIn('without ranking', result['display']['spend_note'])
        self.assertTrue(all(q['spend'] for q in result['quotes']))

    def test_demo_peers_and_private_reference_numbers(self):
        sources, claims = demo_batch()
        result = findings(claims, sources=sources)
        self.assertEqual([(q['variance'], q['band']) for q in result['quotes']],
                         [('+18.2%', 'HIGH'), ('-22.4%', 'LOW'), ('+7.2%', 'IN LINE')])
        self.assertEqual([q['label'] for q in result['quotes'] if 'tooling' in q['types']], ['B'])
        self.assertEqual([q['label'] for q in result['quotes'] if 'unit price flag' in q['types']], ['A'])
        a = result['quotes'][0]
        self.assertEqual(check_question('Can you price this at EUR 15.63?', a, result), 'blocked')
        output = build_report(claims, dict.fromkeys('ABC', ['What payment terms can you offer?']),
                              None, 'ignored', sources=sources).decode()
        self.assertNotIn('Should-cost breakdown', output)
        self.assertIn('All quotes could be overpriced together.', output)
        self.assertIn('Vs other quotes’ median', output)

    def test_demo_visuals_and_question_projection(self):
        sources, claims = demo_batch()
        result = findings(claims, ASSUMPTIONS, sources=sources)
        self.assertEqual([q['vs_lowest'] for q in result['quotes']], ['+32.9%', 'lowest', '+24.8%'])
        self.assertEqual([[euro(q['spend'][year], 0) for year in (1, 2, 3)] for q in result['quotes']], [
            ['EUR 27,225', 'EUR 50,312', 'EUR 73,400'],
            ['EUR 32,175', 'EUR 49,550', 'EUR 66,925'],
            ['EUR 26,108', 'EUR 47,795', 'EUR 69,483'],
        ])
        self.assertEqual(result['display']['spend_winners'], {1: ('C',), 2: ('C',), 3: ('B',)})
        self.assertIn('C is lowest for years 1 and 2. B is lowest for year 3.', result['summary'][1])
        self.assertTrue(all(0 <= n <= 100 for q in result['quotes'] for n in q['bar']))
        brief = json.dumps(question_context(result))
        self.assertTrue(all(s not in brief for s in ('32.9%', '24.8%', 'year_one', 'spend', '55,047', 'should-cost')))
        data = build_report(claims, dict.fromkeys('ABC', ['What terms can you offer?']), ASSUMPTIONS, 'ignored', sources=sources)
        self.assertIn(b'<strong>EUR 26,108 \xc2\xb7 lowest</strong>', data)
        self.assertEqual(data.count(b'<div><span class='), 3)

    def test_spend_with_missing_value_is_unranked(self):
        folder = self.fixture(2)
        sources, claims = self.records(folder)
        claims['A']['tooling'] = 'not stated'
        result = findings(claims, sources=sources)
        self.assertEqual(result['display']['spend_winners'], {})
        self.assertIn('value is missing', result['display']['spend_note'])

    def test_chart_width_classes_are_exact_and_bar_only(self):
        self.assertIsNone(validate((HEAD + '<section><div><span class="w0"></span>'
                                   '<span class="w100"></span></div></section>' + TAIL).encode()))
        for unsafe in [
            '<div><span class="w01"></span></div>',
            '<div><span class="w101"></span></div>',
            '<div><span class="w30 w40"></span></div>',
            '<div><span class="w30" class="w40"></span></div>',
            '<div><span class="w30" style="width:50px"></span></div>',
            '<div><span class="w30" onclick="alert(1)"></span></div>',
            '<div><span class="w30&#32;w40"></span></div>',
            '<div><span></span></div>',
            '<p class="w30">No.</p>',
            '<p><span class="w30"></span></p>',
            '<div class="w30"></div>',
        ]:
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                validate((HEAD + '<section>' + unsafe + '</section>' + TAIL).encode())
