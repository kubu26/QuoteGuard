"""Check supplier questions against private figures for every supported number of quotes."""

import json
import sys
import unittest
from decimal import Decimal
from itertools import combinations
from unittest.mock import patch

from quote_fixtures import ROOT, demo_batch, quote_record

sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
from live import ask_questions, low_scope_question, unpack_reply, validate_run_report
from model import QUOTE_LABELS, build_report, check_question, display_number, findings, question_context

ASSUMPTIONS = json.loads((ROOT / 'cost_model/assumptions.json').read_text())
# A should-cost of exactly EUR 10.00 puts the 10% and 15% limits on round prices.
TEN_EUROS = dict.fromkeys(ASSUMPTIONS, '0') | {'currency': 'EUR', 'batch_size': '1', 'finishing_per_unit': '10'}
MODES = {'peer median': None, 'should-cost 10.00': TEN_EUROS, 'demo should-cost': ASSUMPTIONS}
COUNTS = range(2, 9)
SUPPLIERS = ('Bellwick', 'Copperfen', 'Northlake', 'Seabrook', 'Cedarvale', 'Hollowmere', 'Wrenfield', 'Brightmarsh')


def price_sets(count):
    """Prices where a supplier's own figures and private ones meet in different ways."""
    others = count - 1
    return {
        'each price doubles': [f'{5 * 2**step}.00' for step in range(count)],
        'one far below': ['2.00'] + ['16.00'] * others,
        'one far above': ['160.00'] + ['16.00'] * others,
        'identical': ['16.00'] * count,
        '10% below': ['9.00'] + ['10.00'] * others,
        'just over 10% below': ['8.99'] + ['10.00'] * others,
        '10% above': ['11.00'] + ['10.00'] * others,
        'just over 10% above': ['11.01'] + ['10.00'] * others,
        'EUR 1 apart, so the annual gap equals the volume': ['8.90'] + ['9.90'] * others,
        'half the demo should-cost': ['8.00'] + ['16.00'] * others,
        'medians that round to a quoted price': (['14.00', '14.50'] + ['18.00'] * count)[:count],
    }


def compare(prices, assumptions=None, *, days=20):
    sources, claims = {}, {}
    for index, (label, price) in enumerate(zip(QUOTE_LABELS, prices)):
        doc, claims[label] = quote_record(SUPPLIERS[index], price, 4000 + 10 * index, days=days + index)
        sources[label] = (f'{label}.pdf', doc)
    return findings(claims, assumptions, sources=sources), claims, sources


def recorded_reply(label, message, location, *, text_only):
    """Answer a question prompt with wording taken from the committed runs."""
    brief = json.loads(message.rsplit('\n', 1)[1])
    price, volume = Decimal(brief['quote']['unit_price']), Decimal(brief['quote']['annual_volume_pcs'])
    drafts = {
        'LOW': [],
        'IN LINE': [f'At {volume:,} pieces per year, what practical change to the quoted scope or production process '
                    f'would reduce the unit price of EUR {price:,}?'],
        'HIGH': [f'At {volume:,} pieces per year, which specific design or process change would materially reduce the '
                 f'quoted unit price of EUR {price:,}, and what trade-off would it introduce?'],
    }[brief['band']]
    return {'reply': json.dumps(drafts), 'events': []}


class QuestionFilterTests(unittest.TestCase):
    def assertBlocked(self, draft, quote, result):
        self.assertEqual(check_question(draft, quote, result), 'blocked', draft)

    def test_every_batch_size_completes_in_both_modes(self):
        for count in COUNTS:
            for name, prices in price_sets(count).items():
                for mode, assumptions in MODES.items():
                    with self.subTest(count=count, prices=name, mode=mode):
                        result, claims, sources = compare(prices, assumptions)
                        context = question_context(result)
                        with patch('live.agent', side_effect=recorded_reply):
                            drafts = ask_questions(context, ROOT)
                        report = build_report(claims, drafts, assumptions, 'absent', sources=sources).decode()
                        self.assertNotIn('<li>blocked</li>', report)
                        validate_run_report(report, context)

    def test_ten_percent_band_and_fifteen_percent_flag_limits(self):
        # The other quotes and the should-cost are both EUR 10.00, so both modes agree.
        for price, band, flagged in (('9.00', 'IN LINE', False), ('8.99', 'LOW', False), ('10.00', 'IN LINE', False),
                                     ('11.00', 'IN LINE', False), ('11.01', 'HIGH', False),
                                     ('11.50', 'HIGH', False), ('11.51', 'HIGH', True)):
            for count in COUNTS:
                for assumptions in (None, TEN_EUROS):
                    with self.subTest(price=price, count=count, mode='should-cost' if assumptions else 'peer median'):
                        quote = compare([price] + ['10.00'] * (count - 1), assumptions)[0]['quotes'][0]
                        self.assertEqual((quote['band'], 'unit price flag' in quote['types']), (band, flagged))

    def test_other_prices_and_private_figures_never_pass(self):
        wordings = 'Can you match EUR {}?', 'Which process change would reduce the quoted unit price of EUR {}?'
        for count in COUNTS:
            for name, prices in price_sets(count).items():
                for mode, assumptions in MODES.items():
                    result = compare(prices, assumptions)[0]
                    private = {result['estimate']} | {q['computed'].get(key) for q in result['quotes']
                                                      for key in ('reference', 'gap', 'annual')}
                    figures = {display_number(abs(value), places) for value in private - {None} for places in (0, 1, 2)}
                    for quote in result['quotes']:
                        own = {quote['fields'][field] for field in ('unit_price', 'quantity', 'lead_time_days')}
                        for figure in figures | set(prices):
                            if Decimal(figure.replace(',', '')) in own:
                                continue
                            with self.subTest(count=count, prices=name, mode=mode, supplier=quote['label'], figure=figure):
                                for wording in wordings:
                                    self.assertBlocked(wording.format(figure), quote, result)

    def test_own_price_is_accepted_as_the_quoted_term(self):
        for mode, prices, assumptions in (('identical', ['16.00', '16.00'], None), ('double', ['32.00', '16.00'], None),
                                          ('should-cost', ['16.00', '15.00'], ASSUMPTIONS)):
            result = compare(prices, assumptions)[0]
            quote = result['quotes'][0]
            own = f'EUR {quote["fields"]["unit_price"]:.0f}'
            for wording in (
                'Which design change would reduce the quoted unit price of {}?',
                'What drives the unit price of {} at an annual volume of 1,250 pieces?',
                'Which process change would lower your unit price from {}, and what trade-off would it bring?',
                'Which process change would bring the unit price down from {}?',
                'Which process change would reduce the unit price ({})?',
                'Which process change would reduce the {} unit price, and what trade-off would it bring?',
                'What makes up the quoted {} per piece?',
                'At the quoted unit price of {}, which design change would cut machining time?',
            ):
                with self.subTest(mode=mode, wording=wording):
                    self.assertNotEqual(check_question(wording.format(own), quote, result), 'blocked')

    def test_own_digits_stay_blocked_as_a_target_or_a_difference(self):
        # Each price below equals a private figure: the other price, the price gap or the should-cost.
        cases = (('identical', ['16.00', '16.00'], None), ('gap', ['16.00', '32.00'], None),
                 ('should-cost', ['16.00', '15.00'], ASSUMPTIONS))
        for mode, prices, assumptions in cases:
            result = compare(prices, assumptions)[0]
            quote = result['quotes'][0]
            for draft in (
                'Can you match EUR 16?',
                'Can you match the quoted unit price of EUR 16?',
                'Can you undercut the unit price of EUR 16?',
                'Can you offer EUR 16 per piece?',
                'At EUR 16 per piece, could you supply 1,250 pieces per year?',
                'Could you supply at a unit price of EUR 16?',
                'Can you reduce the unit price to EUR 16?',
                'Could the unit price move to EUR 16?',
                'Can you change the unit price by EUR 16?',
                'We have seen a unit price of EUR 16, can you confirm the scope?',
                'What explains the EUR 16 difference in the unit price?',
                'Which change would reduce the EUR 16 unit price difference?',
                'Which change would reduce the EUR 16 per piece gap?',
                'Why is the unit price EUR 16 apart?',
                'Could the unit price of EUR 16 change by EUR 16?',
                'Could the unit price move to 16?',
            ):
                with self.subTest(mode=mode, draft=draft):
                    self.assertBlocked(draft, quote, result)

    def test_own_counts_pass_only_with_their_own_unit(self):
        # The should-cost rounds to 16, which is also this supplier's lead time in days.
        result = compare(['18.47', '17.35'], ASSUMPTIONS, days=15)[0]
        quote = result['quotes'][1]
        self.assertIn('lead time', quote['types'])
        for draft in ('What drives the quoted lead time of 16 days?', 'What drives the 16-day lead time?'):
            self.assertEqual(check_question(draft, quote, result), draft)
        for draft in ('Could the unit price come down to 16?', 'Is a unit price of 16 possible?',
                      'Would 16 pieces per release reduce the unit price?'):
            with self.subTest(draft=draft):
                self.assertBlocked(draft, quote, result)
        # Prices EUR 1 apart make the annual gap equal to the annual volume of 1,250.
        result = compare(['8.90', '9.90'])[0]
        for quote in result['quotes']:
            draft = 'Which process change would reduce the unit price at 1,250 pieces per year?'
            self.assertEqual(check_question(draft, quote, result), draft)
            self.assertBlocked('Which process change would save 1,250 days?', quote, result)
            self.assertBlocked('Which process change would save EUR 1,250 per year?', quote, result)

    def test_own_charges_pass_only_as_the_quoted_charge(self):
        # EUR 3.52 per piece over 1,250 pieces makes an annual gap of EUR 4,400.
        for term, own in (('tooling', 'EUR 4,400 one-time'), ('engineering', 'Programming: EUR 4,400')):
            sources, claims = {}, {}
            for label, supplier, price, tooling in (('A', 'Bellwick', '17.42', 4400 if term == 'tooling' else 1000),
                                                    ('B', 'Copperfen', '13.90', 1000)):
                doc, claims[label] = quote_record(supplier, price, tooling)
                sources[label] = (f'{label}.pdf', doc)
            if term == 'engineering':
                for key in ('pages', 'visible'):
                    sources['A'][1][key][0].append(own)
                claims['A']['engineering'] = {'value': 4400, 'page': 1, 'line': own}
            result = findings(claims, sources=sources)
            quote = result['quotes'][0]
            self.assertEqual(quote['computed']['annual'], 4400)
            for draft in (f'What does the {term} charge of EUR 4,400 cover?',
                          f'Which items make up the EUR 4,400 {term} charge, and when is it due?'):
                with self.subTest(term=term, draft=draft):
                    self.assertEqual(check_question(draft, quote, result), draft)
            for draft in ('Which change would save EUR 4,400 per year?', f'Can you cut the {term} charge by EUR 4,400?',
                          f'Can you match the {term} charge of EUR 4,400?',
                          f'Which change would reduce the EUR 4,400 {term} gap?'):
                with self.subTest(term=term, draft=draft):
                    self.assertBlocked(draft, quote, result)

    def test_recorded_questions_about_price_survive_with_any_two_quotes(self):
        sources, claims = demo_batch()
        recorded = {(label, draft) for label in 'ABC' for path in (ROOT / 'tests/evidence').rglob(f'questions-{label}.json')
                    for draft in unpack_reply(json.loads(path.read_text())['reply'])}
        trio = findings(claims, ASSUMPTIONS, sources=sources)
        checked = 0
        for pair in combinations('ABC', 2):
            for assumptions in (None, ASSUMPTIONS):
                result = findings({key: claims[key] for key in pair}, assumptions, sources={key: sources[key] for key in pair})
                for quote in result['quotes']:
                    before = next(q for q in trio['quotes'] if q['label'] == quote['label'])
                    quote['types'] = before['types']
                    for label, draft in recorded:
                        if label != quote['label'] or check_question(draft, before, trio) == 'blocked':
                            continue
                        with self.subTest(pair=pair, supplier=label, draft=draft):
                            self.assertNotEqual(check_question(draft, quote, result), 'blocked')
                            checked += 'price' in draft
        self.assertGreater(checked, 40)

    def test_fixed_low_question_passes_for_quotes_far_apart(self):
        result = compare(['13.90', '18.47'])[0]
        low, high = result['quotes']
        question = low_scope_question(question_context(result)['A']['quote'])
        self.assertEqual(check_question(question, low, result), question)
        self.assertBlocked(question, high, result)
        self.assertBlocked(question.replace('13.90', '18.47'), low, result)


if __name__ == '__main__':
    unittest.main()
