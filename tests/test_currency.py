"""Check that quotes keep their own currency and are compared only within it."""

import json
import sys
import unittest
from decimal import Decimal
from unittest.mock import patch

from quote_fixtures import ROOT, demo_batch, quote_record
from test_pdf_reader import claims

sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from live import ask_questions, low_scope_question, mixed_currency_warning, validate_run_report
from model import QUOTE_LABELS, build_report, check_question, findings, question_context
from quote_fixtures import document
from source_lines import CHECK, MISSING, verify_fields

ASSUMPTIONS = json.loads((ROOT / 'cost_model/assumptions.json').read_text())
CURRENCIES = ('EUR', 'USD', 'GBP', 'TRY')
SUPPLIERS = ('Bellwick', 'Copperfen', 'Northlake', 'Seabrook', 'Cedarvale', 'Hollowmere', 'Wrenfield', 'Brightmarsh')


def batch(*quotes):
    """Build quotes from (currency, unit price, tooling)."""
    sources, submitted = {}, {}
    for index, (label, (currency, price, tooling)) in enumerate(zip(QUOTE_LABELS, quotes)):
        doc, submitted[label] = quote_record(SUPPLIERS[index], price, tooling, days=30 + index, currency=currency)
        sources[label] = (f'{label}.pdf', doc)
    return sources, submitted


def recorded_reply(label, message, location, *, text_only):
    brief = json.loads(message.rsplit('\n', 1)[1])
    price = f'{brief["quote"].get("currency", "EUR")} {Decimal(brief["quote"]["unit_price"]):,}'
    return {'events': [], 'reply': json.dumps([] if brief['band'] == 'LOW' else [
        f'Which design or process change would reduce the quoted unit price of {price}, and what trade-off would it bring?'])}


def complete_run(quotes, assumptions=None):
    """Follow the runner from findings to the validated report."""
    sources, submitted = batch(*quotes)
    result = findings(submitted, assumptions, sources=sources)
    context = question_context(result)
    with patch('live.agent', side_effect=recorded_reply):
        drafts = ask_questions(context, ROOT)
    report = build_report(submitted, drafts, assumptions, 'absent', sources=sources).decode()
    validate_run_report(report, context)
    return result, report


def read_price(*lines, currency):
    doc = document(['Bellwick', *lines])
    fields, _, _ = verify_fields(doc, claims(supplier=('Bellwick', 1, 'Bellwick'), currency=(currency, 1, lines[-1]),
                                             unit_price=('13.90', 1, lines[-1])))
    return fields['currency'], fields['unit_price']


class CurrencyTests(unittest.TestCase):
    def test_same_currency_batch_gets_the_full_comparison_in_its_own_currency(self):
        for size in (2, 3, 5):
            amounts = [('18.47', 4137), ('13.90', 14800), ('17.35', 4420), ('17.10', 4600), ('16.95', 9900)][:size]
            _, euros = complete_run([('EUR', *amount) for amount in amounts])
            self.assertIn('EUR 13.90', euros)
            for currency in CURRENCIES:
                with self.subTest(currency=currency, size=size):
                    result, report = complete_run([(currency, *amount) for amount in amounts])
                    self.assertEqual(report, euros.replace('EUR', currency))
                    self.assertTrue(all(q['band'] != MISSING for q in result['quotes']))
                    self.assertIn(f'<strong>{currency} ', report)

    def test_mixed_batch_is_compared_only_within_each_currency(self):
        euros = [('EUR', '18.47', 4137), ('EUR', '13.90', 14800)]
        dollars = [('USD', '9.00', 4000), ('USD', '12.00', 2000)]
        result, report = complete_run([*euros, *dollars, ('GBP', '1.00', 10)])
        alone = {'EUR': complete_run(euros)[0], 'USD': complete_run(dollars)[0]}
        for quote in result['quotes'][:4]:
            index = 'AB'.find(quote['label']) if quote['label'] in 'AB' else 'CD'.find(quote['label'])
            expected = alone[quote['fields']['currency']]['quotes'][index]
            with self.subTest(quote=quote['label']):
                for key in ('band', 'variance', 'gap', 'annual_gap', 'year_one', 'spend', 'bar', 'tooling_reference'):
                    self.assertEqual(quote[key], expected[key], key)
        a, b, c, d, e = result['quotes']
        self.assertEqual([q['vs_lowest'] for q in result['quotes']],
                         ['+32.9%', 'lowest in EUR', 'lowest in USD', '+33.3%', '—'])
        self.assertEqual([q['band'] for q in result['quotes']], ['HIGH', 'LOW', 'LOW', 'HIGH', MISSING])
        self.assertEqual({(row['lower'], row['higher']) for row in result['payback']}, {('B', 'A'), ('C', 'D')})
        self.assertIn('Different currencies', report)
        self.assertIn('EUR: A, B', report)
        self.assertIn('USD: C, D', report)
        self.assertIn('GBP: E', report)
        self.assertIn('lowest in EUR</strong>', report)
        self.assertIn('lowest in USD</strong>', report)
        self.assertNotIn('lowest in GBP', report)
        self.assertNotIn('· lowest<', report)
        self.assertIn('only GBP quote', ' '.join(e['flags']))
        self.assertIn('GBP 1.00', report)

    def test_another_currency_never_changes_a_result(self):
        euros = [('EUR', '18.47', 4137), ('EUR', '13.90', 14800), ('EUR', '17.35', 4420)]
        for assumptions in (None, ASSUMPTIONS):
            seen = set()
            for price, tooling in (('0.10', 1), ('17.00', 4300), ('9000.00', 900000)):
                sources, submitted = batch(*euros, ('TRY', price, tooling))
                quotes = findings(submitted, assumptions, sources=sources)
                seen.add(repr([{k: v for k, v in q.items() if k != 'sources'} for q in quotes['quotes'][:3]])
                         + repr(quotes['payback']))
            self.assertEqual(len(seen), 1)

    def test_two_quotes_in_different_currencies_are_not_ranked(self):
        for first in CURRENCIES:
            for second in CURRENCIES:
                if first == second:
                    continue
                for assumptions in (None, ASSUMPTIONS):
                    with self.subTest(first=first, second=second, should_cost=assumptions is not None):
                        result, report = complete_run([(first, '18.47', 4137), (second, '13.90', 14800)], assumptions)
                        self.assertIn('Different currencies', report)
                        self.assertNotIn('lowest', report.replace('Vs lowest unit price', '').casefold())
                        self.assertEqual((result['payback'], result['display']['spend_winners']), ([], {}))
                        self.assertIn(f'{first} 18.47', report)
                        self.assertIn(f'{second} 13.90', report)
                        self.assertNotIn(f'{second} 18.47', report)
                        for quote in result['quotes']:
                            compared = assumptions is not None and quote['fields']['currency'] == 'EUR'
                            self.assertEqual(quote['band'] != MISSING, compared)
                            self.assertEqual(quote['vs_lowest'], '—')

    def test_euro_should_cost_is_never_applied_to_another_currency(self):
        for currency in CURRENCIES[1:]:
            with self.subTest(currency=currency):
                result, report = complete_run([(currency, '18.47', 4137), (currency, '13.90', 14800)], ASSUMPTIONS)
                self.assertEqual([q['band'] for q in result['quotes']], [MISSING, MISSING])
                self.assertEqual([q['vs_lowest'] for q in result['quotes']], ['+32.9%', 'lowest'])
                self.assertIn('Should-cost is in EUR', report)
                self.assertIn('EUR 16.33', report)
                self.assertNotIn('Different currencies', report)

    def test_symbols_and_dollar_prefixes_keep_the_stated_currency(self):
        for text, currency in (('€13.90', 'EUR'), ('£13.90', 'GBP'), ('$13.90', 'USD'), ('US$ 13.90', 'USD'), ('USD $13.90', 'USD'),
                               ('₺13.90', 'TRY'), ('13,90 ₺', 'TRY'), ('13,90 TL', 'TRY'), ('TRY 13.90', 'TRY'),
                               ('CAD $13.90', 'CAD'), ('$13.90 CAD', 'CAD'), ('AUD $13.90', 'AUD'),
                               ('13.90$', 'USD'), ('13,90 $ CAD', 'CAD'), ('$CAD 13.90', 'CAD'), ('C$ 13.90', 'CAD'), ('A$13.90', 'AUD')):
            with self.subTest(text=text):
                self.assertEqual(read_price(f'Unit price: {text}', currency=currency), (currency, Decimal('13.90')))
        for text in ('C$ 13.90', 'A$13.90', 'HK$13.90', 'CAD $13.90', '$13.90 CAD', 'S$ 13.90', '13,90 $ CAD', '$CAD 13.90'):
            for claimed in ('USD', 'EUR'):
                with self.subTest(text=text, claimed=claimed):
                    self.assertNotIn(read_price(f'Unit price: {text}', currency=claimed)[0], ('USD', 'EUR'))
        # A quote that mixes currencies stays unverified as a whole.
        self.assertEqual(read_price('Tooling: USD 4,000', 'Unit price: EUR 13.90', currency='EUR'), (CHECK, CHECK))
        # The English verb is not a currency.
        self.assertEqual(read_price('You can try 500 pieces first.', 'Unit price: EUR 13.90', currency='EUR'),
                         ('EUR', Decimal('13.90')))

    def test_a_bare_dollar_sign_is_reported_as_an_assumption(self):
        for stated, flagged in (('$', True), ('USD', False), ('US$', False)):
            sources, submitted = batch(('USD', '18.47', 4137), ('USD', '13.90', 14800))
            for part in ('pages', 'visible'):
                sources['A'][1][part][0] = [line.replace('USD', stated) for line in sources['A'][1][part][0]]
            for claim in submitted['A'].values():
                if isinstance(claim, dict):
                    claim['line'] = claim['line'].replace('USD', stated)
            a, b = findings(submitted, sources=sources)['quotes']
            with self.subTest(stated=stated):
                self.assertEqual(a['fields']['currency'], 'USD')
                self.assertEqual('without a currency code' in ' '.join(a['flags']), flagged)
                self.assertNotIn('without a currency code', ' '.join(b['flags']))

    def test_questions_name_only_the_quotes_own_currency(self):
        words = {'EUR': ('EUR 18.47', '€18.47', '18.47 euros', '18.47 EUR', '18.47€'), 'USD': ('USD 18.47', '$18.47', '18.47 dollars', 'US$18.47', '18.47$'),
                 'GBP': ('GBP 18.47', '£18.47', '18.47 pounds', '18.47 GBP'), 'TRY': ('TRY 18.47', '₺18.47', '18.47 lira', '18.47 TL')}
        for own in CURRENCIES:
            sources, submitted = batch((own, '18.47', 4137), (own, '13.90', 14800))
            result = findings(submitted, sources=sources)
            quote = result['quotes'][0]
            wording = 'Which process change would reduce the quoted unit price of {}?'
            for currency, amounts in words.items():
                for amount in amounts:
                    with self.subTest(own=own, amount=amount):
                        expected = wording.format(f'{own} 18.47') if currency == own else 'blocked'
                        self.assertEqual(check_question(wording.format(amount), quote, result), expected)
            for draft in ('Which process change would reduce the quoted unit price of C$18.47?',
                          'Which process change would reduce the quoted unit price of 18.47 Canadian dollars?',
                          f'Can you match {own} 13.90?', f'Can you match {own} 18.47?'):
                with self.subTest(own=own, draft=draft):
                    self.assertEqual(check_question(draft, quote, result), 'blocked')
            for draft in ('Could you try 1,250 pieces in one release?'.replace('one', 'a single'),
                          'Which CAD detail would reduce the machining time?'):
                self.assertEqual(check_question(draft, quote, result), draft)

    def test_runner_uses_the_briefs_currency_and_needs_one(self):
        for currency in CURRENCIES:
            brief = {'currency': currency, 'unit_price': '13.90', 'annual_volume_pcs': '1250'}
            self.assertIn(f'in the quote at {currency} 13.90 per piece', low_scope_question(brief))
            with patch('live.agent', return_value={'reply': '[]', 'events': []}) as mock:
                ask_questions({'A': {'band': 'LOW', 'finding_types': [], 'quote': brief}}, ROOT)
            prompt = mock.call_args.args[1]
            self.assertIn(f'show money as {currency} before the amount', prompt)
            self.assertIn(f'the quoted unit price of {currency}', prompt)
        # A sandbox image built before this change sends no currency.
        old = {'unit_price': '13.90', 'annual_volume_pcs': '1250'}
        for band in ('LOW', 'HIGH', MISSING):
            with patch('live.agent') as mock, self.assertRaisesRegex(ValueError, 'currency.*[Rr]ebuild'):
                ask_questions({'A': {'band': band, 'finding_types': [], 'quote': old}}, ROOT)
            mock.assert_not_called()

    def test_runner_warns_about_mixed_currencies(self):
        def briefs(*currencies):
            return {label: {'quote': {'currency': currency}} for label, currency in zip('ABC', currencies)}
        self.assertIsNone(mixed_currency_warning(briefs('EUR', 'EUR', CHECK)))
        self.assertIn('EUR, TRY', mixed_currency_warning(briefs('TRY', 'EUR', 'EUR')))

    def test_demo_has_no_currency_warning(self):
        sources, submitted = demo_batch()
        result = findings(submitted, ASSUMPTIONS, sources=sources)
        self.assertIsNone(result['currency_note'])
        self.assertEqual([q['vs_lowest'] for q in result['quotes']], ['+32.9%', 'lowest', '+24.8%'])


if __name__ == '__main__':
    unittest.main()
