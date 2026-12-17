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
    'background:#10161e;color:#edf2f7;max-width:54rem;margin:3rem auto;padding:0 1.25rem}'
    'h1,h2{line-height:1.2}section{background:#18212e;border:1px solid #344253;'
    'border-radius:10px;padding:1.25rem;margin:1rem 0}code{color:#8cdddc}'
    'strong{color:#f9cb87}li{overflow-wrap:anywhere}</style></head><body>'
)
TAIL = '</body></html>\n'
TAGS = {'h1', 'h2', 'section', 'p', 'ul', 'li', 'strong', 'code'}
INLINE = {'strong', 'code'}
CHILDREN = {'body': {'h1', 'p', 'section'}, 'section': {'h2', 'p', 'ul'},
            'ul': {'li'}, 'h1': INLINE, 'h2': INLINE, 'li': INLINE,
            'p': INLINE, 'strong': set(), 'code': set()}
TOKEN = re.compile(r'</?([a-z0-9]+)>|&(?:amp|lt|gt|quot|#x27);|[^<>&]+')


def render(assumptions, estimates, quotes):
    def item(label, value):
        return f'<li>{escape(label)} <strong>{escape(str(value))}</strong></li>'

    parts = [HEAD, '<h1>QuoteGuard</h1>',
             '<p>Assumptions <strong>illustrative</strong></p>',
             '<section><h2>Should-cost estimate</h2><ul>']
    parts.extend(item(label, value) for label, value in estimates.items())
    parts.append('</ul></section>')
    for quote in quotes:
        parts.extend([f'<section><h2>{escape(quote["supplier"])}</h2><ul>'])
        parts.extend(item(label, value) for label, value in quote['fields'].items())
        parts.append('</ul><p>Review notes</p><ul>')
        parts.extend(f'<li>{escape(note)}</li>' for note in quote['warnings'])
        if not quote['warnings']:
            parts.append('<li>No review flags</li>')
        parts.append('</ul><p>Supplier questions</p><ul>')
        parts.extend(f'<li>{escape(question)}</li>' for question in quote['questions'])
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
        elif stack[-1] in {'body', 'section', 'ul'} and token.strip():
            raise ValueError("Unexpected text outside a report field")
        position = match.end()
    if stack != ['body'] or not body:
        raise ValueError("Incomplete report")
