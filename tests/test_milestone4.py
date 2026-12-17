import json
import io
import shutil
import sys
import tarfile
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from emit_report import read_report
from build_rootfs import approved_files, write_rootfs
from export_report import collect, publish
from model import MISSING, QUOTE_NAMES, build_report, verify_quote
from quote_pdf import field_text, read_page_cells
from report_html import HEAD, MAX_REPORT_BYTES, TAIL, render, validate

QUOTE = ROOT / 'workspace/quote_A.pdf'
EXPECTED = json.loads((ROOT / 'tests/expected_A.json').read_text(), parse_float=Decimal)
ASSUMPTIONS = json.loads((ROOT / 'cost_model/assumptions.json').read_text())


class Milestone4Tests(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.openclaw'
        work.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='m4-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_matches_all_fields_on_original_pdf(self):
        self.assertEqual(verify_quote(QUOTE, EXPECTED), (EXPECTED, []))

    def test_rejects_wrong_and_missing_numbers_even_if_elsewhere_in_pdf(self):
        fields = EXPECTED | {'unit_price': '4,137', 'tooling': '18.47', 'lead_time_days': 2026}
        fields.pop('quantity')
        result, warnings = verify_quote(QUOTE, fields)
        for field in ('unit_price', 'tooling', 'lead_time_days', 'quantity'):
            self.assertEqual(result[field], MISSING)
        self.assertEqual(len(warnings), 4)

    def test_read_failure_produces_missing_values(self):
        unknown = self.root / 'unknown.pdf'
        unknown.write_bytes(b'Not a PDF. EUR 18.47.')
        fields, warnings = verify_quote(unknown, EXPECTED)
        self.assertEqual(set(fields.values()), {MISSING})
        self.assertIn('Unsupported or unreadable quote PDF', warnings[0])

    def test_question_filter_and_cost_report(self):
        for name in QUOTE_NAMES:
            shutil.copyfile(QUOTE, self.root / name)
        valid = 'What drives the quoted lead time?'
        blocked = [
            'Why does Rellwick Fabrication charge less?',
            'Can you beat EUR 18.47?',
            'Can you beat eighteen euros and forty-seven cents?',
            'Can you match Rellwick Fabrication at €4,137?',
        ]
        drafts = {name: {'fields': EXPECTED.copy(), 'questions': []} for name in QUOTE_NAMES}
        drafts['quote_A.pdf']['questions'] = [valid, *blocked]
        drafts['quote_B.pdf']['fields']['unit_price'] = '37'
        report = build_report(drafts, self.root, ASSUMPTIONS).decode()
        self.assertIn('Assumptions <strong>illustrative</strong>', report)
        self.assertIn('<li>Should-cost per unit <strong>EUR 16.33</strong></li>', report)
        self.assertIn('Unit price vs should-cost <strong>+13.1%</strong>', report)
        self.assertIn('Year-one tooling per piece <strong>EUR 3.31</strong>', report)
        self.assertIn('Payment terms <strong>not stated</strong>', report)
        self.assertNotIn('Unit price more than 15% above should-cost.', report)
        self.assertIn('Quoted lead time (calendar days) 37.', report)
        self.assertIn('Unit price not stated or extracted value does not match the PDF.', report)
        self.assertIn('Annual spend before tooling <strong>EUR 23,087.50</strong>', report)
        self.assertIn(valid, report)
        self.assertEqual(report.count('<li>blocked</li>'), len(blocked))
        for text in blocked:
            self.assertNotIn(text, report)

    def test_three_quotes_price_threshold_and_supplier_specific_numbers(self):
        question = 'Can you provide a breakdown of the unit price?'
        drafts = {}
        for name in QUOTE_NAMES:
            fields = field_text(read_page_cells(ROOT / 'workspace' / name))
            drafts[name] = {'fields': fields, 'questions': [question]}
        report = build_report(drafts, ROOT / 'workspace', ASSUMPTIONS).decode()
        self.assertEqual(report.count('Unit price more than 15% above should-cost.'), 1)
        for supplier, price in [('Norvane Precision Parts', '18.47'),
                                ('Rellwick Fabrication', '14.98'),
                                ('Sablemere Components', '22.40')]:
            section = report.split(f'<h2>{supplier}</h2>', 1)[1].split('</section>', 1)[0]
            self.assertIn(f'{question} Quoted unit price EUR {price}.', section)

    def test_html_escape(self):
        label = '<script>alert("1")</script><img src=x>&'
        data = render(ASSUMPTIONS, {}, [{'supplier': label, 'fields': {'Payment terms': label},
                                      'warnings': [label], 'questions': []}])
        validate(data)
        self.assertNotIn(label.encode(), data)
        self.assertEqual(data.count(b'&lt;script&gt;'), 3)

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
