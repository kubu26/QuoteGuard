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
    'supplier': r'\b(?:supplier|vendor|quoted by|lieferant|anbieter)\b\s*[:=–-]?',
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
PER_YEAR = re.compile(rf'({NUMBER})\s*{PIECES}\s*(?:/\s*(?:year|jahr)|(?:per|a) year|annually|pro jahr|jährlich)', re.I)
DENOMINATOR = re.compile(rf'(?:\b(?:per|je|pro)\s+|/\s*)(?:(\d{{1,8}})\s*)?{PIECES}(?=\W|$)', re.I)
TIMING = re.compile(rf'({NUMBER})\s*(?:calendar\s+)?(days?|weeks?|tage?n?|wochen?)\b', re.I)
TIER_START = re.compile(rf'\b(?:ab|from|at least|min(?:imum)?\.?|starting at)\s*({NUMBER})|({NUMBER})\s*\+', re.I)
TIER_END = re.compile(rf'\b(?:bis(?: zu)?|up to|through)\s*({NUMBER})', re.I)
TIER_RANGE = re.compile(rf'({NUMBER})\s*(?:[–—-]|\bto\b|\bbis\b)\s*({NUMBER})', re.I)
FOOTER = re.compile(r'^(?:quote|quotation|offer|angebot|date|page|seite)\b', re.I)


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
        currency = {'€': 'EUR', '£': 'GBP', '$': 'USD'}.get(currency, currency.upper())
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


def candidates(pages):
    result = {field: [] for field in EXPECTED_FIELDS}

    def add(field, value, page, line, tier=None, currency=None):
        if value not in (None, '') and len(line) <= 360:
            result[field].append((value, page, line, tier, currency))

    for page, lines in enumerate(pages, 1):
        table = 0
        before = ''
        for index, line in enumerate(lines):
            if AI_INSTRUCTION.search(line):
                before, table = '', 0
                continue
            if line and index == 0 and page == 1 and not FOOTER.search(line) and not any(
                    pattern.match(line) for pattern in PATTERNS.values()) and re.fullmatch(
                        r'[^\W\d][\w .,&()’\'-]{1,89}', line, re.UNICODE):
                add('supplier', line, page, line)
            for field in ('supplier', 'payment_terms', 'currency'):
                value, _ = labelled(field, line, before)
                if value:
                    if field == 'currency':
                        match = re.fullmatch(CURRENCY, value, re.I)
                        value = {'€': 'EUR', '£': 'GBP', '$': 'USD'}.get(value, value.upper()) if match else None
                    add(field, value, page, line)
            volume, _ = labelled('quantity', line, before)
            demand = PER_YEAR.search(line) or (TOKEN.search(volume) if volume else None)
            if demand:
                n = number(demand[0] if demand.re == TOKEN else demand[1], integral=True)
                if n and n > 0:
                    add('quantity', n, page, line)
            lead, _ = labelled('lead_time_days', line, before)
            if lead:
                matches = list(TIMING.finditer(lead))
                if len(matches) == 1 and len(TOKEN.findall(lead)) == 1:
                    match = matches[0]
                    n = number(match[1], integral=True)
                    if n is not None:
                        add('lead_time_days', n * (7 if match[2].lower().startswith(('week', 'woch')) else 1),
                            page, line)
            tool, _ = labelled('tooling', line, before)
            if tool and not TOTAL.search(line):
                for n, code, _ in money(tool):
                    add('tooling', n, page, line, currency=code)
            for n, tier, code in unit_prices(line, before, table):
                add('unit_price', n, page, line, tier, code)
            for _, code, _ in money(line):
                add('currency', code, page, line)
            header = PATTERNS['unit_price'].search(line)
            if header and not line[header.end():].strip():
                table = 5
            elif TOTAL.search(line) or FOOTER.search(line):
                table = 0
            else:
                table = max(0, table - 1)
            before = line
    return result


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
    visible = candidates(document['visible'])
    full = candidates(document['pages'])
    order = ('supplier', 'currency', 'quantity', 'unit_price', 'tooling', 'lead_time_days', 'payment_terms')
    for field in order:
        claim = claims.get(field)
        available = visible[field]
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
        values = {item[0] for item in available}
        if value is not None and type(page) is int and isinstance(line, str) and len(values) == 1 and any(
                (value, page, line) == item[:3] and item in full[field] for item in available):
            verified[field] = value
            sources[field] = (page, line)
        else:
            hidden = any(PATTERNS[field].search(line) for rows in document['tainted'] for line in rows)
            unclear = bool(full[field] or hidden or claim not in (None, MISSING))
            verified[field] = status = CHECK if unclear else MISSING
            reason = ' · check by hand. Unverified values are excluded from calculations.' if unclear else ' not stated.'
            warnings.append(LABELS[field] + reason)
    return verified, warnings, sources
