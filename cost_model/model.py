"""Verify draft extraction against the bundled quotes and render cost results."""

import json
import os
import re
import sys
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from pathlib import Path
from zlib import error as ZlibError

HERE = Path(__file__).resolve().parent
# The launcher uses Python isolated mode. Import only the reviewed image files.
if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
from quote_pdf import FIELD_PATTERNS, field_text, read_page_cells
from report_html import MAX_REPORT_BYTES, render, validate

MISSING = 'not stated'
QUOTE_NAMES = ('quote_A.pdf', 'quote_B.pdf', 'quote_C.pdf')
NUMERIC_FIELDS = tuple(FIELD_PATTERNS)
EXPECTED_FIELDS = ('supplier', 'currency', *NUMERIC_FIELDS, 'payment_terms')
DISPLAY = {
    'currency': 'Currency', 'quantity': 'Annual quantity', 'unit_price': 'Unit price',
    'tooling': 'Tooling', 'lead_time_days': 'Lead time (calendar days)',
    'payment_terms': 'Payment terms',
}
APPROVED_QUESTION_TEXT = frozenset({
    'Can you provide a breakdown of the unit price?',
    'What operations are included in the unit price?',
    'Is the tooling charge one-time and who owns the tooling?',
    'What drives the quoted lead time?',
    'What payment terms can you offer?',
    'What supports the quoted annual volume?',
})


def comparable_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        return None
    token = str(value).strip()
    if not re.fullmatch(r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,16})(?:\.[0-9]{1,2})?', token):
        return None
    return Decimal(token.replace(',', ''))


def verify_quote(pdf, claims):
    try:
        sources = field_text(read_page_cells(pdf))
        warnings = []
    except (OSError, ValueError, ZlibError):
        sources = {}
        warnings = ['Unsupported or unreadable quote PDF. No values could be verified.']
    verified = {}
    for field in EXPECTED_FIELDS:
        claim, source = claims.get(field), sources.get(field)
        if field in NUMERIC_FIELDS:
            claimed_number, source_number = comparable_number(claim), comparable_number(source)
            match = claimed_number is not None and claimed_number == source_number
            if field in ('quantity', 'lead_time_days') and match:
                match = claimed_number == claimed_number.to_integral_value()
            if match:
                verified[field] = source_number
            else:
                verified[field] = MISSING
                warnings.append(f'{DISPLAY[field]} not stated or extracted value does not match the PDF.')
        elif source and isinstance(claim, str) and source.casefold() == claim.strip().casefold():
            verified[field] = source
        else:
            verified[field] = MISSING
            if claim not in (None, MISSING) or field in ('supplier', 'currency'):
                warnings.append(f'{field.capitalize().replace("_", " ")} could not be verified.')
    return verified, warnings


def money(value):
    return 'EUR ' + format(value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), ',f')


def supplier_questions(questions, fields):
    # Drafts select reviewed wording. Only this supplier's verified fields can fill it.
    context_fields = {
        'Can you provide a breakdown of the unit price?': 'unit_price',
        'What operations are included in the unit price?': 'unit_price',
        'Is the tooling charge one-time and who owns the tooling?': 'tooling',
        'What drives the quoted lead time?': 'lead_time_days',
        'What supports the quoted annual volume?': 'quantity',
    }
    for question in questions:
        if not isinstance(question, str) or question not in APPROVED_QUESTION_TEXT:
            yield 'blocked'
            continue
        field = context_fields.get(question)
        value = fields.get(field, MISSING)
        if value == MISSING:
            yield question
        elif field in ('unit_price', 'tooling') and fields['currency'] == 'EUR':
            yield f'{question} Quoted {DISPLAY[field].lower()} {money(value)}.'
        elif field in ('quantity', 'lead_time_days'):
            yield f'{question} Quoted {DISPLAY[field].lower()} {value:,}.'
        else:
            yield question


def build_report(drafts, quote_directory, assumptions):
    if set(drafts) != set(QUOTE_NAMES):
        raise ValueError("Provide one extraction for each of quote_A.pdf, quote_B.pdf and quote_C.pdf")
    if assumptions.get('status') not in ('DRAFT', 'APPROVED') or assumptions.get('currency') != 'EUR':
        raise ValueError("Unsupported assumptions")
    params = {name: Decimal(value) for name, value in assumptions.items()
              if name not in ('status', 'currency')}
    if any(not value.is_finite() or value < 0 for value in params.values()):
        raise ValueError("Cost assumptions must be finite and nonnegative")
    if params['batch_size'] <= 0:
        raise ValueError("Setup batch size must be positive")
    scrap_credit = params['scrap_mass_kg'] * params['scrap_eur_per_kg']
    material = params['blank_mass_kg'] * params['material_eur_per_kg'] - scrap_credit
    machining = params['machine_minutes'] / 60 * params['machine_eur_per_hour']
    labour = params['labour_minutes'] / 60 * params['labour_eur_per_hour']
    setup = params['setup_hours'] * params['setup_eur_per_hour'] / params['batch_size']
    direct = material + machining + labour + setup + params['finishing_per_unit']
    overhead = direct * params['overhead_fraction']
    margin = (direct + overhead) * params['margin_fraction']
    estimate = direct + overhead + margin
    if estimate <= 0:
        raise ValueError("Estimated unit cost must be positive")
    estimates = {
        'Material per unit after scrap credit': money(material),
        'Machining per unit, excluding operator': money(machining),
        'Labour per unit': money(labour), 'Batch setup per unit': money(setup),
        'Deburring and finishing per unit': money(params['finishing_per_unit']),
        'Direct cost per unit': money(direct),
        f'Overhead ({params["overhead_fraction"]:.0%}, conservative)': money(overhead),
        f'Margin ({params["margin_fraction"]:.0%}, conservative)': money(margin),
        'Should-cost per unit': money(estimate),
    }
    quotes = []
    for name in QUOTE_NAMES:
        draft = drafts[name]
        if set(draft) != {'fields', 'questions'} or set(draft['fields']) != set(EXPECTED_FIELDS):
            raise ValueError(f'Invalid extraction keys for {name}')
        if not isinstance(draft['questions'], list) or len(draft['questions']) > 12:
            raise ValueError(f'Invalid question list for {name}')
        fields, warnings = verify_quote(quote_directory / name, draft['fields'])
        price, tooling = fields['unit_price'], fields['tooling']
        currency_ok = fields['currency'] == assumptions['currency']
        display = {label: money(fields[field]) if currency_ok and field in ('unit_price', 'tooling')
                   and fields[field] != MISSING else fields[field] for field, label in DISPLAY.items()}
        quantity = fields['quantity']
        if currency_ok and price != MISSING:
            variance = (price - estimate) / estimate
            display['Unit price vs should-cost'] = f'{variance:+.1%}'
            if variance > params['unit_variance_fraction']:
                warnings.append(f'Unit price more than {params["unit_variance_fraction"]:.0%} above should-cost.')
            if quantity != MISSING:
                display['Annual spend before tooling'] = money(price * quantity)
        if currency_ok and tooling != MISSING and quantity != MISSING and quantity > 0:
            display['Year-one tooling per piece'] = money(tooling / quantity)
        supplier = fields['supplier'] if fields['supplier'] != MISSING else name
        quotes.append({'supplier': supplier, 'fields': display, 'warnings': warnings,
                       'questions': supplier_questions(draft['questions'], fields)})
    result = render(assumptions, estimates, quotes)
    validate(result)
    return result


def main():
    raw = sys.stdin.buffer.read(MAX_REPORT_BYTES + 1)
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("Extraction input is too large")
    drafts = json.loads(raw, parse_float=Decimal)
    assumptions = json.loads((HERE / 'assumptions.json').read_text())
    result = build_report(drafts, HERE / 'quotes', assumptions)
    sandbox = os.open('/sandbox', os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        try:
            os.mkdir('out', mode=0o700, dir_fd=sandbox)
        except FileExistsError:
            pass
        out = os.open('out', os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=sandbox)
        try:
            fd = os.open('report.html', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=out)
            with os.fdopen(fd, 'wb') as file:
                file.write(result)
        finally:
            os.close(out)
    finally:
        os.close(sandbox)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, DecimalException) as error:
        sys.exit(f'QuoteGuard could not generate the report: {error}')
