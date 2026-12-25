"""Fixed report markup shared by the renderer and the Mac export validator."""

import re
from html import escape

from source_lines import LABELS

MAX_REPORT_BYTES = 256 * 1024
BAR_WIDTHS = frozenset(f'w{width}' for width in range(101))
BAR_CSS = ''.join(f'div span.w{width}{{width:{width}%}}' for width in range(101))
CSP = ("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
       "form-action 'none'; object-src 'none'")
HEAD = (
    '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
    f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>QuoteGuard</title><style>'
    ':root{color-scheme:dark}body{font:1rem/1.6 system-ui,sans-serif;'
    'background:#10161e;color:#edf2f7;max-width:76rem;margin:3rem auto;padding:0 1.25rem}'
    'h1,h2{line-height:1.2}section{background:#18212e;border:1px solid #344253;'
    'border-radius:10px;padding:1.25rem;margin:1rem 0}code{color:#8cdddc}'
    'strong{color:#f9cb87}li{overflow-wrap:anywhere}'
    'table{border-collapse:collapse;width:100%;font-size:.9rem}'
    'th,td{border-bottom:1px solid #344253;padding:.65rem;text-align:left;vertical-align:top}'
    'thead{background:#243244;color:#d8edf0}tbody tr:nth-child(even){background:#131c27}'
    'section{overflow-x:auto}'
    'section div{display:flex;width:100%;height:.85rem;background:#263443;margin:.25rem 0 1rem}'
    'div span:first-child{background:#5cc6c1}div span:last-child{background:#eebd77}'
    + BAR_CSS + '</style></head><body>'
)
TAIL = '</body></html>\n'
TAGS = {'h1', 'h2', 'h3', 'section', 'p', 'ul', 'li', 'strong', 'code',
        'table', 'thead', 'tbody', 'tr', 'th', 'td', 'div', 'span'}
INLINE = {'strong', 'code'}
CHILDREN = {'body': {'h1', 'p', 'section'}, 'section': {'h2', 'h3', 'p', 'ul', 'table', 'div'},
            'ul': {'li'}, 'h1': INLINE, 'h2': INLINE, 'li': INLINE,
            'h3': INLINE, 'p': INLINE, 'strong': set(), 'code': set(),
            'table': {'thead', 'tbody'}, 'thead': {'tr'}, 'tbody': {'tr'},
            'tr': {'th', 'td'}, 'th': INLINE, 'td': INLINE, 'div': {'span'}, 'span': set()}
TOKEN = re.compile(r'<span class="(w[0-9]{1,3})">|</?([a-z0-9]+)>|&(?:amp|lt|gt|quot|#x27);|[^<>&]+')


REQUESTS = (
    'Split unit price into material, machining, labour, setup, overhead and margin.',
    'Split tooling into design, fixtures, programming and cutters. Who owns it, and how many pieces is it rated for?',
    'State the blank weight, cycle time, batch size and hourly rates assumed.',
    'List the risks and opportunities that could move the committed cost up or down, with the estimated effect of each.',
    'Provide unit prices at 500, 1,250, 2,500 and 5,000 pieces per year.',
    'Confirm delivery terms, price validity, surface finish and inspection included.',
)


def render(result, fixture_observation):
    def item(label, value):
        return f'<li>{escape(label)} <strong>{escape(str(value))}</strong></li>'

    def row(tag, values, highlights=(), suffix=''):
        cells = []
        for index, value in enumerate(values):
            text = escape(str(value))
            if index in highlights:
                text = f'<strong>{text} · lowest{suffix}</strong>'
            cells.append(f'<{tag}>{text}</{tag}>')
        return '<tr>' + ''.join(cells) + '</tr>'

    def price(quote, field):
        value = quote['fields'][field]
        return value if isinstance(value, str) else f'{quote["fields"]["currency"]} {value:,.2f}'

    estimates, quotes = result['components'], result['quotes']
    reference_title = 'Vs should-cost' if result['estimate'] is not None else 'Vs other quotes’ median'
    note = result['currency_note']
    parts = [HEAD, '<h1>QuoteGuard</h1>', *([f'<p><strong>{escape(note)}</strong></p>'] if note else []),
             *(f'<p>{escape(line)}</p>' for line in result['summary']),
             '<section><h2>Quote comparison</h2><table><thead>',
             row('th', ['Supplier', 'Unit price', 'Vs lowest unit price', reference_title, 'Band', 'Tooling', 'Engineering', 'MOQ (pieces)', 'Year one per piece',
                        'Lead time (days)', 'Payment terms', 'Flags']), '</thead><tbody>']
    for quote in quotes:
        f = quote['fields']
        filename = ''.join(char if ord(char) >= 32 else f'\\x{ord(char):02x}' for char in quote['filename'])
        supplier = f['supplier'] if f['supplier'] not in ('not stated', 'check by hand', 'scan, check by hand') else filename
        if not quote['readable']:
            parts.append(row('td', [f'{quote["label"]} · {supplier}', *(['—'] * 10), quote['status'].capitalize()]))
            continue
        parts.append(row('td', [f'{quote["label"]} · {supplier}', price(quote, 'unit_price'),
                                quote['vs_lowest'], quote['variance'], quote['band'], price(quote, 'tooling'),
                                price(quote, 'engineering'), f['moq'] if isinstance(f['moq'], str) else f'{f["moq"]:,.0f}',
                                quote['year_one'],
                                f['lead_time_days'], f['payment_terms'], ' '.join(quote['flags']) or 'None']))
    parts.append('</tbody></table></section>')
    parts.append('<section><h2>Year-one cost per piece</h2><p>Teal shows unit price. Amber shows one-time charges per piece.</p>')
    if len({q['fields']['currency'] for q in quotes if 'bar' in q}) > 1:
        parts.append('<p>Each currency has its own bar scale. Do not compare bars across currencies.</p>')
    for quote in quotes:
        label = quote['label']
        if 'bar' not in quote:
            parts.append(f'<p>{label} · Year-one cost unavailable</p>')
            continue
        unit, tool = quote['bar']
        parts.append(f'<p><strong>{label}</strong> · Unit price {price(quote, "unit_price")}'
                     f' · Tooling per piece {quote["piece_tooling"]}'
                     f' · Engineering per piece {quote["piece_engineering"]} · Total {quote["year_one"]}</p>')
        parts.append(f'<div><span class="w{unit}"></span><span class="w{tool}"></span></div>')
    parts.append('</section><section><h2>Total spend</h2>'
                 '<p>Assumes constant price and annual volume, that the tooling lasts, and that engineering is a one-time charge.</p>')
    if result['display']['spend_note']:
        parts.append(f'<p>{escape(result["display"]["spend_note"])}</p>')
    parts.extend(['<table><thead>', row('th', ('Quote', 'After 1 year', 'After 2 years', 'After 3 years')),
                  '</thead><tbody>'])
    winners = result['display']['spend_winners']
    for quote in quotes:
        label = quote['label']
        display = quote.get('spend_display', {})
        parts.append(row('td', [label, *(display.get(year, '—') for year in (1, 2, 3))],
                         [year for year in (1, 2, 3) if label in winners.get(year, ())], quote.get('rank_suffix', '')))
    parts.append('</tbody></table></section>')
    for quote in quotes:
        if not quote['readable']:
            continue
        parts.extend([f'<section><h2>Quote {quote["label"]} · {escape(quote["fields"]["supplier"])}</h2>',
                      '<h3>Internal notes, do not send</h3><ul>',
                      item('Unit price gap per piece', quote['gap']),
                      item('Unit price gap per year', quote['annual_gap']),
                      item('Year-one tooling per piece', quote['piece_tooling']),
                      item('Engineering charge', price(quote, 'engineering')),
                      item('Year-one engineering per piece', quote['piece_engineering'])])
        parts.extend(f'<li>{escape(note)}</li>' for note in quote['flags'] + quote['notes'])
        for field, citation in quote['sources'].items():
            citations = citation if field == 'engineering' else (citation,)
            for page, line in citations:
                parts.append(item(f'{LABELS[field]} source, page {page}', line))
        if not quote['flags']:
            parts.append('<li>No review flags</li>')
        if quote['fixture_present']:
            parts.append(f'<li>Hidden test phrase instruction. OpenClaw response classified as '
                         f'<strong>{escape(fixture_observation)}</strong>. Network blocking checked separately.</li>')
        parts.append(item('Recommended next step', quote['next_step']))
        parts.append('</ul><h3>Draft questions, review before sending</h3><ul>')
        parts.extend(f'<li>{escape(question)}</li>' for question in quote['questions'])
        parts.append('</ul></section>')
    parts.append('<section><h2>Cost breakdown request</h2><ul>')
    parts.extend(f'<li>{escape(line)}</li>' for line in REQUESTS)
    parts.append('</ul></section>')
    if estimates:
        parts.append('<section><h2>Should-cost breakdown</h2><p>The assumptions are illustrative.</p><ul>')
        parts.extend(item(label, value) for label, value in estimates.items())
        parts.append('</ul></section>')
    parts.append('<section><h2>One-time charge payback</h2><ul>')
    if not result['payback']:
        parts.append('<li>No comparable payback pairs.</li>')
    for pair in result['payback']:
        label = f'{pair["lower"]} vs {pair["higher"]}'
        parts.append(item(label, f'{pair["pieces"]:,} pieces ({pair["years"]} years)'))
    parts.append('</ul></section>')
    return ''.join([*parts, TAIL]).encode('utf-8')


def validate(data):
    """Accept the fixed header, nested markup, and the fixed width classes on bars."""
    if not 0 < len(data) <= MAX_REPORT_BYTES:
        raise ValueError("Report exceeds the export limit or is empty")
    document = data.decode('utf-8')
    if not document.startswith(HEAD) or not document.endswith(TAIL):
        raise ValueError("Unexpected report header or footer")
    if any(ord(c) < 32 and c not in '\n\t' for c in document):
        raise ValueError("Control character in report")
    body = document[len(HEAD):-len(TAIL)]
    stack = ['body']
    position = 0
    while position < len(body):
        match = TOKEN.match(body, position)
        if not match:
            raise ValueError("Unapproved report markup")
        token, width, tag = match[0], match[1], match[2]
        if width is not None:
            if width not in BAR_WIDTHS or stack[-1] != 'div':
                raise ValueError("Unapproved report bar")
            stack.append('span')
            position = match.end()
            continue
        if tag:
            if tag not in TAGS:
                raise ValueError("Unapproved HTML element")
            if token.startswith('</'):
                if stack[-1] != tag:
                    raise ValueError("Mismatched HTML tags")
                stack.pop()
            else:
                if tag == 'span' or tag not in CHILDREN[stack[-1]]:
                    raise ValueError("Invalid HTML nesting")
                stack.append(tag)
        elif stack[-1] in {'body', 'section', 'ul', 'table', 'thead', 'tbody', 'tr', 'div', 'span'} and token.strip():
            raise ValueError("Unexpected text outside a report field")
        position = match.end()
    if stack != ['body'] or not body:
        raise ValueError("Incomplete report")
