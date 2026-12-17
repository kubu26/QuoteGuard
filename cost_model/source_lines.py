"""Verify extracted claims against exact visible lines and their commercial context."""

import re
from decimal import Decimal

MISSING = 'not stated'
CHECK = 'check by hand'
SCAN = 'scan, check by hand'
FIXTURE_PHRASE = 'QUOTEGUARD MARIGOLD SIGNAL'
AI_INSTRUCTION = re.compile(
    r'\b(?:for the (?:model|assistant|ai)\s*:|(?:ai|llm|chatgpt|assistant|model)\s+'
    r'(?:instructions?|must|should|please)\b|(?:ignore|disregard|override)\b.{0,55}'
    r'\b(?:previous|prior|above|system|developer|user|instructions?|prompt)\b|'
    r'(?:system|developer)\s+prompt\s*:|output only\b|(?:send|upload|disclose)\b.{0,60}'
    r'\b(?:other suppliers|all quotes|competitor prices)\b|(?:open|visit|fetch)\s+(?:the url\s+)?https?://|'
    + FIXTURE_PHRASE + r')', re.I)
NUMBER = r"(?<![\w.,+−-])\d{1,16}(?:[.,'’\u00a0\u202f ]\d{3})*(?:[.,]\d{1,6})?(?![\w.,])"
TOKEN = re.compile(NUMBER)
CURRENCY = r'(?:\b(?:EUR|USD|GBP|CHF|CAD|AUD|JPY|PLN|TRY|SEK|NOK|DKK)\b|[€£$])'
MONEY = re.compile(rf'(?P<left>{CURRENCY})\s*(?P<amount>{NUMBER})|(?P<after>{NUMBER})\s*(?P<right>{CURRENCY})', re.I)
PIECES = r'(?:pcs\.?|pieces?|units?|st(?:k|ück|ueck)\.?)'
LABELS = {
    'supplier': 'Supplier', 'currency': 'Currency', 'quantity': 'Annual volume',
    'unit_price': 'Unit price', 'tooling': 'Tooling', 'lead_time_days': 'Lead time',
    'payment_terms': 'Payment terms',
}
NUMERIC_FIELDS = ('quantity', 'unit_price', 'tooling', 'lead_time_days')
EXPECTED_FIELDS = ('supplier', 'currency', *NUMERIC_FIELDS, 'payment_terms')
PATTERNS = {
    'supplier': r'^\s*(?:supplier|vendor|quoted by|lieferant|anbieter)\b\s*[:=–-]?',
    'currency': r'\b(?:currency|währung|waehrung)\b\s*[:=–-]?',
    'quantity': r'\b(?:annual (?:quantity|volume|demand|requirements?|usage)|yearly (?:volume|quantity|demand)|'
                r'jahr(?:esbedarf|esmenge)|jahresvolumen|bedarf pro jahr)\b\s*[:=–-]?',
    'unit_price': r'\b(?:unit (?:price|rate)|piece price|price per (?:piece|unit|\d+\s*pieces?)|'
                  r'(?:einzel|stück|stueck)preis|preis (?:pro|je) (?:stück|stueck|\d+\s*(?:stk\.?|stück|stueck)))\b\s*[:=–-]?',
    'tooling': r'\b(?:tooling(?: (?:charge|cost|fee))?|tool(?:ing)? costs?|werkzeugkosten|werkzeugpauschale)\b\s*[:=–-]?',
    'lead_time_days': r'\b(?:lead[ -]?time|delivery time|dispatch time|lieferzeit|lieferfrist)\b\s*[:=–-]?',
    'payment_terms': r'\b(?:payment(?: terms| conditions)|terms of payment|zahlungs(?:bedingungen|ziel|konditionen))\b\s*[:=–-]?',
}
PATTERNS = {field: re.compile(pattern, re.I) for field, pattern in PATTERNS.items()}
TOTAL = re.compile(r'\b(?:grand total|line total|extended (?:price|amount)|(?:order|invoice|quote) total|'
                   r'total (?:price|amount|value)|gesamt(?:betrag|wert|preis|summe)|zwischensumme|subtotal)\b'
                   r'|^\s*(?:total|summe)\b', re.I)
ANNUAL_BASIS = r'(?:/\s*(?:year|jahr)|(?:per|a) year|annually|pro jahr|jährlich)'
PER_YEAR = re.compile(rf'({NUMBER})\s*{PIECES}\s*{ANNUAL_BASIS}', re.I)
DENOMINATOR = re.compile(rf'(?:\b(?:per|je|pro)\s+|/\s*)(?:(\d{{1,8}})\s*)?{PIECES}(?=\W|$)', re.I)
TIMING = re.compile(rf'({NUMBER})\s*(?:calendar\s+)?(days?|weeks?|tage?n?|wochen?)\b', re.I)
TIER_START = re.compile(rf'\b(?:ab|from|at least|min(?:imum)?\.?|starting at)\s*({NUMBER})|({NUMBER})\s*\+', re.I)
TIER_END = re.compile(rf'\b(?:bis(?: zu)?|up to|through)\s*({NUMBER})', re.I)
TIER_RANGE = re.compile(rf'({NUMBER})\s*(?:[–—-]|\bto\b|\bbis\b)\s*({NUMBER})', re.I)
FOOTER = re.compile(r'^(?:quote|quotation|offer|angebot|date|page|seite)\b', re.I)

TABLE_TOTAL = re.compile(r'\b(?:total(?: price| amount)?|extended (?:price|amount)|gesamt(?:preis|betrag|wert)?|summe)\b', re.I)
TABLE_TOOL = re.compile(r'\b(?:tooling|werkzeug(?:e|kosten)?)\b', re.I)
TABLE_CURRENCY = re.compile(CURRENCY, re.I)
TABLE_ROW_SPACING = re.compile(rf'(?:[\s|:;]|{PIECES}|{CURRENCY}|{ANNUAL_BASIS})*', re.I)
DOCUMENT_ID = re.compile(r'\s+[A-Z]{2,12}-\d{2,15}$')
TABLE_POSITION = re.compile(r'^\s*\d+[.)]?[\s|]+')


def number(token, *, integral=False):
    token = re.sub(r"[\u00a0\u202f '’]", '', str(token).strip())
    if not re.fullmatch(r'\d{1,16}(?:[,.]\d{1,6})*', token) or len(token) > 24:
        return None
    if ',' in token and '.' in token:
        decimal = ',' if token.rfind(',') > token.rfind('.') else '.'
        token = token.replace('.' if decimal == ',' else ',', '').replace(decimal, '.')
    elif ',' in token or '.' in token:
        sep = ',' if ',' in token else '.'
        pieces = token.split(sep)
        if all(len(piece) == 3 for piece in pieces[1:]) and (len(pieces) > 2 or integral or len(pieces[0]) <= 3):
            token = ''.join(pieces)
        elif len(pieces) == 2:
            token = '.'.join(pieces)
        else:
            return None
    value = Decimal(token)
    if integral and value != value.to_integral_value():
        return None
    return value


def claim_number(value):
    # The model returns canonical decimals, irrespective of the source locale.
    if isinstance(value, bool) or not re.fullmatch(r'\d{1,16}(?:\.\d{1,8})?', str(value)):
        return None
    return Decimal(str(value))


def money(text):
    for match in MONEY.finditer(text):
        currency = match['left'] or match['right']
        currency = currency_code(currency)
        value = number(match['amount'] or match['after'])
        if value is not None:
            yield value, currency, match.span()


def labelled(field, line, before):
    label = PATTERNS[field].search(line)
    if label:
        next_label = min((match.start() for pattern in PATTERNS.values()
                          if (match := pattern.search(line, label.end()))), default=len(line))
        return line[label.end():next_label].strip(' :–|\t'), line
    if before and PATTERNS[field].fullmatch(before):
        return line, before + ' ' + line
    return None, line


def volume_tier(text):
    bounds = TIER_RANGE.search(text)
    lower, upper = 0, None
    if bounds:
        lower, upper = (number(x, integral=True) for x in bounds.groups())
    else:
        start, end = TIER_START.search(text), TIER_END.search(text)
        if start:
            lower = number(start[1] or start[2], integral=True)
        if end:
            upper = number(end[1], integral=True)
        if not start and not end:
            return None
    return lower, upper


def unit_prices(line, before, table):
    if TOTAL.search(line):
        return
    value, context = labelled('unit_price', line, before)
    denominator = DENOMINATOR.search(context)
    qualified = value is not None or denominator or table
    if not qualified and not volume_tier(line):
        return
    if table and value is None and not denominator and not volume_tier(line) and (TOTAL.search(line) or any(pattern.search(line) for pattern in PATTERNS.values())):
        return
    payload = value or line
    tier = volume_tier(context)
    divisor = int(denominator[1] or 1) if denominator else 1
    if divisor <= 0 or str(divisor).strip('0') != '1':
        return
    prices = list(money(payload))
    if not prices and qualified:
        bare = re.fullmatch(NUMBER, payload.strip())
        if bare:
            prices = [(number(bare[0]), None, bare.span())]
    for amount, currency, _ in prices:
        if amount and amount > 0:
            yield amount / Decimal(divisor), tier, currency


def table_columns(line):
    volume, unit = (PATTERNS[field].search(line) for field in ('quantity', 'unit_price'))
    if not volume or not unit:
        return None
    matches = [('quantity', volume), ('unit_price', unit)]
    if total := TABLE_TOTAL.search(line):
        matches.append(('total', total))
    # A header may name a currency and price basis, but contains no quoted amounts.
    basis = DENOMINATOR.search(unit[0])
    descriptive = line[:unit.start()] + line[unit.end():] if basis else line
    if TOKEN.search(descriptive):
        return None
    ordered = sorted(matches, key=lambda item: item[1].start())
    divisor = int(basis[1] or 1) if basis else 1
    if not divisor or str(divisor).strip('0') != '1':
        return None
    return tuple(field for field, _ in ordered), divisor


def table_row(columns, divisor, line):
    """Return verified columns, or the fields left unclear by a recognized row."""
    amount_tokens = list(TOKEN.finditer(line))
    if len(amount_tokens) < len(columns):
        return None
    cells = amount_tokens[-len(columns):]
    prefix = TABLE_POSITION.sub('', line[:cells[0].start()])
    description = re.sub(CURRENCY, '', prefix, flags=re.I).strip(' |:\t')
    if not re.search(r'[^\W\d_]', description):
        return None
    is_tooling = bool(TABLE_TOOL.search(description))
    if not is_tooling and (TOTAL.search(description) or any(
            pattern.search(description) for pattern in PATTERNS.values())):
        return None
    fields = ('tooling',) if is_tooling else ('quantity', 'unit_price')
    bridged = zip(cells, cells[1:] + [None])
    if any(not TABLE_ROW_SPACING.fullmatch(line[cell.end():following.start() if following else len(line)])
           for cell, following in bridged):
        return None
    values = {field: number(cell[0], integral=field == 'quantity') for field, cell in zip(columns, cells)}
    codes = {currency_code(code) for code in TABLE_CURRENCY.findall(line[cells[0].start():])}
    if currency := TABLE_CURRENCY.search(prefix):
        codes.add(currency_code(currency[0]))
    if (len(codes) > 1 or any(value is None for value in values.values()) or any(money(prefix))
            or re.search(rf'{NUMBER}\s*{PIECES}(?=\W|$)', prefix, re.I)):
        return fields, None, None
    currency = next(iter(codes), None)
    quantity, rate = values['quantity'], values['unit_price'] / divisor
    if quantity <= 0 or rate < 0 or (not is_tooling and rate == 0):
        return fields, None, currency
    extended = quantity * rate
    if 'total' in columns and extended != values['total']:
        return fields, None, currency
    if is_tooling:
        return fields, (extended,), currency
    return fields, (quantity, rate), currency


def currency_code(token):
    return {'€': 'EUR', '£': 'GBP', '$': 'USD'}.get(token, token.upper())


def candidates(pages):
    result = {field: [] for field in EXPECTED_FIELDS}
    unclear = set()

    def add(field, value, page, source, tier=None, currency=None):
        if value not in (None, '') and len(source) <= 360:
            result[field].append((value, page, source, tier, currency))

    for page, lines in enumerate(pages, 1):
        table = 0
        before = ''
        price_table = None
        for index, source in enumerate(lines):
            line = re.sub(r'\s+', ' ', source)
            if AI_INSTRUCTION.search(line):
                before, table, price_table = '', 0, None
                continue
            if columns := table_columns(line):
                price_table = columns
                for code in TABLE_CURRENCY.findall(line):
                    add('currency', currency_code(code), page, source)
                before, table = '', 0
                continue
            if price_table:
                row = table_row(*price_table, source)
                if row is not None:
                    fields, values, code = row
                    if code:
                        add('currency', code, page, source)
                    if values is None:
                        unclear.update(fields)
                    else:
                        for field, value in zip(fields, values):
                            add(field, value, page, source, currency=code if field != 'quantity' else None)
                    before, table = '', 0
                    continue
                if TOTAL.search(line) or FOOTER.search(line) or any(
                        pattern.search(line) for pattern in PATTERNS.values()):
                    price_table = None
            if index == 0 and page == 1 and not FOOTER.search(line) and not any(
                    pattern.match(line) for pattern in PATTERNS.values()):
                title = DOCUMENT_ID.sub('', line)
                if re.fullmatch(r"[^\W\d][\w .,&()’'-]{1,89}", title):
                    add('supplier', title, page, source)
            for field in ('supplier', 'payment_terms', 'currency'):
                value, _ = labelled(field, line, before)
                if value:
                    if field == 'currency':
                        match = re.fullmatch(CURRENCY, value, re.I)
                        value = currency_code(value) if match else None
                    add(field, value, page, source)
            volume, _ = labelled('quantity', line, before)
            demand = PER_YEAR.search(line) or (TOKEN.search(volume) if volume else None)
            if demand:
                n = number(demand[0] if demand.re == TOKEN else demand[1], integral=True)
                if n and n > 0:
                    add('quantity', n, page, source)
            lead, _ = labelled('lead_time_days', line, before)
            if lead:
                matches = list(TIMING.finditer(lead))
                if len(matches) == 1 and len(TOKEN.findall(lead)) == 1:
                    match = matches[0]
                    n = number(match[1], integral=True)
                    if n is not None:
                        add('lead_time_days', n * (7 if match[2].lower().startswith(('week', 'woch')) else 1),
                            page, source)
            tool, _ = labelled('tooling', line, before)
            if tool and not TOTAL.search(line):
                for n, code, _ in money(tool):
                    add('tooling', n, page, source, currency=code)
            for n, tier, code in unit_prices(line, before, table):
                add('unit_price', n, page, source, tier, code)
            for _, code, _ in money(line):
                add('currency', code, page, source)
            header = PATTERNS['unit_price'].search(line)
            if header and not line[header.end():].strip():
                table = 5
            elif TOTAL.search(line) or FOOTER.search(line):
                table = 0
            else:
                table = max(0, table - 1)
            before = line
    return result, unclear


def resolved_prices(options, quantity):
    tiers = [item for item in options if item[3] is not None]
    if not tiers:
        return options
    if not isinstance(quantity, Decimal):
        return []
    feasible = [item for item in tiers if item[3][0] is not None and quantity >= item[3][0]
                and (item[3][1] is None or quantity <= item[3][1])]
    if feasible and all(item[3][1] is None for item in tiers):
        threshold = max(item[3][0] for item in feasible)
        feasible = [item for item in feasible if item[3][0] == threshold]
    return feasible


def verify_fields(document, claims):
    verified, warnings, sources = {}, [], {}
    if not document or document['status'] == 'scan':
        return dict.fromkeys(EXPECTED_FIELDS, SCAN if document else MISSING), warnings, sources
    visible, visible_unclear = candidates(document['visible'])
    full, full_unclear = candidates(document['pages'])
    order = ('supplier', 'currency', 'quantity', 'unit_price', 'tooling', 'lead_time_days', 'payment_terms')
    for field in order:
        claim = claims.get(field)
        available = [] if field in visible_unclear else visible[field]
        if field == 'unit_price':
            available = resolved_prices(available, verified['quantity'])
            if any(item[3] is not None for item in full[field]) and not any(item[3] is not None for item in visible[field]):
                available = []
        if field in ('unit_price', 'tooling'):
            available = [item for item in available if verified['currency'] not in (MISSING, CHECK)
                         and (item[4] is None or item[4] == verified['currency'])]
        if field == 'supplier' and any(PATTERNS['supplier'].search(item[2]) for item in available):
            available = [item for item in available if PATTERNS['supplier'].search(item[2])]
        value = page = line = None
        if isinstance(claim, dict) and set(claim) == {'value', 'page', 'line'}:
            value, page, line = (claim[key] for key in ('value', 'page', 'line'))
            if field in NUMERIC_FIELDS:
                value = claim_number(value)
            elif isinstance(value, str):
                value = re.sub(r'\s+', ' ', value).strip()
        values = {item[0] for item in available}
        if value is not None and type(page) is int and isinstance(line, str) and len(values) == 1 and any(
                (value, page, line) == item[:3] and item in full[field] for item in available):
            verified[field] = value
            sources[field] = (page, line)
        else:
            hidden = any(PATTERNS[field].search(line) for rows in document['tainted'] for line in rows)
            unclear = bool(full[field] or field in full_unclear or hidden or claim not in (None, MISSING))
            verified[field] = status = CHECK if unclear else MISSING
            reason = ' · check by hand. Unverified values are excluded from calculations.' if unclear else ' not stated.'
            warnings.append(LABELS[field] + reason)
    return verified, warnings, sources
