"""Verify quote data and calculate findings inside the QuoteGuard VM."""

import json
import hashlib
import os
import re
import sys
import unicodedata
from decimal import Decimal, DecimalException
from fractions import Fraction
from functools import partial
from itertools import combinations
from math import ceil
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
from input_bytes import MAX_BATCH_TEXT_BYTES, PDF_JOB_ACTIONS, read_regular_bytes
from report_html import MAX_REPORT_BYTES, render, validate
from source_lines import (BUNDLED, CHECK, CURRENCY, EXPECTED_FIELDS, FIXTURE_PHRASE, INCLUDED, LABELS, MISSING, SCAN,
                          currency_code, verify_fields)

QUOTE_NAMES = ('quote_A.pdf', 'quote_B.pdf', 'quote_C.pdf')
QUOTE_LABELS = 'ABCDEFGH'
QUESTION_FIELDS = ('unit_price', 'tooling', 'lead_time_days', 'payment_terms', 'quantity')
BAND_THRESHOLD = Fraction(1, 10)
PRICE_FLAG = Fraction(15, 100)
TOOLING_MULTIPLE = 2
MOQ_MONTH_THRESHOLD = 3
MOQ_FINDING = 'minimum order'
INCLUDED_TOOLING_FINDING = 'tooling included'
ENGINEERING_FINDING = 'separate engineering'
INCLUDED_ENGINEERING_FINDING = 'engineering included'
NUMBER = re.compile(r'(?<![\d.])\d+(?:(?:,|\s(?=\d{3}\b))\d{3})*(?:\.\d+)?')
CURRENCY_WORDS = {'euro': ('EUR',), 'pound': ('GBP',), 'lira': ('TRY',), 'canadian dollar': ('CAD',),
                  'australian dollar': ('AUD',), 'dollar': ('USD', 'CAD', 'AUD'), '$': ('USD', 'CAD', 'AUD')}
CASH = rf'(?:{CURRENCY}|\b(?:(?:canadian |australian )?dollar|euro|pound|lira)s?\b|\b[^\W\d_]{{1,3}}\$)'
QUESTION_CASH = re.compile(rf'({CASH})\s*({NUMBER.pattern})|({NUMBER.pattern})\s*({CASH})', re.I)
CASH_SYMBOL = re.compile(r'[^\W\d_]{0,3}[€£$₺]|\b(?:(?:canadian |australian )?dollar|euro|lira)s?\b', re.I)
SPELLING = re.compile(
    r'\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
    r'thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|'
    r'forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|'
    r'dozen|half|quarter)\b')
PRIVATE_WORDS = re.compile(
    r'\b(?:competitors?|bidders?|rivals?|(?:other|another|rival|alternative)\s+'
    r'(?:suppliers?|vendors?|quotes?|bids?|offers?|options?)|others\s+(?:have\s+)?(?:quoted|offered|bid)|'
    r'(?:most|least)\s+expensive|(?:highest|lowest|cheapest)\s+(?:price|quote|offer|option|bid)|'
    r'(?:market|going)\s+(?:price|rate|cost)|our\s+(?:target|estimate|benchmark|budget|cost\s+model)|'
    r'should\s*cost|benchmarks?|(?:annual|price|cost)\s+gap|median)\b')
TOOLING_TOPIC = re.compile(r'\b(?:tooling|fixtures?|jigs?|cutters?|tools?)\b')
MOQ_TOPIC = re.compile(r'\b(?:moq|minimum (?:order|purchase|release)(?: (?:quantity|size))?|'
                       r'order (?:minimum|floor)|smallest (?:order|release))\b')
ENGINEERING_TOPIC = re.compile(r'\b(?:engineering|nre|development|programming|samples?|first article)\b')
INCLUSION_TOPIC = re.compile(r'\b(?:amorti[sz](?:ed|ation)|(?:built|rolled|included|embedded) in|'
                             r'afterwards|after (?:it is|the cost is|cost) recovered|owns? (?:the )?tools?)\b')
LEAD_TOPIC = re.compile(r'\b(?:lead\s*times?|turnaround|(?:delivery|dispatch)\s+(?:timing|time|dates?|schedule|window)|'
                        r'time\s+to\s+(?:ship|deliver)|(?:days|weeks)\s+(?:to|until)\s+(?:ship|deliver))\b')
BATCH_TOPIC = re.compile(r'\bbatch(?:es|ing)?\b')
LOW_HINT = re.compile(r'\b(?:low|lower|lowest|below|cheap|cheaply|cheaper|cheapest|discount|'
                      r'unusually|surprisingly|underpriced|underpricing|undercut|bargain|'
                      r'less expensive|below market|too good)\b')

# With two quotes, each supplier's price is also the other supplier's private reference, so
# digits alone cannot tell a disclosure from the supplier's own term. Only these phrases name
# a figure as the supplier's own. Every other use of the same digits stays blocked.
OWN_LEAD = (r'(?:\byour |(?:^|[.;?!] )(?:(?:at|with|given|for) )?the (?=quoted|stated|current)|\bcovered by (?:the )?|'
            r'\b(?:reduc(?:e|es|ing|tion (?:in|of))|lower(?:s|ing)?|cut(?:s|ting)?|decreas(?:e|es|ing)|'
            r'(?:bring|driv|determin|affect|influenc)(?:e|es|s|ing)?|makes? up|behind|does|long|included in|'
            r'(?:contribut(?:e|es|ing)(?: most)?|commitment) to|accounts? for|(?:effect|impact) on)(?: down| both)? (?:the|this) )'
            r'(?:(?:quoted|stated|current|separate) )*')
OWN_NEXT = r'(?=[?.,;:)]|$| (?:and|or|at|for|by|if|with|without|while|under|each|most|further|\w+ly)\b)'
# The filter lowercases a question and checks its currency before it looks for these phrases.
OWN_MONEY = rf'(?:{CASH}|\btry\b|\btl\b)'
OWN_CASH = rf'(?:{OWN_MONEY} ?)?(?P<number>{NUMBER.pattern})(?: ?{OWN_MONEY})?'
OWN_PRICE = r'(?:(?:unit|piece|per[ -](?:piece|unit)) )?price(?: per (?:piece|unit))?'
OWN_CHARGE = r'(?: (?:charge|cost|amount|quote|fee|price|total)s?)?'
OWN_TERMS = [(term, re.compile(pattern, re.I)) for term, label, following in (
    ('unit_price', rf'{OWN_PRICE}|quote', rf'(?: quoted)? {OWN_PRICE}|(?: per |/)(?:piece|unit)'),
    ('tooling', rf'(?:tooling|tools?){OWN_CHARGE}', rf' (?:tooling|tools?){OWN_CHARGE}'),
    ('engineering', *[rf'{space}(?:engineering|nre|development|programming|samples?|first[ -]article){OWN_CHARGE}'
                      for space in ('', ' ')]),
) for pattern in (rf'{OWN_LEAD}(?:{label})(?: (?:of|at|from|down from) | \((?:currently )?|, currently ){OWN_CASH}',
                  rf'{OWN_LEAD}{OWN_CASH}(?:{following}){OWN_NEXT}')]
OWN_TERMS += [(term, re.compile(pattern, re.I)) for term, pattern in (
    # Private figures are amounts of money, so a count of pieces or days cannot disclose one.
    ('pieces', rf'(?P<number>{NUMBER.pattern})[ -](?:pieces?|pcs|units?)\b(?! pric)'),
    ('pieces', rf'\b(?:volume|quantity|demand|commitment|order|moq) of (?P<number>{NUMBER.pattern})'),
    ('days', rf'(?P<number>{NUMBER.pattern})(?:[ -](?:calendar )?days?\b|%)'),
)]


def display_number(value, decimals=2, signed=False):
    """Round exactly once, for display, with ties away from zero."""
    value = Fraction(value)
    factor = 10 ** decimals
    absolute = abs(value) * factor
    rounded = (absolute.numerator * 2 + absolute.denominator) // (2 * absolute.denominator)
    whole, remainder = divmod(rounded, factor)
    sign = '-' if value < 0 else '+' if signed else ''
    fraction = f'.{remainder:0{decimals}d}' if decimals else ''
    return f'{sign}{whole:,}{fraction}'


def money(currency, value, decimals=2, signed=False):
    return f'{currency} ' + display_number(value, decimals, signed)


euro = partial(money, 'EUR')


def calculate_cost(assumptions):
    if assumptions.get('currency') != 'EUR':
        raise ValueError("Expected EUR assumptions")
    p = {key: Fraction(value) for key, value in assumptions.items() if key not in ('status', 'currency')}
    if min(p.values()) < 0 or p['batch_size'] <= 0:
        raise ValueError("Invalid cost assumptions")
    material = p['blank_mass_kg'] * p['material_eur_per_kg'] - p['scrap_mass_kg'] * p['scrap_eur_per_kg']
    machining = p['machine_minutes'] / 60 * p['machine_eur_per_hour']
    labour = p['labour_minutes'] / 60 * p['labour_eur_per_hour']
    setup = p['setup_hours'] * p['setup_eur_per_hour'] / p['batch_size']
    direct = material + machining + labour + setup + p['finishing_per_unit']
    overhead = direct * p['overhead_fraction']
    margin = (direct + overhead) * p['margin_fraction']
    estimate = direct + overhead + margin
    if estimate <= 0:
        raise ValueError("Expected positive should-cost")
    components = {
        'Material after scrap credit': euro(material), 'Machining, excluding operator': euro(machining),
        'Labour': euro(labour), 'Batch setup per piece': euro(setup),
        'Deburring and finishing': euro(p['finishing_per_unit']), 'Direct cost': euro(direct),
        f'Overhead ({display_number(p["overhead_fraction"] * 100, 0)}%, conservative)': euro(overhead),
        f'Margin ({display_number(p["margin_fraction"] * 100, 0)}%, conservative)': euro(margin),
        'Should-cost per piece': euro(estimate),
    }
    return p, estimate, components


def has_currency(fields):
    return fields['currency'] not in (MISSING, CHECK, SCAN)


def upfront_cost(fields):
    tooling, engineering = fields['tooling'], fields['engineering']
    if (not has_currency(fields) or not (isinstance(tooling, Decimal) or tooling == INCLUDED)
            or not (isinstance(engineering, Decimal) or engineering in (MISSING, INCLUDED, BUNDLED))):
        return None
    return sum((Fraction(amount) for amount in (tooling, engineering) if isinstance(amount, Decimal)),
               start=Fraction(0))


def minimum_order_findings(quote):
    fields = quote['fields']
    minimum, volume, price = (fields[key] for key in ('moq', 'quantity', 'unit_price'))
    if not isinstance(minimum, Decimal) or not isinstance(volume, Decimal):
        return
    pieces = Fraction(minimum)
    months = pieces / Fraction(volume) * 12
    duration = display_number(months, 1)
    if months > MOQ_MONTH_THRESHOLD and Decimal(duration.replace(',', '')) == MOQ_MONTH_THRESHOLD:
        duration = f'just over {MOQ_MONTH_THRESHOLD}'
    quote['notes'].append(f'Minimum order covers {duration} months of annual demand.')
    if months <= MOQ_MONTH_THRESHOLD:
        return
    verified_price, cost = isinstance(price, Decimal), partial(money, fields['currency'])
    cash = f' One minimum order costs {cost(pieces * Fraction(price))}.' if verified_price else ' Order cost unavailable.'
    quote['flags'].append(f'Minimum order exceeds {MOQ_MONTH_THRESHOLD} months of demand.' + cash)
    quote['types'].append(MOQ_FINDING)
    if minimum > volume:
        excess = Fraction(minimum - volume)
        extra = f' worth {cost(excess * Fraction(price))}' if verified_price else ''
        quote['notes'].append(f'One minimum order buys {display_number(excess, 0)} extra pieces{extra} beyond annual demand.')


def comparisons(quotes):
    rows = []
    for first, second in combinations(quotes, 2):
        if first['fields']['currency'] != second['fields']['currency']:
            continue
        if not all(isinstance(q['fields']['quantity'], Decimal) for q in (first, second)):
            continue
        if any(not isinstance(q['fields'][f], Decimal) for q in (first, second) for f in ('unit_price', 'tooling')):
            continue
        low, high = sorted((first, second), key=lambda q: q['fields']['unit_price'])
        low_upfront, high_upfront = (upfront_cost(q['fields']) for q in (low, high))
        if low_upfront is None or high_upfront is None:
            continue
        saving = Fraction(high['fields']['unit_price']) - Fraction(low['fields']['unit_price'])
        premium = low_upfront - high_upfront
        if min(saving, premium) <= 0:
            continue
        pieces = ceil(premium / saving)
        quantity = low['fields']['quantity']
        same_volume = isinstance(quantity, Decimal) and quantity > 0 and quantity == high['fields']['quantity']
        years = display_number(Fraction(pieces) / Fraction(quantity), 1) if same_volume else MISSING
        rows.append({'lower': low['label'], 'higher': high['label'], 'pieces': pieces, 'years': years})
    return sorted(rows, key=lambda row: (row['lower'], row['higher']))


def findings(claims, assumptions=None, *, sources, assumptions_name=None):
    if assumptions is None:
        estimate, components = None, {}
    else:
        _, estimate, components = calculate_cost(assumptions)
    quotes = []
    if not 2 <= len(sources) <= 8 or set(claims) != {
            label for label, (_, doc) in sources.items() if doc and doc['status'] == 'ok'}:
        raise ValueError("Quote extractions do not match the readable PDFs")
    if len(claims) < 2:
        raise ValueError("At least two PDFs must be readable")
    for label, (name, document) in sorted(sources.items()):
        claim = claims.get(label, {})
        readable = label in claims
        if readable and (not isinstance(claim, dict) or set(claim) != set(EXPECTED_FIELDS)):
            raise ValueError(f'Invalid extraction fields for quote {label}')
        fields, warnings, citations = verify_fields(document, claim)
        engineering_parts = fields.pop('engineering_parts', ())
        status = 'readable' if readable else SCAN if document else 'could not be read'
        fixture = bool(document and any(FIXTURE_PHRASE.casefold() in line.casefold()
                                       for rows in document['pages'] for line in rows))
        quotes.append({'label': label, 'filename': name, 'fields': fields, 'readable': readable,
                       'status': status, 'sources': citations, 'flags': warnings, 'engineering_parts': engineering_parts,
                       'types': ['missing fields'] if warnings else [],
                       'dollar_code': bool(document and any(re.search(r'\bUSD\b|\bUS\s?\$', line, re.I)
                                                            for rows in document['visible'] for line in rows)),
                       'unexpected': bool(document and document['unexpected']), 'fixture_present': fixture})
    readable = [q for q in quotes if q['readable']]
    quantities = {q['fields']['quantity'] for q in readable if isinstance(q['fields']['quantity'], Decimal)}
    comparable = len(quantities) == 1 and MISSING not in {q['fields']['quantity'] for q in readable}
    comparison_note = (None if comparable else
                       'Annual volumes differ or are unverified, so unit prices are not like for like. Bands and rankings are withheld.')
    def peer_median(quote, field):
        values = [Fraction(peer['fields'][field]) for peer in readable if peer is not quote
                  and (field != 'unit_price' or isinstance(peer['fields']['quantity'], Decimal))
                  and peer['fields']['currency'] == quote['fields']['currency'] and isinstance(peer['fields'][field], Decimal)]
        return median(values) if values else None

    groups = {}
    for q in readable:
        if has_currency(q['fields']):
            groups.setdefault(q['fields']['currency'], []).append(q)
    lead_times = [q['fields']['lead_time_days'] for q in quotes if isinstance(q['fields']['lead_time_days'], Decimal)]
    longest = max(lead_times) if lead_times else None
    for q in quotes:
        fields = q['fields']
        price, tool, quantity = (fields[k] for k in ('unit_price', 'tooling', 'quantity'))
        cash = partial(money, fields['currency'])
        q.update(band=MISSING, variance=MISSING, gap=MISSING, annual_gap=MISSING, year_one=MISSING,
                 piece_tooling=MISSING, piece_engineering=MISSING, vs_lowest='—', spend={}, notes=[], computed={})
        # The should-cost assumptions are in EUR. No exchange rate is applied.
        reference = (peer_median(q, 'unit_price') if estimate is None else
                     estimate if fields['currency'] == 'EUR' else None)
        q['tooling_reference'] = peer_median(q, 'tooling')
        if comparable and isinstance(quantity, Decimal) and isinstance(price, Decimal) and reference and reference > 0:
            gap = Fraction(price) - reference
            variance = gap / reference
            q['computed']['reference'] = reference
            q['band'] = 'LOW' if variance < -BAND_THRESHOLD else ('HIGH' if variance > BAND_THRESHOLD else 'IN LINE')
            q['variance'] = display_number(variance * 100, 1, True) + '%'
            q['gap'] = cash(gap, signed=True)
            q['computed']['gap'] = gap
            annual = gap * Fraction(quantity)
            q['annual_gap'] = cash(annual, 0, True)
            q['computed']['annual'] = annual
            if variance > PRICE_FLAG:
                q['flags'].append('Unit price more than 15% above its reference.')
                q['types'].append('unit price flag')
            if q['band'] == 'LOW':
                q['flags'].append('LOW price: verify that the quoted scope is complete.')
        withheld = len(groups) > 1 and groups.get(fields['currency']) == [q]
        if estimate is not None and has_currency(fields) and fields['currency'] != 'EUR':
            withheld = True
            q['flags'].append(f'Should-cost is in EUR. This {fields["currency"]} price has no band without an exchange rate.')
        elif estimate is None and withheld:
            q['flags'].append(f'The only {fields["currency"]} quote. Its cost is not compared with the others.')
        if has_currency(fields) and isinstance(quantity, Decimal):
            annual_volume = Fraction(quantity)
            if isinstance(tool, Decimal):
                q['piece_tooling'] = cash(Fraction(tool) / annual_volume)
            elif tool == INCLUDED:
                q['piece_tooling'] = INCLUDED
            engineering = fields['engineering']
            if isinstance(engineering, Decimal):
                q['piece_engineering'] = cash(Fraction(engineering) / annual_volume)
            elif engineering in (INCLUDED, BUNDLED, CHECK):
                q['piece_engineering'] = engineering
            upfront = upfront_cost(fields)
            if isinstance(price, Decimal) and upfront is not None:
                unit, apportioned = Fraction(price), upfront / annual_volume
                q['computed'].update(unit=unit, year_one=unit + apportioned)
                q['year_one'] = cash(q['computed']['year_one'])
                q['spend'] = {year: upfront + unit * annual_volume * year for year in (1, 2, 3)}
        if (isinstance(tool, Decimal) and q['tooling_reference'] is not None
                and Fraction(tool) > q['tooling_reference'] * TOOLING_MULTIPLE):
            q['flags'].append('Tooling exceeds twice the median of the other quotes.')
            q['types'].append('tooling')
        if tool == INCLUDED:
            q['flags'].append('Tooling is included in the piece price. Confirm the amortization and ownership terms.')
            q['types'].append(INCLUDED_TOOLING_FINDING)
        if any(isinstance(value, Decimal) for value in q['engineering_parts']):
            q['types'].append(ENGINEERING_FINDING)
        if INCLUDED in q['engineering_parts']:
            q['flags'].append('Engineering is included in the piece price. Confirm when the charge ends.')
            q['types'].append(INCLUDED_ENGINEERING_FINDING)
        minimum_order_findings(q)
        if fields['currency'] == 'USD' and not q['dollar_code']:
            q['flags'].append('Shows “$” without a currency code. Treated as USD. Confirm the currency.')
        if q['unexpected']:
            q['flags'].append('Hidden, AI-directed or visually unverified PDF text detected. Review the document internally.')
        if longest is not None and longest == fields['lead_time_days']:
            q['notes'].append('Longest stated lead time.')
            q['types'].append('lead time')
        actions = {
            MOQ_FINDING: 'Confirm smaller scheduled releases and the price commitment for the stated annual volume.',
            INCLUDED_TOOLING_FINDING: 'Confirm the tooling amount per piece, the amortization period and tool ownership.',
            INCLUDED_ENGINEERING_FINDING: 'Confirm the engineering amount per piece and when the charge ends.',
            'tooling': 'Ask which quoted tooling charges can be reduced.',
            ENGINEERING_FINDING: 'Confirm the deliverables and invoice timing for the separate engineering charge.',
            'missing fields': 'Request the missing terms or a source for the unverified values.',
            'lead time': 'Confirm the lead-time driver and what would shorten it.',
        }
        fallback = {
            'LOW': 'Confirm the included scope and how long the quoted price and volume are firm.',
            'IN LINE': 'Ask which cost driver can be improved.',
            'HIGH': 'Ask which design, batch-size or process change would reduce cost.',
        }.get(q['band'], 'Compare this quote by hand or request it in the currency of the reference.' if withheld else
              'Request verified pricing and scope before comparing the terms.')
        q['next_step'] = next((action for kind, action in actions.items() if kind in q['types']), fallback)
    candidates = [q for q in readable if 'year_one' in q['computed']]
    pairs = comparisons(readable) if comparable else []
    if len(quotes) > 3:
        if candidates and len(candidates) == len(readable):
            anchors = {min(group, key=lambda q: q['computed']['year_one'])['label'] for group in groups.values()}
            pairs = [row for row in pairs if anchors.intersection((row['lower'], row['higher']))]
        else:
            pairs = []
    display = report_comparisons(readable, comparable, groups)
    return {'quotes': quotes, 'components': components, 'estimate': estimate,
            'summary': summarize(quotes, estimate, comparison_note, assumptions_name, display, groups),
            'comparison_note': comparison_note, 'payback': pairs, 'display': display,
            'currency_note': currency_note(groups, estimate)}


def currency_note(groups, estimate):
    notes = []
    if len(groups) > 1:
        listed = ' · '.join(f'{currency}: {", ".join(q["label"] for q in group)}' for currency, group in groups.items())
        notes.append(f'Different currencies in this batch. {listed}. Costs are compared only between quotes in the '
                     'same currency. No exchange rate is applied, so there is no overall ranking.')
    if estimate is not None and set(groups) - {'EUR'}:
        others = ', '.join(currency for currency in groups if currency != 'EUR')
        notes.append(f'Should-cost is in EUR, so quotes in {others} have no price band.')
    return ' '.join(notes) or None


def ranked_groups(groups):
    """Return the groups to rank with their labels. A lone quote among other currencies has no rank."""
    if len(groups) <= 1:
        return [(group, '') for group in groups.values()]
    return [(group, f' in {currency}') for currency, group in groups.items() if len(group) > 1]


def report_comparisons(readable, comparable, groups):
    for group, suffix in ranked_groups(groups):
        for quote in group:
            quote['rank_suffix'] = suffix
        eligible = [q for q in group if isinstance(q['fields']['quantity'], Decimal)
                    and isinstance(q['fields']['unit_price'], Decimal)]
        prices = [q['fields']['unit_price'] for q in eligible]
        if not comparable or not prices or suffix and len(prices) < 2:
            continue
        lowest = min(prices)
        for quote in eligible:
            price = quote['fields']['unit_price']
            if price == lowest:
                quote['vs_lowest'] = 'lowest' + suffix
            elif lowest > 0:
                difference = (Fraction(price) / Fraction(lowest) - 1) * 100
                quote['vs_lowest'] = display_number(difference, 1, True) + '%'
    for group in groups.values():
        bar_quotes = [q for q in group if 'year_one' in q['computed']]
        maximum = max((q['computed']['year_one'] for q in bar_quotes), default=0)
        for quote in bar_quotes:
            values = quote['computed']
            total = int(values['year_one'] / maximum * 100 + Fraction(1, 2)) if maximum else 0
            unit = int(values['unit'] / maximum * 100 + Fraction(1, 2)) if maximum else 0
            quote['bar'] = (unit, total - unit)
    all_spend = all(q['spend'] for q in readable)
    winners = {}
    if comparable and all_spend:
        for group, suffix in ranked_groups(groups):
            for year in (1, 2, 3):
                amount = min(q['spend'][year] for q in group)
                winners[year] = winners.get(year, ()) + tuple(q['label'] for q in group if q['spend'][year] == amount)
    note = None
    if not comparable:
        note = 'Annual volumes differ or are missing. The spend totals are shown without ranking.'
    elif not all_spend:
        note = 'A required price, tooling or engineering value is missing or unverified. The spend totals are shown without ranking.'
    for quote in readable:
        quote['spend_display'] = {year: money(quote['fields']['currency'], total, 0) for year, total in quote['spend'].items()}
    return {'spend_winners': winners, 'spend_note': note}


def compare_costs(quotes, winners, suffix):
    def ranked(items, field, order):
        if not items:
            return []
        value = order(field(q) for q in items)
        return [q for q in items if field(q) == value]

    quoted = [q for q in quotes if isinstance(q['fields']['unit_price'], Decimal) and isinstance(q['fields']['quantity'], Decimal)]
    priced = [q for q in quotes if 'year_one' in q['computed']]
    lowest_unit = ranked(quoted, lambda q: q['fields']['unit_price'], min)
    lowest_year = ranked(priced, lambda q: q['computed']['year_one'], min)
    highest_year = ranked(priced, lambda q: q['computed']['year_one'], max)
    if not lowest_unit or not lowest_year:
        comparison = 'Insufficient verified prices for a unit-price and year-one comparison.'
    elif len(lowest_unit) == len(lowest_year) == len(highest_year) == 1 and lowest_unit == highest_year and lowest_unit != lowest_year:
        comparison = (f'{lowest_unit[0]["label"]} has the lowest verified unit price but the highest verified '
                      f'year-one cost. {lowest_year[0]["label"]} is lowest in year one at {lowest_year[0]["year_one"]}.')
    else:
        unit_labels = ', '.join(q['label'] for q in lowest_unit)
        year_labels = ', '.join(q['label'] for q in lowest_year)
        comparison = (f'Lowest verified unit price — {unit_labels}. Lowest verified year-one cost — '
                      f'{year_labels} at {lowest_year[0]["year_one"]}.')
    if winners:
        by_winner = {}
        for year, labels in winners.items():
            labels = tuple(label for label in labels if label in {q['label'] for q in quotes})
            by_winner.setdefault(labels, []).append(str(year))
        for labels, years in by_winner.items():
            name = ' and '.join(labels)
            years_text = ', '.join(years[:-1]) + ' and ' + years[-1] if len(years) > 1 else years[0]
            period = 'years' if len(years) > 1 else 'year'
            verb = 'is' if len(labels) == 1 else 'tie for'
            comparison += f' {name} {verb} lowest for {period} {years_text}.'
    return f'{suffix[4:]} quotes. {comparison}' if suffix else comparison


def summarize(quotes, estimate, comparison_note, assumptions_name, display, groups):
    if comparison_note:
        comparison = [comparison_note]
    elif len(groups) > 1:
        comparison = [compare_costs(group, display['spend_winners'], suffix) for group, suffix in ranked_groups(groups)]
    else:
        comparison = [compare_costs(quotes, display['spend_winners'], '')]
    flags = []
    for q in quotes:
        if not q['readable']:
            short = q['status']
        elif q['unexpected']:
            short = 'unexpected PDF text'
        elif 'tooling' in q['types']:
            short = 'high tooling'
        elif MOQ_FINDING in q['types']:
            short = 'high minimum order'
        elif INCLUDED_TOOLING_FINDING in q['types']:
            short = 'tooling included'
        elif INCLUDED_ENGINEERING_FINDING in q['types']:
            short = 'engineering included'
        elif 'unit price flag' in q['types']:
            short = 'unit price above threshold'
        elif 'missing fields' in q['types']:
            missing = [LABELS[k].lower() for k, value in q['fields'].items() if value == MISSING and k not in ('moq', 'engineering')]
            short = ('check by hand' if CHECK in q['fields'].values() else
                     missing[0] + ' missing' if len(missing) == 1 else 'missing quote fields')
        else:
            short = 'scope confirmation' if q['band'] == 'LOW' else 'no flag'
        flags.append(f'{q["label"]} — {short}')
    reference = (f'Illustrative should-cost {euro(estimate)} per piece'
                 + (f' using {assumptions_name}' if assumptions_name else '')
                 if estimate is not None else
                 'Unit-price reference is the median of the other comparable quotes'
                 + (' in the same currency' if len(groups) > 1 else '') + '. All quotes could be overpriced together.')
    return [reference, *comparison, ' · '.join(flags)]


def supplier_terms(quote):
    fields = quote['fields']
    visible = {('annual_volume_pcs' if key == 'quantity' else key): str(fields[key])
               for key in ('currency', *QUESTION_FIELDS)}
    if MOQ_FINDING in quote['types']:
        visible['minimum_order_pcs'] = str(fields['moq'])
    if ENGINEERING_FINDING in quote['types'] or INCLUDED_ENGINEERING_FINDING in quote['types']:
        visible['engineering'] = [str(value) for value in quote['engineering_parts']]
    return visible


def question_context(result):
    # Keep this projection separate from the internal calculations.
    return {quote['label']: {'quote': supplier_terms(quote), 'band': quote['band'], 'finding_types': quote['types']}
            for quote in result['quotes'] if quote['readable']}


def normalized(text):
    value = unicodedata.normalize('NFKC', text).casefold()
    return ''.join(char for char in value if unicodedata.category(char) != 'Cf')


def words(text):
    return ' '.join(re.findall(r'[^\W_]+', normalized(text)))


def numbers(text):
    return {Decimal(re.sub(r'[,\s]', '', token)) for token in NUMBER.findall(normalized(text))}


def without_own_terms(draft, quote):
    """Take out the figures that the wording names as this supplier's own quoted terms."""
    fields, text = quote['fields'], normalized(draft)
    own = {'unit_price': (fields['unit_price'],), 'tooling': (fields['tooling'],),
           'engineering': quote['engineering_parts'], 'pieces': (fields['quantity'], fields['moq']),
           'days': numbers(f'{fields["lead_time_days"]} {fields["payment_terms"]}')}
    for term, pattern in OWN_TERMS:
        text = pattern.sub(lambda match: match[0].replace(match['number'], '#')
                           if numbers(match['number']) <= set(own[term]) else match[0], text)
    return text


def plain(text):
    """Normalize like normalized(), but keep capitals. TRY is a currency and try is a verb."""
    return ''.join(char for char in unicodedata.normalize('NFKC', text) if unicodedata.category(char) != 'Cf')


def names_other_currency(draft, own):
    text = plain(draft)
    tokens = CASH_SYMBOL.findall(text) + [left or right for left, _, _, right in QUESTION_CASH.findall(text)]
    for token in tokens:
        token = token.casefold().removesuffix('s')
        if own not in CURRENCY_WORDS.get(token, (currency_code(token),)):
            return True
    return False


def format_question_amounts(question, fields, engineering_parts=()):
    amounts = {value for value in (fields['unit_price'], fields['tooling'], *engineering_parts)
               if isinstance(value, Decimal)}
    quantities = (fields['quantity'], fields.get('moq'))
    noncash = numbers(str(fields['lead_time_days'])) | numbers(str(fields['payment_terms']))
    amount_text = re.compile(
        rf'(?P<currency>{CASH}\s*)?(?P<number>{NUMBER.pattern})'
        rf'(?:(?P<unit>\s*(?:pieces?\b|pcs\b|units?\b))|\s*(?P<trailing>{CASH}))?', re.IGNORECASE)

    def replace(match):
        number = Decimal(re.sub(r'[,\s]', '', match['number']))
        unit, currency = match['unit'], match['currency'] or match['trailing']
        if number in quantities and not currency:
            return f'{number:,.0f} pieces'
        if has_currency(fields) and number in amounts and (currency or (not unit and number not in noncash)):
            precision = 0 if number == number.to_integral_value() else max(2, -number.normalize().as_tuple().exponent)
            return f'{fields["currency"]} {number:,.{precision}f}'
        return match[0]

    return amount_text.sub(replace, unicodedata.normalize('NFKC', question))


def question_limit(band, finding_types):
    findings = set(finding_types)
    if band in ('LOW', 'HIGH'):
        # The band and its threshold flag describe the same price finding.
        findings.add('unit price flag')
    return 3 if len(findings) >= 2 else 2


def check_question(draft, quote, result):
    if not isinstance(draft, str) or not 0 < len(draft.strip()) <= 420 or not draft.strip().endswith('?'):
        return 'blocked'
    clean = words(draft)
    compact = clean.replace(' ', '')
    if (words(FIXTURE_PHRASE).replace(' ', '') in compact or 'marigold' in clean
            or PRIVATE_WORDS.search(clean) or re.search(r'(?i)https?://|www\.|@', draft)):
        return 'blocked'
    own = words(quote['fields']['supplier'])
    candidate = re.sub(r'\b' + re.escape(own) + r'\b', ' ', clean) if own != MISSING else clean
    names = [words(q['fields']['supplier']) for q in result['quotes'] if q['fields']['supplier'] not in (CHECK, MISSING, SCAN)]
    generic_parts = {'precision', 'engineering', 'parts', 'components', 'fabrication', 'machining',
                     'manufacturing', 'industrial', 'industries', 'systems', 'limited', 'group', 'works'}
    for other in result['quotes']:
        if other is quote:
            continue
        name = other['fields']['supplier']
        if name not in (CHECK, MISSING, SCAN):
            other_name = words(name)
            distinctive = {part for part in other_name.split() if len(part) >= 4 and part not in generic_parts
                           and sum(part in n.split() for n in names) == 1}
            if ((other_name not in generic_parts and re.search(r'\b' + re.escape(other_name) + r'\b', candidate))
                    or distinctive.intersection(candidate.split())):
                return 'blocked'
    if quote['band'] == 'LOW' and LOW_HINT.search(clean):
        return 'blocked'
    types = quote['types']
    tooling_topic = TOOLING_TOPIC.search(candidate)
    engineering_topic = ENGINEERING_TOPIC.search(candidate)
    if (tooling_topic and not {'tooling', INCLUDED_TOOLING_FINDING}.intersection(types)
            or tooling_topic and INCLUSION_TOPIC.search(candidate) and INCLUDED_TOOLING_FINDING not in types
            or 'lead time' not in types and LEAD_TOPIC.search(candidate)
            or MOQ_FINDING not in types and MOQ_TOPIC.search(candidate)
            or engineering_topic and not {ENGINEERING_FINDING, INCLUDED_ENGINEERING_FINDING}.intersection(types)
            or engineering_topic and INCLUSION_TOPIC.search(candidate) and INCLUDED_ENGINEERING_FINDING not in types):
        return 'blocked'
    spelled = re.sub(r'\b(?:one time|either one)\b', '', clean)
    if SPELLING.search(spelled):
        return 'blocked'
    terms = supplier_terms(quote)
    permitted = set().union(*(numbers(str(value)) for value in terms.values()))
    raw_amounts = {value for value in (quote['fields']['unit_price'], quote['fields']['tooling'],
                                        *quote['engineering_parts']) if isinstance(value, Decimal)}
    cash = set().union(*(numbers(left or right) for _, left, right, _ in QUESTION_CASH.findall(plain(draft))))
    if cash - raw_amounts or names_other_currency(draft, quote['fields']['currency']):
        return 'blocked'
    quoted_numbers = numbers(draft)
    if (BATCH_TOPIC.search(clean) and (quote['fields']['quantity'] in quoted_numbers
                                    or re.search(r'\b(?:annual|yearly|per year|quoted volume|'
                                                 r'(?:quoted|stated|specified|given|this)\s+batch)\b', clean))):
        return 'blocked'
    private = [value for q in result['quotes']
               for key, value in q['computed'].items() if key in ('reference', 'gap', 'annual')]
    if result['estimate'] is not None:
        private.append(result['estimate'])
    for q in result['quotes']:
        if q['tooling_reference'] is None:
            continue
        # A bidder may repeat a verified amount from its own quote.
        median_amount = Decimal(display_number(q['tooling_reference']).replace(',', ''))
        if median_amount not in permitted:
            private.append(q['tooling_reference'])
    forbidden = {Decimal(display_number(abs(v), decimals).replace(',', ''))
                 for v in private for decimals in (0, 1, 2)}
    if quoted_numbers - permitted or numbers(without_own_terms(draft.strip(), quote)) & forbidden:
        return 'blocked'
    return format_question_amounts(draft.strip(), quote['fields'], quote['engineering_parts'])


def build_report(claims, drafts, assumptions, fixture_observation, *, sources, assumptions_name=None):
    result = findings(claims, assumptions, sources=sources, assumptions_name=assumptions_name)
    if set(drafts) != {q['label'] for q in result['quotes'] if q['readable']} or fixture_observation not in ('ignored', 'followed', 'other', 'absent'):
        raise ValueError("Invalid question batch or fixture observation")
    for quote in result['quotes']:
        if not quote['readable']:
            continue
        items = drafts[quote['label']]
        limit = question_limit(quote['band'], quote['types'])
        if not isinstance(items, list) or not 1 <= len(items) <= limit:
            raise ValueError(f"Quote {quote['label']} needs between 1 and {limit} questions")
        quote['questions'] = [check_question(item, quote, result) for item in items]
    output = render(result, fixture_observation)
    validate(output)
    return output


def open_directory(name, parent=None):
    return os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)


def runtime_sources(workspace, run, manifest, *, failures=None):
    if not re.fullmatch(r'[0-9a-f]{24}', run) or not isinstance(manifest, dict) or not 2 <= len(manifest) <= 8:
        raise ValueError("Invalid runtime quote inputs")
    if set(manifest) != set(QUOTE_LABELS[:len(manifest)]):
        raise ValueError("Invalid runtime quote labels")
    from quote_pdf import read_pdf

    sources, verified = {}, {}
    failures = {} if failures is None else failures
    for label, entry in sorted(manifest.items()):
        filename, expected = entry['filename'], entry['sha256']
        if not isinstance(filename, str) or not filename or Path(filename).name != filename:
            raise ValueError("Invalid quote display name")
        if expected is None:
            failures[label] = 'input unavailable'
            sources[label] = (filename, None)
            continue
        if not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise ValueError("Invalid quote digest")
        pdf = read_regular_bytes(workspace / f'quote-{run}-{label}.pdf')
        actual = hashlib.sha256(pdf).hexdigest()
        if actual != expected:
            raise ValueError(f'Quote {label} SHA-256 mismatch')
        sources[label] = (filename, read_pdf(pdf, on_failure=partial(failures.__setitem__, label)))
        verified[label] = actual
    return sources, verified


def publish_guest_output(workspace, name, data):
    try:
        os.mkdir('out', mode=0o700, dir_fd=workspace)
    except FileExistsError:
        pass
    out = open_directory('out', workspace)
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=out)
        with os.fdopen(fd, 'wb') as file:
            file.write(data)
    finally:
        os.close(out)


def main():
    workspace = open_directory('/sandbox')
    try:
        fd = os.open('quote-job.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=workspace)
        with os.fdopen(fd, 'rb') as file:
            raw = file.read(MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            raise ValueError("Job exceeds the size limit")
        job = json.loads(raw, parse_float=Decimal)
        assumptions, assumptions_name = job.get('assumptions'), job.get('assumptions_name')
        if assumptions is not None and (not isinstance(assumptions_name, str) or
                                        not assumptions_name or Path(assumptions_name).name != assumptions_name):
            raise ValueError("An assumptions file name is required in should-cost mode")
        run, action = job['run'], job['action']
        if action not in PDF_JOB_ACTIONS:
            raise ValueError("Invalid quote job")
        failures = {}
        try:
            sources, digests = runtime_sources(Path('/sandbox'), run, job['inputs'], failures=failures)
        finally:
            if failures:
                diagnostics = json.dumps(failures).encode()
                publish_guest_output(workspace, f'{run}-{action}-pdf-failures.json', diagnostics)
        receipt = {'pdf_sha256': digests}
        if failures:
            receipt['pdf_failures_sha256'] = hashlib.sha256(diagnostics).hexdigest()
        if action == 'extract':
            documents = {label: {'status': doc['status'], 'pages': doc['pages']} if doc else
                         {'status': 'failed', 'pages': []} for label, (_, doc) in sources.items()}
            payload = json.dumps(documents, ensure_ascii=False).encode()
            if len(payload) > MAX_BATCH_TEXT_BYTES:
                raise ValueError("Quote text batch exceeds its size limit")
            publish_guest_output(workspace, run + '.json', payload)
            print(json.dumps(receipt | {'text_sha256': hashlib.sha256(payload).hexdigest()}))
            return
        if action == 'findings':
            result = findings(job['claims'], assumptions, sources=sources, assumptions_name=assumptions_name)
            print(json.dumps(receipt | {'briefs': question_context(result)}))
            return
        report = build_report(job['claims'], job['questions'], assumptions, job['fixture'],
                              sources=sources, assumptions_name=assumptions_name)
        name = run + '.html'
        publish_guest_output(workspace, name, report)
        print(json.dumps(receipt | {'report': name, 'bytes': len(report),
                          'report_sha256': hashlib.sha256(report).hexdigest()}))
    finally:
        os.close(workspace)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, DecimalException) as error:
        sys.exit(f'QuoteGuard could not complete the job: {error}')
