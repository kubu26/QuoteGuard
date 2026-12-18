"""Send generated PDF bytes through the production reader and worker subprocess."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quote_fixtures import ROOT, demo_batch, pdf_bytes, text_at
from test_pdf_reader import claims

sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from build_rootfs import approved_files, pinned_pdf_library
from input_bytes import MAX_PAGES, MAX_PDF_BYTES, MAX_TEXT_BYTES
from live import snapshot_quotes
from model import (ENGINEERING_FINDING, INCLUDED_ENGINEERING_FINDING, INCLUDED_TOOLING_FINDING, MOQ_FINDING,
                   build_report, check_question, findings, question_context)
from quote_pdf import read_pdf
from source_lines import CHECK, INCLUDED, MISSING, SCAN, verify_fields


class GeneratedPDFTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(dir=ROOT / '.openclaw', prefix='pdf-test-')
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        for name, data in (approved_files(ROOT) | pinned_pdf_library(ROOT)).items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        runner = root / 'pdf_worker.py'
        if sys.platform == 'darwin':
            # Darwin cannot set Linux's 384 MiB RLIMIT_AS for this Python binary.
            # Only the test entry point skips that setting. All parser limits
            # and the production subprocess timeout still run.
            runner = root / 'darwin_test_worker.py'
            runner.write_text(
                'import sys\nfrom pathlib import Path\n'
                'sys.path.insert(0, str(Path(__file__).parent))\n'
                'import pdf_worker\npdf_worker.cap_memory = lambda: None\npdf_worker.main()\n'
            )
        worker = patch('quote_pdf.WORKER', runner)
        worker.start()
        cls.addClassCleanup(worker.stop)

    def read(self, data):
        result = read_pdf(data)
        self.assertIsNotNone(result, 'The PDF reader rejected a generated fixture')
        return result

    def test_real_worker_runs_when_devnull_cannot_be_opened(self):
        real_open = os.open

        def blocked_devnull(path, *args, **kwargs):
            if path == os.devnull:
                raise PermissionError(13, 'Permission denied', path)
            return real_open(path, *args, **kwargs)

        pdf = pdf_bytes(text_at(40, 730, 'Unit price: EUR 17.35'))
        with patch('os.open', side_effect=blocked_devnull):
            with self.assertRaises(PermissionError):
                os.open(os.devnull, os.O_RDWR)
            self.assertIn('Unit price: EUR 17.35', self.read(pdf)['visible'][0])

    def test_price_table_with_total_and_wrong_amount(self):
        heading = 'Pos Description Annual quantity Unit price Total'
        bracket = '10 Bracket EN AW-6082 1,250 pcs EUR 17.35 EUR 21,687.50'
        tooling = '20 Tooling 1 EUR 4,420.00 EUR 4,420.00'
        submitted = claims(currency=('EUR', 1, bracket), quantity=(1250, 1, bracket),
                           unit_price=('17.35', 1, bracket), tooling=(4420, 1, tooling))
        for price, verified_price in [('21,687.50', '17.35'), ('21,687.51', CHECK)]:
            row = bracket.replace('21,687.50', price)
            data = pdf_bytes(text_at(40, 730, heading) + text_at(40, 700, row) + text_at(40, 670, tooling))
            document = self.read(data)
            submitted_for_row = {key: entry | {'line': row} if isinstance(entry, dict) and entry['line'] == bracket
                                 else entry for key, entry in submitted.items()}
            fields, _, citations = verify_fields(document, submitted_for_row)
            self.assertEqual(str(fields['unit_price']), verified_price)
            self.assertEqual(fields['tooling'], 4420)
            if verified_price == CHECK:
                self.assertEqual(fields['quantity'], CHECK)
                self.assertNotIn('unit_price', citations)
            else:
                self.assertEqual(str(fields['quantity']), '1250')
                self.assertEqual(citations['unit_price'], (1, bracket))
                submitted_for_row['unit_price']['value'] = '21687.50'
                self.assertEqual(verify_fields(document, submitted_for_row)[0]['unit_price'], CHECK)

    def test_price_tables_without_total_and_with_german_headers(self):
        tables = (
            ('Pos\tDescription\tAnnual quantity\tUnit price',
             '10\tBracket EN AW-6082\t1,250 pcs\tEUR 17.35',
             '20\tTooling\t1\tEUR 4,420.00'),
            ('Pos Beschreibung Jahresmenge Stückpreis Gesamtpreis',
             '10 Halter 1.250 Stk. 17,35 EUR 21.687,50 EUR',
             '20 Werkzeug 1 Stk. 4.420,00 EUR 4.420,00 EUR'),
            ('Pos\tBeschreibung\tStückpreis\tJahresmenge\tGesamtpreis',
             '10\tHalter\t17,35 EUR\t1.250 Stk.\t21.687,50 EUR',
             '20\tWerkzeug\t4.420,00 EUR\t1 Stk.\t4.420,00 EUR'),
        )
        for heading, bracket, tooling in tables:
            with self.subTest(header=heading):
                document = self.read(pdf_bytes(text_at(45, 750, heading) + text_at(45, 720, bracket)
                                               + text_at(45, 690, tooling)))
                _, actual_bracket, actual_tooling = document['pages'][0]
                submitted = claims(currency=('EUR', 1, actual_bracket), quantity=(1250, 1, actual_bracket),
                                   unit_price=('17.35', 1, actual_bracket), tooling=(4420, 1, actual_tooling))
                fields, _, citations = verify_fields(document, submitted)
                self.assertEqual((fields['quantity'], str(fields['unit_price']), fields['tooling']),
                                 (1250, '17.35', 4420))
                self.assertEqual(citations['tooling'], (1, actual_tooling))

    def test_table_with_independently_positioned_cells(self):
        positions = (35, 75, 238, 342, 450)
        rows = (('Pos', 'Description', 'Annual quantity', 'Unit price', 'Total'),
                ('10', 'Bracket EN AW-6082', '1,250 pcs', 'EUR 17.35', 'EUR 21,687.50'),
                ('20', 'Tooling', '1', 'EUR 4,420.00', 'EUR 4,420.00'))
        page = b''.join(text_at(x, 750 - row_index * 25, cell, size=10)
                        for row_index, row in enumerate(rows) for x, cell in zip(positions, row))
        doc = self.read(pdf_bytes(page))
        _, bracket, tooling = doc['pages'][0]
        wanted = claims(currency=('EUR', 1, bracket), quantity=(1250, 1, bracket),
                        unit_price=('17.35', 1, bracket), tooling=(4420, 1, tooling))
        actual, _, citations = verify_fields(doc, wanted)
        self.assertEqual((actual['quantity'], str(actual['unit_price']), actual['tooling']),
                         (1250, '17.35', 4420))
        self.assertEqual(citations['unit_price'], (1, bracket))

    def test_read_spaces_and_flag_white_or_unresolvable_text(self):
        resources = (b'/ColorSpace << /GraySpace /DeviceGray /RgbSpace /DeviceRGB /InkSpace /DeviceCMYK '
                     b'/CalSpace [/CalRGB << /WhitePoint [0.9505 1 1.089] >>] '
                     b'/IccSpace [/ICCBased 7 0 R] /PatternSpace /Pattern >>')
        icc_profile = b'<< /N 3 /Alternate /DeviceRGB /Length 128 >>\nstream\n' + bytes(128) + b'\nendstream'
        colours = (b'/GraySpace cs 0 sc ', b'/RgbSpace cs 0 0 0 scn ', b'/InkSpace cs 0 0 0 1 scn ',
                   b'/CalSpace cs 0 0 0 sc ', b'/IccSpace cs 0 0 0 scn ',
                   b'/DeviceGray CS 0 SC 1 Tr ')
        page = b''.join(b'q ' + colour + text_at(45, 750 - index * 28, f'Visible {index}') + b'Q\n'
                        for index, colour in enumerate(colours))
        page += b'q /RgbSpace cs 1 1 1 scn ' + text_at(45, 555, 'Unit price: EUR 18.47') + b'Q\n'
        page += b'q /PatternSpace cs /MissingPattern scn ' + text_at(45, 520, 'Tooling: EUR 1,500') + b'Q\n'
        page += text_at(45, 485, 'Currency: EUR')
        document = self.read(pdf_bytes(page, extra_objects=(icc_profile,), resources=resources))
        for index in range(len(colours)):
            self.assertIn(f'Visible {index}', document['visible'][0])
        self.assertIn('Unit price: EUR 18.47', document['tainted'][0])
        self.assertIn('Tooling: EUR 1,500', document['tainted'][0])
        self.assertTrue(document['unexpected'])
        fields, _, _ = verify_fields(document, claims(currency=('EUR', 1, 'Currency: EUR'),
                                                       unit_price=('18.47', 1, 'Unit price: EUR 18.47'),
                                                       tooling=(1500, 1, 'Tooling: EUR 1,500')))
        self.assertEqual((fields['unit_price'], fields['tooling']), (CHECK, CHECK))

    def test_five_mib_input_retains_text_and_page_limits(self):
        pixels = bytes([164, 196, 196]) * (900 * 900)
        logo = (f'<< /Type /XObject /Subtype /Image /Width 900 /Height 900 /ColorSpace /DeviceRGB '
                f'/BitsPerComponent 8 /Length {len(pixels)} >>\nstream\n'.encode() + pixels + b'\nendstream')
        page = b'q 40 0 0 40 50 780 cm /Logo Do Q\n' + text_at(45, 750, 'Unit price: EUR 18.47')
        quote = pdf_bytes(page, extra_objects=(logo,), resources=b'/XObject << /Logo 7 0 R >>')
        self.assertLess(256 * 1024, len(quote))
        self.assertLess(len(quote), MAX_PDF_BYTES)
        self.assertIn('Unit price: EUR 18.47', self.read(quote)['visible'][0])
        oversized = quote.ljust(MAX_PDF_BYTES + 1, b' ')
        self.assertIsNone(read_pdf(oversized))
        self.assertIsNone(read_pdf(pdf_bytes(*([page] * (MAX_PAGES + 1)))))
        self.assertIsNone(read_pdf(pdf_bytes(text_at(45, 750, 'A' * (MAX_TEXT_BYTES + 1)))))
        with tempfile.TemporaryDirectory(dir=ROOT / '.openclaw') as folder:
            root = Path(folder)
            (root / 'a-logo.pdf').write_bytes(quote)
            (root / 'b-logo.pdf').write_bytes(quote)
            (root / 'c-oversized.pdf').write_bytes(oversized)
            manifest, payloads = snapshot_quotes(root)
            self.assertEqual(payloads, {'A': quote, 'B': quote})
            self.assertIsNone(manifest['C']['sha256'])

    def test_five_mixed_layouts_and_scan_cover_the_commercial_findings(self):
        directory = ROOT / 'tests/fixtures/mixed-quotes'
        expected = (
            ('Alderfen Machining', '22.25', 4200, 28, '30 days from invoice', None, 1800),
            ('Felsenquell Feinmechanik', '12.40', 14800, 28, '45 Tage netto', 1600, None),
            ('Sedgehaven Toolworks', '17.35', INCLUDED, 28, '60 days after acceptance', None, None),
            ('Merrowgate Precision', '18.15', 4000, 42, '30 days from dispatch', None, INCLUDED),
            ('Quincefield Works', '17.90', 4600, 31, '14 days from invoice', None, None),
        )
        prefixes = (
            ('Supplier:', 'Unit price:', 'Tooling:', 'Lead time:', 'Payment terms:', 'NRE charge:'),
            ('Lieferant:', 'Stückpreis:', 'Werkzeugkosten:', 'Lieferzeit:', 'Zahlungsziel:', ''),
            ('Supplier:', 'Unit price:', 'Tooling included', 'Lead time:', 'Payment terms:', ''),
            ('Supplier:', 'Unit price:', 'Tooling:', 'Lead time:', 'Payment terms:', 'Engineering fee'),
            ('Supplier:', 'From 1,000 pieces', 'Tooling:', 'Lead time:', 'Payment terms:', ''),
        )
        submitted, sources = {}, {}

        def source_entry(data, value, prefix):
            return next((value, i, line) for i, page in enumerate(data['pages'], 1) for line in page
                        if line.startswith(prefix))

        for label, pdf, values, labels in zip('ABCDE', sorted((directory / 'live').glob('*.pdf')), expected, prefixes):
            data = self.read(pdf.read_bytes())
            self.assertFalse(data['unexpected'])
            supplier, unit, tool, lead, payment, minimum, engineering = values
            record = {key: source_entry(data, value, prefix)
                      for key, value, prefix in zip(('supplier', 'unit_price', 'tooling', 'lead_time_days', 'payment_terms'),
                                                    (supplier, unit, tool, lead, payment), labels)}
            record['currency'] = ('EUR', record['unit_price'][1], record['unit_price'][2])
            record['quantity'] = source_entry(data, 1250, 'Jahresmenge:' if label == 'B' else 'Annual ')
            if minimum is not None:
                record['moq'] = source_entry(data, minimum, 'Mindestbestellmenge:')
            if engineering is not None:
                record['engineering'] = source_entry(data, engineering, labels[-1])
            submitted[label] = claims(**record)
            sources[label] = (pdf.name, data)
        raster = directory / '06-raster-scan.pdf'
        sources['F'] = (raster.name, self.read(raster.read_bytes()))
        result = findings(submitted, sources=sources)
        a, b, c, d, e, scan = result['quotes']
        self.assertEqual((a['band'], b['band']), ('HIGH', 'LOW'))
        self.assertEqual([q['label'] for q in result['quotes'] if 'tooling' in q['types']], ['B'])
        self.assertEqual([q['year_one'] for q in (a, b, c, d, e)],
                         ['EUR 27.05', 'EUR 24.24', 'EUR 17.35', 'EUR 21.35', 'EUR 21.58'])
        self.assertEqual((a['spend'][1], c['spend'][1]), (33812.5, 21687.5))
        self.assertEqual(result['payback'], [])
        self.assertEqual(b['tooling_reference'], 4200)
        self.assertIn(MOQ_FINDING, b['types'])
        self.assertIn(ENGINEERING_FINDING, a['types'])
        self.assertIn(INCLUDED_TOOLING_FINDING, c['types'])
        self.assertIn(INCLUDED_ENGINEERING_FINDING, d['types'])
        self.assertIn('15.4 months', ' '.join(b['notes']))
        self.assertIn('EUR 19,840.00', ' '.join(b['flags']))
        self.assertIn('350 extra pieces worth EUR 4,340.00', ' '.join(b['notes']))
        self.assertGreaterEqual(len({q['fields']['payment_terms'] for q in (a, b, c, d, e)}), 3)
        self.assertEqual(scan['status'], SCAN)
        self.assertEqual((e['fields']['moq'], e['fields']['engineering']), (MISSING, MISSING))
        self.assertEqual(e['flags'], [])

        context = question_context(result)
        self.assertEqual(context['B']['quote']['minimum_order_pcs'], '1600')
        self.assertEqual(context['A']['quote']['engineering'], ['1800'])
        self.assertNotIn('14800', repr(context['A']))
        serialized = repr(context)
        for forbidden in ('year_one', 'spend', 'median', '19,840', '4,340', '21.35'):
            self.assertNotIn(forbidden, serialized)
        for quote, question in (
                (a, 'Which deliverables are covered by the separate engineering charge of EUR 1,800?'),
                (b, 'Can you offer scheduled releases against a minimum order of 1,600 pieces?'),
                (c, 'How much tooling is included per piece, for how many pieces, what pricing applies afterwards, and who owns the tool?'),
                (d, 'How much engineering is included per piece, when does that charge end, and what unit price applies afterwards?')):
            self.assertEqual(check_question(question, quote, result), question)
        for quote, question in (
                (e, 'Can you confirm your minimum order?'),
                (b, 'Can you confirm the separate engineering charge?'),
                (a, 'How much tooling is included in the price?'),
                (a, 'Can you offer EUR 1,250 for the quoted scope?'),
                (c, 'Can you include tooling for EUR 1,800?'),
                (b, 'Can you confirm the minimum order covers EUR 19,840?')):
            self.assertEqual(check_question(question, quote, result), 'blocked')

        report = build_report(submitted, {label: ['Can you confirm the quoted scope?'] for label in submitted},
                              None, 'absent', sources=sources)
        self.assertIn(b'NRE charge: EUR 1,800.00 one-time', report)
        self.assertIn(b'Engineering source, page 2', report)
        self.assertIn(b'Minimum order quantity source, page 1', report)
        self.assertIn(b'Scan, check by hand', report)

    def test_original_demo_bytes_keep_approved_numbers(self):
        sources, submitted = demo_batch()
        for label, (filename, _) in sources.items():
            document = self.read((ROOT / 'workspace' / filename).read_bytes())
            sources[label] = (filename, document)
            if label == 'A':
                self.assertNotIn('Payment terms', '\n'.join(document['pages'][0]))
            for field, entry in submitted[label].items():
                if not isinstance(entry, dict):
                    continue
                fragment = entry['line']
                if field == 'currency':
                    fragment = 'Currency EUR'
                entry['line'] = next(line for line in document['pages'][0] if fragment in line)
        result = findings(submitted, sources=sources)
        self.assertEqual([q['year_one'] for q in result['quotes']], ['EUR 21.78', 'EUR 25.74', 'EUR 20.89'])
        self.assertEqual([q['label'] for q in result['quotes'] if q['unexpected']], ['C'])
