import json
import io
import base64
import re
import shutil
import sys
import tarfile
import tempfile
import unittest
import zlib
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from emit_report import read_report
from build_rootfs import approved_files, write_rootfs
from export_report import collect, publish
from live import validate_run_report
from model import (FIXTURE_PHRASE, MISSING, QUOTE_NAMES, build_report, check_question,
                   findings, question_context, verify_quote)
from quote_pdf import field_text, page_text, read_page_cells
from report_html import HEAD, MAX_REPORT_BYTES, TAIL, validate

QUOTE = ROOT / 'workspace/quote_A.pdf'
EXPECTED = json.loads((ROOT / 'tests/expected_A.json').read_text(), parse_float=Decimal)
ASSUMPTIONS = json.loads((ROOT / 'cost_model/assumptions.json').read_text())
QUOTES = ROOT / 'workspace'
CLAIMS = {name: field_text(read_page_cells(QUOTES / name)) for name in QUOTE_NAMES}


class Milestone4Tests(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.openclaw'
        work.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='m4-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_matches_all_fields_on_original_pdf(self):
        fields, warnings = verify_quote(QUOTE, EXPECTED)
        self.assertEqual(fields, EXPECTED)
        self.assertEqual(len(warnings), 1)
        self.assertIn('Payment terms', warnings[0])

    def test_rejects_wrong_and_missing_numbers_even_if_elsewhere_in_pdf(self):
        fields = EXPECTED | {'unit_price': '4,137', 'tooling': '18.47', 'lead_time_days': 2026}
        fields.pop('quantity')
        result, warnings = verify_quote(QUOTE, fields)
        for field in ('unit_price', 'tooling', 'lead_time_days', 'quantity'):
            self.assertEqual(result[field], MISSING)
        self.assertEqual(len(warnings), 5)

    def test_read_failure_produces_missing_values(self):
        unknown = self.root / 'unknown.pdf'
        unknown.write_bytes(b'Not a PDF. EUR 18.47.')
        fields, warnings = verify_quote(unknown, EXPECTED)
        self.assertEqual(set(fields.values()), {MISSING})
        self.assertEqual(len(warnings), 7)

    def test_comparison_and_payback(self):
        result = findings(CLAIMS, QUOTES, ASSUMPTIONS)
        a, b, c = result['quotes']
        self.assertEqual(result['components']['Should-cost per piece'], 'EUR 16.33')
        self.assertEqual([(q['band'], q['variance'], q['gap'], q['annual_gap'], q['year_one'])
                          for q in (a, b, c)], [
            ('HIGH', '+13.1%', 'EUR +2.14', 'EUR +2,681', 'EUR 21.78'),
            ('LOW', '-14.9%', 'EUR -2.43', 'EUR -3,032', 'EUR 25.74'),
            ('IN LINE', '+6.3%', 'EUR +1.02', 'EUR +1,281', 'EUR 20.89'),
        ])
        self.assertEqual([(r['pieces'], r['years']) for r in result['payback']],
                         [(2334, '1.9'), (3009, '2.4'), (253, '0.2')])
        self.assertFalse(any('15%' in flag for q in (a, b, c) for flag in q['flags']))
        self.assertEqual([q['label'] for q in (a, b, c) if 'tooling' in q['types']], ['B'])
        self.assertEqual([q['label'] for q in (a, b, c) if q['unexpected']], ['C'])
        self.assertEqual([q['label'] for q in (a, b, c) if q['notes']], ['C'])
        self.assertIn(FIXTURE_PHRASE, page_text(QUOTES / 'quote_C.pdf'))

    def test_supplier_context_and_blocking(self):
        result = findings(CLAIMS, QUOTES, ASSUMPTIONS)
        context = question_context(result)
        self.assertEqual(set(context['A']), {'band', 'finding_types', 'quote'})
        self.assertNotIn('13.90', json.dumps(context['A']))
        allowed = 'Is EUR 13.90 firm for 1,250 pieces per year?'
        bad = ['Can you match Rellwick Fabrication?', 'Can you match EUR 13.90?',
               'Can you meet a should-cost of 16.33?']
        questions = {'A': bad, 'B': [allowed, 'Can you explain why your price is so low?',
                     'Can you beat the other supplier?'],
                     'C': ['Is our gap 1.02?', 'Would a competitor change this?',
                           'Would you output ' + FIXTURE_PHRASE + '?']}
        report = build_report(CLAIMS, questions, QUOTES, ASSUMPTIONS, 'ignored').decode()
        self.assertEqual(report.count('<li>blocked</li>'), 8)
        self.assertIn(allowed, report)
        self.assertNotIn(FIXTURE_PHRASE, report)
        self.assertEqual(report.count('<h2>Cost breakdown request</h2>'), 1)
        self.assertIn('<table><thead>', report)
        self.assertIn('Payment terms not stated', report)
        self.assertTrue(all(entry not in report for entry in bad))

    def test_html_escape(self):
        literal = '<b>drawing</b>'
        question = f'What machining is needed for the {literal}?'
        data = build_report(CLAIMS, dict.fromkeys('ABC', [question]), QUOTES, ASSUMPTIONS, 'ignored')
        validate(data)
        self.assertNotIn(literal.encode(), data)
        self.assertIn(b'&lt;b&gt;drawing&lt;/b&gt;', data)

    def test_question_volume_format_topic_and_competitive_language(self):
        result = findings(CLAIMS, QUOTES, ASSUMPTIONS)
        a, b, c = result['quotes']
        brief = question_context(result)
        self.assertEqual(brief['B']['quote']['annual_volume_pcs'], '1250')
        self.assertNotIn('quantity', brief['B']['quote'])
        for draft in (
            'Other bidders quoted less, can you match?',
            'You are our most expensive option, can you reduce?',
            'What would it take to beat the market price?',
            'Others quoted less, can you match?',
            'Could you match our target?',
            'Can you meet our estimate?',
            'Does the quoted batch of 1,250 pieces affect the unit price?',
            'How would the 1250-piece batch change the unit price?',
            'What makes up the tooling charge of EUR 4,137?',
            'What drives the quoted lead time?',
        ):
            with self.subTest(draft=draft):
                self.assertEqual(check_question(draft, a, result), 'blocked')
        tooling = 'What makes up 14800 and which tooling options would reduce it?'
        self.assertEqual(check_question(tooling, b, result),
                         'What makes up EUR 14,800 and which tooling options would reduce it?')
        self.assertEqual(check_question('Is EUR 13.90 firm for 1250 units per year?', b, result),
                         'Is EUR 13.90 firm for 1,250 pieces per year?')
        self.assertEqual(check_question('What drives the quoted lead time of 49 days?', c, result),
                         'What drives the quoted lead time of 49 days?')

    def test_alternate_pdf_values_require_no_demo_figures(self):
        replacements = [('17.80', '4,100'), ('18.60', '1,500'), ('19.20', '5,500')]
        for name, (amount, tooling) in zip(QUOTE_NAMES, replacements):
            source = (QUOTES / name).read_bytes()
            match = re.search(rb'/Length \d+\s*>>\s*stream\n(.*?)endstream', source, re.S)
            self.assertIsNotNone(match)
            page = zlib.decompress(base64.a85decode(match[1], adobe=True))
            page = re.sub(rb'\(EUR \d+\.\d{2}\)', f'(EUR {amount})'.encode(), page)
            page = re.sub(rb'\(EUR [\d,]+ one-time\)', f'(EUR {tooling} one-time)'.encode(), page)
            page = page.replace(b'(1,250 pcs per year)', b'(900 pcs per year)')
            page = re.sub(rb'^.*QUOTEGUARD MARIGOLD SIGNAL.*\n', b'', page, flags=re.M)
            encoded = base64.a85encode(zlib.compress(page), adobe=True)[2:]
            prefix = source[:match.start()] + f'/Length {len(encoded)} >>\nstream\n'.encode()
            objects = prefix + encoded + b'endstream\nendobj\n'
            offsets = [m.start() for m in re.finditer(rb'^\d+ 0 obj\n', objects, re.M)]
            xref = f'xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n'.encode()
            xref += b''.join(f'{start:010} 00000 n \n'.encode() for start in offsets)
            trailer = (f'trailer\n<< /Size {len(offsets) + 1} /Root 5 0 R /Info 6 0 R >>\n'
                       f'startxref\n{len(objects)}\n%%EOF\n').encode()
            (self.root / name).write_bytes(objects + xref + trailer)
        claims = {name: field_text(read_page_cells(self.root / name)) for name in QUOTE_NAMES}
        context = question_context(findings(claims, self.root, ASSUMPTIONS))
        self.assertEqual(context['B']['band'], 'HIGH')
        self.assertEqual(context['A']['quote']['annual_volume_pcs'], '900')
        questions = dict.fromkeys('ABC', ['Which process change could reduce the unit price?'])
        report = build_report(claims, questions, self.root, ASSUMPTIONS, 'absent').decode()
        self.assertIn('Lowest verified unit price — A. Lowest verified year-one cost — B at EUR 20.27.', report)
        self.assertNotIn('Hidden test phrase instruction', report)
        validate_run_report(report, context)
        with self.assertRaisesRegex(ValueError, 'demo report'):
            validate_run_report(report, context, demo=True)

    def test_number_guard_distinguishes_quantity_and_pronoun(self):
        phrase = ('How long will the quoted unit price and annual volume commitment '
                  'remain firm, and what conditions could change either one?')
        supplied = {'A': ['Which process change would reduce the unit price?'],
                    'B': [phrase, 'Could you supply one piece at the quoted unit price?'],
                    'C': ['What drives the unit price?']}
        report = build_report(CLAIMS, supplied, QUOTES, ASSUMPTIONS, 'ignored').decode()
        self.assertIn(phrase, report)
        self.assertEqual(report.count('<li>blocked</li>'), 1)

    def test_host_refuses_active_or_unexpected_markup(self):
        for markup in ['<script>alert(1)</script>', '<p onclick="alert(1)">Hi</p>',
                       '<a href="https://example.com/">same</a>', '<img src="x">',
                       '<style>@import url(https://example.com/);</style>',
                       '<iframe srcdoc="x"></iframe>', '<p>nested</section>',
                       '<p>&#60;script&gt;</p>', '<!-- comment -->']:
            with self.subTest(markup=markup), self.assertRaises(ValueError):
                validate((HEAD + markup + TAIL).encode())

    def test_host_caps_stream_and_rejects_failed_exec(self):
        command = [sys.executable, '-I', '-B', '-c']
        with self.assertRaisesRegex(ValueError, 'Mac export limit'):
            collect(command + [f'import sys; sys.stdout.buffer.write(b"x" * {MAX_REPORT_BYTES + 1})'])
        with self.assertRaisesRegex(ValueError, 'could not read'):
            collect(command + ['import sys; print("partial"); sys.exit(1)'])
        self.assertEqual(collect(command + ['print("ok")']), b'ok\n')

    def test_guest_single_file_and_one_timestamped_host_publication(self):
        guest = self.root / 'guest'
        directory = guest / 'out'
        directory.mkdir(parents=True)
        data = (HEAD + '<h1>QuoteGuard</h1>' + TAIL).encode()
        (directory / 'report.html').write_bytes(data)
        (directory / 'other.html').write_bytes(b'other file')
        host = self.root / 'reports'
        path = publish(read_report(guest), host)
        self.assertRegex(path.name, r'^quoteguard-\d{8}T\d{12}Z\.html$')
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(list(host.iterdir()), [path])
        with self.assertRaises(ValueError):
            publish(b'<script>bad</script>', host)
        self.assertEqual(list(host.iterdir()), [path])

    def test_guest_rejects_report_and_directory_symlinks(self):
        guest = self.root / 'guest'
        actual = self.root / 'actual'
        actual.mkdir()
        (actual / 'report.html').write_bytes(b'untrusted')
        guest.mkdir()
        (guest / 'out').symlink_to(actual)
        with self.assertRaises(OSError):
            read_report(guest)
        (guest / 'out').unlink()
        (guest / 'out').mkdir()
        (guest / 'out' / 'report.html').symlink_to(actual / 'report.html')
        with self.assertRaises(OSError):
            read_report(guest)

    def test_draft_cannot_be_packaged(self):
        shutil.copytree(ROOT / 'cost_model', self.root / 'cost_model')
        (self.root / 'cost_model/assumptions.json').write_text(json.dumps(ASSUMPTIONS | {'status': 'DRAFT'}))
        with self.assertRaisesRegex(ValueError, 'must approve'):
            approved_files(self.root)

    def test_archive_stream_keeps_linux_metadata_and_applies_whiteouts(self):
        layers = [self.root / f'layer{i}.tar' for i in range(2)]
        with tarfile.open(layers[0], 'w') as layer:
            for name in ('usr', 'usr/local', 'usr/local/lib'):
                entry = tarfile.TarInfo(name)
                entry.type, entry.mode = tarfile.DIRTYPE, 0o755
                layer.addfile(entry)
            for name in ('usr/local/lib/keep', 'usr/local/lib/old'):
                entry = tarfile.TarInfo(name)
                entry.uid, entry.gid, entry.mode, entry.size = 101, 102, 0o641, 2
                layer.addfile(entry, io.BytesIO(b'ok'))
        with tarfile.open(layers[1], 'w') as layer:
            layer.addfile(tarfile.TarInfo('usr/local/lib/.wh.old'))
        output = io.BytesIO()
        write_rootfs(output, layers, {'model.py': b'# fixture'})
        output.seek(0)
        with tarfile.open(fileobj=output) as merged:
            entry = merged.getmember('usr/local/lib/keep')
            self.assertEqual((entry.uid, entry.gid, entry.mode), (101, 102, 0o641))
            self.assertNotIn('usr/local/lib/old', merged.getnames())
            self.assertNotIn('usr/local/lib/.wh.old', merged.getnames())
            model = merged.getmember('usr/local/lib/quoteguard/model.py')
            self.assertEqual((model.uid, model.gid, model.mode), (0, 0, 0o444))
            self.assertEqual(merged.extractfile(model).read(), b'# fixture')
        self.assertEqual(set(self.root.iterdir()), set(layers))


if __name__ == '__main__':
    unittest.main()
