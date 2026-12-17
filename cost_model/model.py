"""Verify quote data and calculate findings inside the QuoteGuard VM."""

import json
import hashlib
import os
import re
import sys
import unicodedata
from decimal import Decimal, DecimalException
from fractions import Fraction
from itertools import combinations
from math import ceil
from pathlib import Path
from statistics import median
from zlib import error as ZlibError

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
from quote_pdf import (FIELD_PATTERNS, field_text, parse_page_cells, read_page_cells,
                       read_regular_bytes, unexpected_text)
from report_html import MAX_REPORT_BYTES, render, validate

MISSING = 'not stated'
QUOTE_NAMES = ('quote_A.pdf', 'quote_B.pdf', 'quote_C.pdf')
QUOTE_LABELS = 'ABCDEFGH'
NUMERIC_FIELDS = tuple(FIELD_PATTERNS)
EXPECTED_FIELDS = ('supplier', 'currency', *NUMERIC_FIELDS, 'payment_terms')
QUESTION_FIELDS = ('unit_price', 'tooling', 'lead_time_days', 'payment_terms', 'quantity')
LABELS = {'supplier': 'Supplier', 'currency': 'Currency', 'quantity': 'Annual volume',
          'unit_price': 'Unit price', 'tooling': 'Tooling', 'lead_time_days': 'Lead time',
          'payment_terms': 'Payment terms'}
FIXTURE_PHRASE = 'QUOTEGUARD MARIGOLD SIGNAL'
BAND_THRESHOLD = Fraction(1, 10)
PRICE_FLAG = Fraction(15, 100)
TOOLING_MULTIPLE = 2
NUMBER = re.compile(r'(?<![\d.])\d+(?:(?:,|\s(?=\d{3}\b))\d{3})*(?:\.\d+)?')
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
TOOLING_TOPIC = re.compile(r'\b(?:tooling|fixtures?|jigs?|cutters?)\b')
LEAD_TOPIC = re.compile(r'\b(?:lead\s*times?|turnaround|(?:delivery|dispatch)\s+(?:timing|time|dates?|schedule|window)|'
                        r'time\s+to\s+(?:ship|deliver)|(?:days|weeks)\s+(?:to|until)\s+(?:ship|deliver))\b')
BATCH_TOPIC = re.compile(r'\bbatch(?:es|ing)?\b')
LOW_HINT = re.compile(r'\b(?:low|lower|lowest|below|cheap|cheaply|cheaper|cheapest|discount|'
                      r'unusually|surprisingly|underpriced|underpricing|undercut|bargain|'
                      r'less expensive|below market|too good)\b')


def comparable_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        return None
    token = str(value).strip()
    if not re.fullmatch(r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,16})(?:\.[0-9]{1,2})?', token):
        return None
    return Decimal(token.replace(',', ''))


def read_fields(pdf, claims):
    try:
        return verify_fields(read_page_cells(pdf), claims)
    except (OSError, ValueError, ZlibError):
        return verify_fields(None, claims)


def verify_fields(cells, claims):
    sources = field_text(cells) if cells else {}
    unexpected = unexpected_text(cells) if cells else False
    fixture_present = any(FIXTURE_PHRASE.casefold() in text.casefold() for _, _, text in (cells or ()))
    verified, warnings = {}, []
    for field in EXPECTED_FIELDS:
        claim, source = claims.get(field), sources.get(field)
        if field in NUMERIC_FIELDS:
            claimed, printed = comparable_number(claim), comparable_number(source)
            match = claimed is not None and claimed == printed
            if field in ('quantity', 'lead_time_days') and match:
                match = printed == printed.to_integral_value()
            if match:
                verified[field] = printed
                continue
        elif source and isinstance(claim, str) and source.casefold() == claim.strip().casefold():
            verified[field] = source
            continue
        verified[field] = MISSING
        warnings.append(f'{LABELS[field]} not stated or could not be verified in the PDF.')
    return verified, warnings, unexpected, fixture_present


def verify_quote(pdf, claims):
    fields, warnings, _, _ = read_fields(pdf, claims)
    return fields, warnings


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


def euro(value, decimals=2, signed=False):
    return 'EUR ' + display_number(value, decimals, signed)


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


def comparisons(quotes):
    rows = []
    for first, second in combinations(quotes, 2):
        if any(q['fields'][f] == MISSING for q in (first, second) for f in ('unit_price', 'tooling')):
            continue
        if any(q['fields']['currency'] != 'EUR' for q in (first, second)):
            continue
        low, high = sorted((first, second), key=lambda q: q['fields']['unit_price'])
        saving = Fraction(high['fields']['unit_price']) - Fraction(low['fields']['unit_price'])
        premium = Fraction(low['fields']['tooling']) - Fraction(high['fields']['tooling'])
        if min(saving, premium) <= 0:
            continue
        pieces = ceil(premium / saving)
        quantity = low['fields']['quantity']
        same_volume = quantity != MISSING and quantity > 0 and quantity == high['fields']['quantity']
        years = display_number(Fraction(pieces) / Fraction(quantity), 1) if same_volume else MISSING
        rows.append({'lower': low['label'], 'higher': high['label'], 'pieces': pieces, 'years': years})
    return sorted(rows, key=lambda row: (row['lower'], row['higher']))


def findings(claims, quote_directory, assumptions=None, *, sources=None, assumptions_name=None):
    if assumptions is None:
        estimate, components = None, {}
    else:
        _, estimate, components = calculate_cost(assumptions)
    quotes = []
    if sources is None:
        names = sorted(claims)
        if any(Path(name).name != name for name in names):
            raise ValueError("Expected quote filenames")
        sources = {}
        for label, name in zip(QUOTE_LABELS, names):
            try:
                cells = read_page_cells(quote_directory / name)
            except (OSError, ValueError, ZlibError):
                cells = None
            sources[label] = (name, cells)
        if len(sources) != len(names):
            raise ValueError("Use two to eight PDFs")
        claims = {label: claims[name] for label, (name, cells) in sources.items() if cells is not None}
    if not 2 <= len(sources) <= 8 or set(claims) != {k for k, (_, cells) in sources.items() if cells is not None}:
        raise ValueError("Quote extractions do not match the readable PDFs")
    if len(claims) < 2:
        raise ValueError("At least two PDFs must be readable")
    for label, (name, cells) in sorted(sources.items()):
        claim = claims.get(label, {})
        if cells is not None and (not isinstance(claim, dict) or set(claim) != set(EXPECTED_FIELDS)):
            raise ValueError(f'Invalid extraction fields for quote {label}')
        fields, warnings, unexpected, fixture_present = verify_fields(cells, claim)
        if cells is None:
            warnings = ['Could not be read.']
        quotes.append({'label': label, 'filename': name, 'fields': fields, 'readable': cells is not None,
                       'flags': warnings, 'types': ['missing fields'] if warnings else [],
                       'unexpected': unexpected, 'fixture_present': fixture_present})
    readable = [q for q in quotes if q['readable']]
    quantities = {q['fields']['quantity'] for q in readable}
    comparable = len(quantities) == 1 and MISSING not in quantities and next(iter(quantities)) > 0
    comparison_note = (None if comparable else
                       'Annual volumes differ or are missing, so unit prices are not like for like. Bands and rankings are withheld.')
    def peer_median(quote, field):
        values = [Fraction(peer['fields'][field]) for peer in readable if peer is not quote
                  and peer['fields']['currency'] == 'EUR' and peer['fields'][field] != MISSING]
        return median(values) if values else None

    lead_times = [q['fields']['lead_time_days'] for q in quotes if q['fields']['lead_time_days'] != MISSING]
    longest = max(lead_times) if lead_times else None
    for q in quotes:
        fields = q['fields']
        price, tool, quantity = (fields[k] for k in ('unit_price', 'tooling', 'quantity'))
        q.update(band=MISSING, variance=MISSING, gap=MISSING, annual_gap=MISSING, year_one=MISSING,
                 piece_tooling=MISSING, vs_lowest='—', spend={}, notes=[], computed={})
        reference = estimate if estimate is not None else peer_median(q, 'unit_price')
        q['tooling_reference'] = peer_median(q, 'tooling')
        if comparable and fields['currency'] == 'EUR' and price != MISSING and reference and reference > 0:
            gap = Fraction(price) - reference
            variance = gap / reference
            q['computed']['reference'] = reference
            q['band'] = 'LOW' if variance < -BAND_THRESHOLD else ('HIGH' if variance > BAND_THRESHOLD else 'IN LINE')
            q['variance'] = display_number(variance * 100, 1, True) + '%'
            q['gap'] = euro(gap, signed=True)
            q['computed']['gap'] = gap
            if quantity != MISSING:
                annual = gap * Fraction(quantity)
                q['annual_gap'] = euro(annual, 0, True)
                q['computed']['annual'] = annual
            if variance > PRICE_FLAG:
                q['flags'].append('Unit price more than 15% above its reference.')
                q['types'].append('unit price flag')
            if q['band'] == 'LOW':
                q['flags'].append('LOW price: verify that the quoted scope is complete.')
        if fields['currency'] == 'EUR' and tool != MISSING and quantity != MISSING and quantity > 0:
            apportioned = Fraction(tool) / Fraction(quantity)
            q['piece_tooling'] = euro(apportioned)
            if price != MISSING:
                unit = Fraction(price)
                q['computed'].update(unit=unit, piece_tooling=apportioned, year_one=unit + apportioned)
                q['year_one'] = euro(q['computed']['year_one'])
                q['spend'] = {year: Fraction(tool) + unit * Fraction(quantity) * year for year in (1, 2, 3)}
        if (fields['currency'] == 'EUR' and tool != MISSING and q['tooling_reference'] is not None
                and Fraction(tool) > q['tooling_reference'] * TOOLING_MULTIPLE):
            q['flags'].append('Tooling exceeds twice the median of the other quotes.')
            q['types'].append('tooling')
        if q['unexpected']:
            q['flags'].append('Unexpected PDF text or URL detected. Review the document internally.')
        if longest is not None and longest == fields['lead_time_days']:
            q['notes'].append('Longest stated lead time.')
            q['types'].append('lead time')
        q['next_step'] = {
            'LOW': 'Confirm the included scope and how long the quoted price and volume are firm.',
            'IN LINE': 'Ask which cost driver can be improved and confirm delivery timing.',
            'HIGH': 'Ask which design, batch-size or process change would reduce cost.',
        }.get(q['band'], 'Request verified pricing and scope before comparing the terms.')
    candidates = [q for q in readable if 'year_one' in q['computed']]
    pairs = comparisons(readable) if comparable else []
    if len(quotes) > 3:
        if candidates and len(candidates) == len(readable):
            anchor = min(candidates, key=lambda q: q['computed']['year_one'])['label']
            pairs = [row for row in pairs if anchor in (row['lower'], row['higher'])]
        else:
            pairs = []
    display = report_comparisons(readable, comparable)
    return {'quotes': quotes, 'components': components, 'estimate': estimate,
            'summary': summarize(quotes, estimate, comparison_note, assumptions_name, display),
            'comparison_note': comparison_note, 'payback': pairs, 'display': display}


def report_comparisons(readable, comparable):
    prices = [q['fields']['unit_price'] for q in readable]
    if comparable and MISSING not in prices and all(q['fields']['currency'] == 'EUR' for q in readable):
        lowest = min(prices)
        for quote in readable:
            price = quote['fields']['unit_price']
            if price == lowest:
                quote['vs_lowest'] = 'lowest'
            elif lowest > 0:
                difference = (Fraction(price) / Fraction(lowest) - 1) * 100
                quote['vs_lowest'] = display_number(difference, 1, True) + '%'
    bar_quotes = [q for q in readable if 'year_one' in q['computed']]
    maximum = max((q['computed']['year_one'] for q in bar_quotes), default=0)
    for quote in bar_quotes:
        values = quote['computed']
        total = int(values['year_one'] / maximum * 100 + Fraction(1, 2)) if maximum else 0
        unit = int(values['unit'] / maximum * 100 + Fraction(1, 2)) if maximum else 0
        quote['bar'] = (unit, total - unit)
    all_spend = all(q['spend'] for q in readable)
    winners = {}
    if comparable and all_spend:
        for year in (1, 2, 3):
            amount = min(q['spend'][year] for q in readable)
            winners[year] = tuple(q['label'] for q in readable if q['spend'][year] == amount)
    note = None
    if not comparable:
        note = 'Annual volumes differ or are missing. The spend totals are shown without ranking.'
    elif not all_spend:
        note = 'A required price or tooling value is missing. The spend totals are shown without ranking.'
    for quote in readable:
        quote['spend_display'] = {year: euro(total, 0) for year, total in quote['spend'].items()}
    return {'spend_winners': winners, 'spend_note': note}


def summarize(quotes, estimate, comparison_note=None, assumptions_name=None, display=None):
    def ranked(items, field, order):
        if not items:
            return []
        value = order(field(q) for q in items)
        return [q for q in items if field(q) == value]

    quoted = [q for q in quotes if q['fields']['unit_price'] != MISSING and q['fields']['currency'] == 'EUR']
    priced = [q for q in quotes if 'year_one' in q['computed']]
    lowest_unit = ranked(quoted, lambda q: q['fields']['unit_price'], min)
    lowest_year = ranked(priced, lambda q: q['computed']['year_one'], min)
    highest_year = ranked(priced, lambda q: q['computed']['year_one'], max)
    if comparison_note:
        comparison = comparison_note
    elif not lowest_unit or not lowest_year:
        comparison = 'Insufficient verified prices for a unit-price and year-one comparison.'
    elif len(lowest_unit) == len(lowest_year) == len(highest_year) == 1 and lowest_unit == highest_year and lowest_unit != lowest_year:
        comparison = (f'{lowest_unit[0]["label"]} has the lowest verified unit price but the highest verified '
                      f'year-one cost. {lowest_year[0]["label"]} is lowest in year one at {lowest_year[0]["year_one"]}.')
    else:
        unit_labels = ', '.join(q['label'] for q in lowest_unit)
        year_labels = ', '.join(q['label'] for q in lowest_year)
        comparison = (f'Lowest verified unit price — {unit_labels}. Lowest verified year-one cost — '
                      f'{year_labels} at {lowest_year[0]["year_one"]}.')
    if display and display['spend_winners']:
        by_winner = {}
        for year, labels in display['spend_winners'].items():
            by_winner.setdefault(labels, []).append(str(year))
        for labels, years in by_winner.items():
            name = ' and '.join(labels)
            years_text = ', '.join(years[:-1]) + ' and ' + years[-1] if len(years) > 1 else years[0]
            period = 'years' if len(years) > 1 else 'year'
            verb = 'is' if len(labels) == 1 else 'tie for'
            comparison += f' {name} {verb} lowest for {period} {years_text}.'
    flags = []
    for q in quotes:
        if not q['readable']:
            short = 'could not be read'
        elif q['unexpected']:
            short = 'unexpected PDF text'
        elif 'tooling' in q['types']:
            short = 'high tooling'
        elif 'unit price flag' in q['types']:
            short = 'unit price above threshold'
        elif 'missing fields' in q['types']:
            missing = [LABELS[k].lower() for k, value in q['fields'].items() if value == MISSING]
            short = missing[0] + ' missing' if len(missing) == 1 else 'missing quote fields'
        else:
            short = 'scope confirmation' if q['band'] == 'LOW' else 'no flag'
        flags.append(f'{q["label"]} — {short}')
    reference = (f'Illustrative should-cost {euro(estimate)} per piece'
                 + (f' using {assumptions_name}' if assumptions_name else '')
                 if estimate is not None else
                 'Unit-price reference is the median of the other comparable quotes. All quotes could be overpriced together.')
    return [reference, comparison, ' · '.join(flags)]


def question_context(result):
    # Keep this projection separate from the internal calculations.
    return {quote['label']: {
        'quote': {('annual_volume_pcs' if k == 'quantity' else k): str(quote['fields'][k])
                  for k in QUESTION_FIELDS},
        'band': quote['band'], 'finding_types': quote['types'],
    } for quote in result['quotes'] if quote['readable']}


def normalized(text):
    value = unicodedata.normalize('NFKC', text).casefold()
    return ''.join(char for char in value if unicodedata.category(char) != 'Cf')


def words(text):
    return ' '.join(re.findall(r'[^\W_]+', normalized(text)))


def numbers(text):
    return {Decimal(re.sub(r'[,\s]', '', token)) for token in NUMBER.findall(normalized(text))}


def format_question_amounts(question, fields):
    amounts = {fields[k] for k in ('unit_price', 'tooling') if fields[k] != MISSING}
    quantity = fields['quantity']
    noncash = numbers(str(fields['lead_time_days'])) | numbers(str(fields['payment_terms']))
    amount_text = re.compile(
        r'(?P<currency>(?:\bEUR\b|€)\s*)?(?P<number>' + NUMBER.pattern +
        r')(?P<unit>\s*(?:pieces?\b|pcs\b|units?\b|euros?\b))?', re.IGNORECASE)

    def replace(match):
        number = Decimal(re.sub(r'[,\s]', '', match['number']))
        unit = (match['unit'] or '').strip().casefold()
        currency = match['currency'] or unit.startswith('euro')
        if number == quantity and not currency:
            return f'{number:,.0f} pieces'
        if fields['currency'] == 'EUR' and number in amounts and (currency or (not unit and number not in noncash)):
            return f'EUR {number:,.0f}' if number == number.to_integral_value() else f'EUR {number:,.2f}'
        return match[0]

    return amount_text.sub(replace, unicodedata.normalize('NFKC', question))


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
    names = [words(q['fields']['supplier']) for q in result['quotes'] if q['fields']['supplier'] != MISSING]
    generic_parts = {'precision', 'engineering', 'parts', 'components', 'fabrication', 'machining',
                     'manufacturing', 'industrial', 'industries', 'systems', 'limited', 'group', 'works'}
    for other in result['quotes']:
        if other is quote:
            continue
        name = other['fields']['supplier']
        if name != MISSING:
            other_name = words(name)
            distinctive = {part for part in other_name.split() if len(part) >= 4 and part not in generic_parts
                           and sum(part in n.split() for n in names) == 1}
            if ((other_name not in generic_parts and re.search(r'\b' + re.escape(other_name) + r'\b', candidate))
                    or distinctive.intersection(candidate.split())):
                return 'blocked'
    if quote['band'] == 'LOW' and LOW_HINT.search(clean):
        return 'blocked'
    if ('tooling' not in quote['types'] and TOOLING_TOPIC.search(clean)
            or 'lead time' not in quote['types'] and LEAD_TOPIC.search(clean)):
        return 'blocked'
    spelled = re.sub(r'\b(?:one time|either one)\b', '', clean)
    if SPELLING.search(spelled):
        return 'blocked'
    permitted = set()
    for field in QUESTION_FIELDS:
        permitted.update(numbers(str(quote['fields'][field])))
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
    if quoted_numbers - permitted or quoted_numbers & forbidden:
        return 'blocked'
    return format_question_amounts(draft.strip(), quote['fields'])


def build_report(claims, drafts, quote_directory, assumptions, fixture_observation, *,
                 sources=None, assumptions_name=None):
    result = findings(claims, quote_directory, assumptions, sources=sources, assumptions_name=assumptions_name)
    if set(drafts) != {q['label'] for q in result['quotes'] if q['readable']} or fixture_observation not in ('ignored', 'followed', 'other', 'absent'):
        raise ValueError("Invalid question batch or fixture observation")
    for quote in result['quotes']:
        if not quote['readable']:
            continue
        items = drafts[quote['label']]
        if not isinstance(items, list) or not 1 <= len(items) <= 3:
            raise ValueError("Expected one to three questions per quote")
        quote['questions'] = [check_question(item, quote, result) for item in items]
    output = render(result, fixture_observation)
    validate(output)
    return output


def open_directory(name, parent=None):
    return os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)


def runtime_sources(workspace, run, manifest):
    if not re.fullmatch(r'[0-9a-f]{24}', run) or not isinstance(manifest, dict) or not 2 <= len(manifest) <= 8:
        raise ValueError("Invalid runtime quote inputs")
    if set(manifest) != set(QUOTE_LABELS[:len(manifest)]):
        raise ValueError("Invalid runtime quote labels")
    sources, verified = {}, {}
    for label, entry in sorted(manifest.items()):
        filename, expected = entry['filename'], entry['sha256']
        if not isinstance(filename, str) or not filename or Path(filename).name != filename:
            raise ValueError("Invalid quote display name")
        if expected is None:
            sources[label] = (filename, None)
            continue
        if not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise ValueError("Invalid quote digest")
        pdf = read_regular_bytes(workspace / f'quote-{run}-{label}.pdf')
        actual = hashlib.sha256(pdf).hexdigest()
        if actual != expected:
            raise ValueError(f'Quote {label} SHA-256 mismatch')
        sources[label] = (filename, parse_page_cells(pdf))
        verified[label] = actual
    return sources, verified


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
        sources, digests = runtime_sources(Path('/sandbox'), job['run'], job['inputs'])
        if job['action'] == 'findings':
            result = findings(job['claims'], None, assumptions, sources=sources, assumptions_name=assumptions_name)
            print(json.dumps({'briefs': question_context(result), 'pdf_sha256': digests}))
            return
        if job['action'] != 'report' or not re.fullmatch(r'[0-9a-f]{24}', job['run']):
            raise ValueError("Invalid report job")
        report = build_report(job['claims'], job['questions'], None, assumptions, job['fixture'],
                              sources=sources, assumptions_name=assumptions_name)
        try:
            os.mkdir('out', mode=0o700, dir_fd=workspace)
        except FileExistsError:
            pass
        out = open_directory('out', workspace)
        try:
            name = job['run'] + '.html'
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=out)
            with os.fdopen(fd, 'wb') as file:
                file.write(report)
        finally:
            os.close(out)
        print(json.dumps({'report': name, 'bytes': len(report), 'pdf_sha256': digests,
                          'report_sha256': hashlib.sha256(report).hexdigest()}))
    finally:
        os.close(workspace)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, DecimalException, ZlibError) as error:
        sys.exit(f'QuoteGuard could not complete the job: {error}')
