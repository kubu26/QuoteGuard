"""Fixed report markup shared by the renderer and the Mac export validator."""

import re
from html import escape

MAX_REPORT_BYTES = 256 * 1024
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
    'section{overflow-x:auto}</style></head><body>'
)
TAIL = '</body></html>\n'
TAGS = {'h1', 'h2', 'h3', 'section', 'p', 'ul', 'li', 'strong', 'code',
        'table', 'thead', 'tbody', 'tr', 'th', 'td'}
INLINE = {'strong', 'code'}
CHILDREN = {'body': {'h1', 'p', 'section'}, 'section': {'h2', 'h3', 'p', 'ul', 'table'},
            'ul': {'li'}, 'h1': INLINE, 'h2': INLINE, 'li': INLINE,
            'h3': INLINE, 'p': INLINE, 'strong': set(), 'code': set(),
            'table': {'thead', 'tbody'}, 'thead': {'tr'}, 'tbody': {'tr'},
            'tr': {'th', 'td'}, 'th': INLINE, 'td': INLINE}
TOKEN = re.compile(r'</?([a-z0-9]+)>|&(?:amp|lt|gt|quot|#x27);|[^<>&]+')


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

    def row(tag, values):
        return '<tr>' + ''.join(f'<{tag}>{escape(str(value))}</{tag}>' for value in values) + '</tr>'

    def price(value):
        return 'not stated' if value == 'not stated' else f'EUR {value:,.2f}'

    estimates, quotes = result['components'], result['quotes']
    reference_title = 'Vs should-cost' if result['estimate'] is not None else 'Vs other quotes’ median'
    parts = [HEAD, '<h1>QuoteGuard</h1>',
             *(f'<p>{escape(line)}</p>' for line in result['summary']),
             '<section><h2>Quote comparison</h2><table><thead>',
             row('th', ['Supplier', 'Unit price', reference_title, 'Band', 'Tooling', 'Year one per piece',
                        'Lead time (days)', 'Payment terms', 'Flags']), '</thead><tbody>']
    for quote in quotes:
        f = quote['fields']
        supplier = f['supplier'] if f['supplier'] != 'not stated' else quote['filename']
        if not quote['readable']:
            parts.append(row('td', [f'{quote["label"]} · {supplier}', *(['—'] * 7), 'Could not be read']))
            continue
        parts.append(row('td', [f'{quote["label"]} · {f["supplier"]}', price(f['unit_price']),
                                quote['variance'], quote['band'], price(f['tooling']), quote['year_one'],
                                f['lead_time_days'], f['payment_terms'], ' '.join(quote['flags']) or 'None']))
    parts.append('</tbody></table></section>')
    for quote in quotes:
        if not quote['readable']:
            continue
        parts.extend([f'<section><h2>Quote {quote["label"]} · {escape(quote["fields"]["supplier"])}</h2>',
                      '<h3>Internal notes, do not send</h3><ul>',
                      item('Unit price gap per piece', quote['gap']),
                      item('Unit price gap per year', quote['annual_gap']),
                      item('Year-one tooling per piece', quote['piece_tooling'])])
        parts.extend(f'<li>{escape(note)}</li>' for note in quote['flags'] + quote['notes'])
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
    parts.append('<section><h2>Higher tooling payback</h2><ul>')
    if not result['payback']:
        parts.append('<li>No comparable payback pairs.</li>')
    for pair in result['payback']:
        label = f'{pair["lower"]} vs {pair["higher"]}'
        parts.append(item(label, f'{pair["pieces"]:,} pieces ({pair["years"]} years)'))
    parts.append('</ul></section>')
    return ''.join([*parts, TAIL]).encode('utf-8')


def validate(data):
    """Accept the fixed header and only attribute-free, nested report markup."""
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
        token, tag = match[0], match[1]
        if tag:
            if tag not in TAGS:
                raise ValueError("Unapproved HTML element")
            if token.startswith('</'):
                if stack[-1] != tag:
                    raise ValueError("Mismatched HTML tags")
                stack.pop()
            else:
                if tag not in CHILDREN[stack[-1]]:
                    raise ValueError("Invalid HTML nesting")
                stack.append(tag)
        elif stack[-1] in {'body', 'section', 'ul', 'table', 'thead', 'tbody', 'tr'} and token.strip():
            raise ValueError("Unexpected text outside a report field")
        position = match.end()
    if stack != ['body'] or not body:
        raise ValueError("Incomplete report")
