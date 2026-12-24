"""Check the optional terms against source lines, costs, and supplier questions."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from quote_fixtures import ROOT, demo_batch, quote_record
from test_pdf_reader import claims

sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from live import ask_questions, low_scope_question, price_question_issue, validate_run_report
from model import (ENGINEERING_FINDING, INCLUDED_ENGINEERING_FINDING, INCLUDED_TOOLING_FINDING,
                   MOQ_FINDING, build_report, check_question, findings, question_context, question_limit)
from source_lines import BUNDLED, CHECK, INCLUDED, MISSING, verify_fields


LOW_QUESTION = ('Can you confirm the full scope is covered and tell us how long the unit price and annual '
                'volume stay firm and under what conditions?')
HIGH_QUESTION = ('Which design or process change would reduce the unit price, and what trade-off would it bring '
                 'for fit or quality?')
MOQ_QUESTION = 'Can you offer scheduled releases against the minimum order?'
TOOLING_QUESTION = 'Which charges make up the tooling amount, and what options would reduce it?'
DEMO_B_BRIEF = {'unit_price': '13.9', 'annual_volume_pcs': '1250', 'tooling': '14800',
                'lead_time_days': '29', 'payment_terms': '45 days from invoice'}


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

    def test_demo_b_template_passes_low_price_checker(self):
        question = low_scope_question(DEMO_B_BRIEF)
        self.assertEqual(question, (
            'Can you confirm the full scope included in the quote at EUR 13.90 per piece for an annual '
            'volume of 1,250 pieces, and state how long the unit price and annual volume will each '
            'remain firm and under what conditions?'
        ))
        self.assertIsNone(price_question_issue([question], 'LOW'))

    def test_demo_b_template_survives_report_filter_unchanged(self):
        sources, submitted = demo_batch()
        assumptions = json.loads((ROOT / 'cost_model/assumptions.json').read_text())
        result = findings(submitted, assumptions, sources=sources)
        quote_b = next(quote for quote in result['quotes'] if quote['label'] == 'B')
        self.assertEqual(quote_b['band'], 'LOW')
        question = low_scope_question(DEMO_B_BRIEF)
        self.assertEqual(check_question(question, quote_b, result), question)

        drafts = {'A': [HIGH_QUESTION], 'B': [question],
                  'C': ['What process change would reduce the unit price?']}
        report = build_report(submitted, drafts, assumptions, 'ignored', sources=sources).decode()
        self.assertIn(f'<li>{question}</li>', report)
        validate_run_report(report, question_context(result), demo=True)

    def test_two_quote_peer_medians_allow_only_own_unit_price(self):
        sources, submitted = demo_batch()
        del sources['C'], submitted['C']
        result = findings(submitted, sources=sources)
        a, b = result['quotes']
        self.assertEqual((a['band'], b['band']), ('HIGH', 'LOW'))
        context = question_context(result)
        high = ('At an annual volume of 1,250 pieces, what specific design or process change would reduce '
                'the quoted unit price of EUR 18.47, and what trade-off would it introduce for fit or quality?')
        low = low_scope_question(context['B']['quote'])
        for quote, question, own, other in ((a, high, '18.47', '13.90'), (b, low, '13.90', '18.47')):
            with self.subTest(supplier=quote['label']):
                self.assertIn(f'EUR {own}', question)
                self.assertEqual(check_question(question.replace(own, other), quote, result), 'blocked')
                self.assertEqual(check_question(question, quote, result), question)

        drafts = {'A': [high], 'B': [low]}
        report = build_report(submitted, drafts, None, 'absent', sources=sources).decode()
        validate_run_report(report, context)

    def test_low_follow_ups_append_to_the_template_and_may_be_empty(self):
        context = {'B': {'band': 'LOW', 'finding_types': ['tooling'], 'quote': DEMO_B_BRIEF}}
        for follow_ups in ([TOOLING_QUESTION], []):
            with self.subTest(follow_ups=follow_ups):
                answer = {'reply': json.dumps(follow_ups), 'events': []}
                with patch('live.agent', return_value=answer):
                    self.assertEqual(ask_questions(context, ROOT),
                                     {'B': [low_scope_question(DEMO_B_BRIEF), *follow_ups]})

    def test_question_prompts_fit_bands_and_each_suppliers_own_findings(self):
        context = {
            'A': {'band': 'LOW', 'finding_types': [MOQ_FINDING, 'tooling'],
                  'quote': {'unit_price': '12.40', 'minimum_order_pcs': '1600',
                            'tooling': '14800', 'annual_volume_pcs': '1250'}},
            'B': {'band': 'HIGH', 'finding_types': [INCLUDED_ENGINEERING_FINDING],
                  'quote': {'engineering': [INCLUDED], 'unit_price': '18.15'}},
            'C': {'band': 'HIGH', 'finding_types': [], 'quote': {'unit_price': '22.25'}},
        }
        replies = [[MOQ_QUESTION, TOOLING_QUESTION],
                   ['How much engineering is included per piece, and when does it end?', HIGH_QUESTION],
                   [HIGH_QUESTION]]
        payloads = [{'reply': json.dumps(items), 'events': []} for items in replies]
        with patch('live.agent', side_effect=payloads) as mock:
            expected = dict(zip(context, replies))
            expected['A'] = [low_scope_question(context['A']['quote']), *replies[0]]
            self.assertEqual(ask_questions(context, ROOT), expected)
        prompts = {call.args[0]: call.args[1] for call in mock.call_args_list}
        low = prompts['questions-A']
        self.assertIn('up to 2 review-only follow-up questions', low)
        self.assertIn('is already supplied', low)
        self.assertIn('smaller minimum orders', low)
        self.assertIn('which charges make up the tooling amount', low)
        self.assertNotIn('18.15', low)
        self.assertIn('when it ends', prompts['questions-B'])
        self.assertIn('design or process change', prompts['questions-B'])
        self.assertIn('trade-off', prompts['questions-C'])
        self.assertIn('up to 2', prompts['questions-C'])
        self.assertTrue(all(call.kwargs['text_only'] for call in mock.call_args_list))

    def test_question_limit_counts_distinct_findings(self):
        self.assertEqual(question_limit('LOW', []), 2)
        self.assertEqual(question_limit('HIGH', ['unit price flag', 'unit price flag']), 2)
        self.assertEqual(question_limit('HIGH', ['unit price flag', 'tooling']), 3)
        self.assertEqual(question_limit('IN LINE', ['tooling', MOQ_FINDING]), 3)
        for band, types in (('IN LINE', ['tooling']), ('HIGH', ['unit price flag']), ('LOW', ['tooling'])):
            context = {'A': {'band': band, 'finding_types': types, 'quote': DEMO_B_BRIEF}}
            response = {'reply': json.dumps([HIGH_QUESTION, MOQ_QUESTION, TOOLING_QUESTION]), 'events': []}
            with patch('live.agent', return_value=response):
                with self.assertRaisesRegex(ValueError, 'Invalid output'):
                    ask_questions(context, ROOT)

    def test_low_checker_still_rejects_missing_scope_or_wrong_order(self):
        for drafts in (
            [MOQ_QUESTION, LOW_QUESTION],
            ['How long does the quoted price stay firm and under what conditions?'],
            ['Can you confirm the full scope and how long the quoted unit price stays firm?'],
        ):
            with self.subTest(drafts=drafts):
                self.assertIsNotNone(price_question_issue(drafts, 'LOW'))

    def test_high_questions_still_require_a_change_and_trade_off(self):
        for draft in (
            'Can you review your unit price?',
            'Which process change would reduce the unit price?',
            'What trade-off would a process change introduce?',
        ):
            with self.subTest(draft=draft):
                context = {'A': {'band': 'HIGH', 'finding_types': ['tooling', MOQ_FINDING], 'quote': {}}}
                with patch('live.agent', return_value={'reply': json.dumps([draft]), 'events': []}):
                    with self.assertRaisesRegex(ValueError, 'Supplier A question requirement failed'):
                        ask_questions(context, ROOT)

    def test_exported_required_price_questions_must_survive_filtering(self):
        for band, good, filtered in (
            ('LOW', [LOW_QUESTION, MOQ_QUESTION], ['blocked', LOW_QUESTION]),
            ('HIGH', [TOOLING_QUESTION, HIGH_QUESTION], [TOOLING_QUESTION, 'blocked']),
        ):
            def section(questions):
                return ('<h2>Quote A · Fictional Works</h2><h3>Draft questions, review before sending</h3><ul>' +
                        ''.join(f'<li>{question}</li>' for question in questions) + '</ul></section>')

            with self.subTest(band=band):
                context = {'A': {'band': band}}
                validate_run_report(section(good), context)
                with self.assertRaisesRegex(ValueError, 'question requirement failed after filtering'):
                    validate_run_report(section(filtered), context)
