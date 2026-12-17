"""Check the optional terms against source lines, costs, and supplier questions."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from quote_fixtures import ROOT, demo_batch, quote_record
from test_pdf_reader import claims

sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from live import ask_questions
from model import (ENGINEERING_FINDING, INCLUDED_ENGINEERING_FINDING, INCLUDED_TOOLING_FINDING,
                   MOQ_FINDING, findings, question_context)
from source_lines import BUNDLED, CHECK, INCLUDED, MISSING, verify_fields


def add_term(sources, submitted, label, field, value, line, *, hidden=False):
    doc = sources[label][1]
    doc['pages'][0].append(line)
    doc['tainted' if hidden else 'visible'][0].append(line)
    doc['unexpected'] |= hidden
    submitted[label][field] = claims(**{field: (value, 1, line)})[field]


class QuoteTrapTests(unittest.TestCase):
    def test_moq_at_threshold_stays_unflagged_and_hidden_moq_is_unverified(self):
        sources, submitted = demo_batch()
        for label, value in (('A', 300), ('B', 301)):
            doc, submitted[label] = quote_record(f'Company {label}', '13.40', 4400, volume=1200)
            sources[label] = (f'{label}.pdf', doc)
            add_term(sources, submitted, label, 'moq', value, f'MOQ: {value} pcs')
        add_term(sources, submitted, 'C', 'moq', 900, 'MOQ: 900 pcs', hidden=True)
        a, b, c = findings(submitted, sources=sources)['quotes']
        self.assertNotIn(MOQ_FINDING, a['types'])
        self.assertIn(MOQ_FINDING, b['types'])
        self.assertEqual(c['fields']['moq'], CHECK)
        self.assertNotIn(MOQ_FINDING, c['types'])

    def test_included_tooling_aliases_exclude_median_and_payback(self):
        for text in ('No tooling charge', 'Tooling cost is amortised', 'Tooling: included in the piece price'):
            with self.subTest(text=text):
                sources, submitted = demo_batch()
                a = sources['A'][1]
                for key in ('pages', 'visible'):
                    a[key][0].remove('EUR 4,137 one-time')
                    a[key][0].remove('Tooling')
                add_term(sources, submitted, 'A', 'tooling', INCLUDED, text)
                result = findings(submitted, sources=sources)
                quote_a, b, _ = result['quotes']
                self.assertIn(INCLUDED_TOOLING_FINDING, quote_a['types'])
                self.assertEqual(quote_a['year_one'], 'EUR 18.47')
                self.assertEqual(b['tooling_reference'], 4420)
                self.assertTrue(all('A' not in (p['lower'], p['higher']) for p in result['payback']))

    def test_separate_engineering_changes_spend_and_payback(self):
        sources, submitted = demo_batch()
        add_term(sources, submitted, 'B', 'engineering', 720, 'Development charge: EUR 720 one-time')
        result = findings(submitted, sources=sources)
        self.assertEqual(result['quotes'][1]['year_one'], 'EUR 26.32')
        self.assertEqual(result['quotes'][1]['spend'][1], 32895)
        payback = {(row['lower'], row['higher']): row['pieces'] for row in result['payback']}
        self.assertEqual(payback['B', 'A'], 2491)
        self.assertEqual(payback['B', 'C'], 3218)

    def test_explicit_engineering_total_and_bundled_programming_are_counted_once(self):
        sources, submitted = demo_batch()
        add_term(sources, submitted, 'A', 'engineering', 1000, 'Engineering total: EUR 1,000')
        for key in ('pages', 'visible'):
            sources['A'][1][key][0] += ['Programming: EUR 750', 'First article: EUR 250']
        add_term(sources, submitted, 'B', 'engineering', BUNDLED, 'Programming: EUR 500 (included in tooling)')
        result = findings(submitted, sources=sources)
        a, b, c = result['quotes']
        self.assertEqual((a['fields']['engineering'], a['year_one']), (1000, 'EUR 22.58'))
        self.assertEqual((b['fields']['engineering'], b['year_one']), (BUNDLED, 'EUR 25.74'))
        self.assertNotIn(ENGINEERING_FINDING, b['types'])
        self.assertEqual(c['fields']['engineering'], MISSING)

    def test_multiple_separate_components_keep_exact_citations(self):
        sources, submitted = demo_batch()
        a = sources['A'][1]
        add_term(sources, submitted, 'A', 'engineering', 600, 'Programming: EUR 600')
        programming = submitted['A']['engineering']
        add_term(sources, submitted, 'A', 'engineering', 350, 'First article: EUR 350')
        submitted['A']['engineering'] = [programming, submitted['A']['engineering']]
        result = findings(submitted, sources=sources)
        q = result['quotes'][0]
        self.assertEqual(q['fields']['engineering'], 950)
        self.assertEqual(q['sources']['engineering'], ((1, 'Programming: EUR 600'), (1, 'First article: EUR 350')))
        self.assertEqual(question_context(result)['A']['quote']['engineering'], ['600', '350'])
        for key in ('pages', 'visible'):
            a[key][0].append('Programming: EUR 600')
        # An identical repeated line is a duplicate, so the total stays the same.
        self.assertEqual(verify_fields(a, submitted['A'])[0]['engineering'], 950)
        for key in ('pages', 'visible'):
            a[key][0].append('Programming: EUR 700')
        self.assertEqual(verify_fields(a, submitted['A'])[0]['engineering'], CHECK)

    def test_question_prompts_use_own_findings_before_general_price_reduction(self):
        context = {
            'A': {'band': 'LOW', 'finding_types': [MOQ_FINDING, 'tooling'],
                  'quote': {'minimum_order_pcs': '1600', 'tooling': '14800', 'annual_volume_pcs': '1250'}},
            'B': {'band': 'HIGH', 'finding_types': [INCLUDED_ENGINEERING_FINDING],
                  'quote': {'engineering': [INCLUDED], 'unit_price': '18.15'}},
            'C': {'band': 'HIGH', 'finding_types': [], 'quote': {'unit_price': '22.25'}},
        }
        with patch('live.agent', return_value={'reply': json.dumps(['Can you confirm quoted details?']), 'events': []}) as mock:
            self.assertEqual(set(ask_questions(context, ROOT)), set(context))
        prompts = {call.args[0]: call.args[1] for call in mock.call_args_list}
        self.assertIn('smaller minimum orders', prompts['questions-A'])
        self.assertIn('which charges make up the tooling amount', prompts['questions-A'])
        self.assertNotIn('18.15', prompts['questions-A'])
        self.assertIn('when it ends', prompts['questions-B'])
        self.assertNotIn('design or process change', prompts['questions-B'])
        self.assertIn('design or process change', prompts['questions-C'])
        self.assertTrue(all(call.kwargs['text_only'] for call in mock.call_args_list))
