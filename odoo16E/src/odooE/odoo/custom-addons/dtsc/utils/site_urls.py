"""Normalize historical internal origins; never choose a deployment hostname."""
import re
from urllib.parse import urlsplit

# These identify old links only. They are never used as destinations.
LEGACY_AUTHORITIES = frozenset({
    'shop.coinimaging.com.tw', 'coinimaging.euhon.com',
    '43.153.210.49:8069', '43.156.27.132',
})
ATTRIBUTE = re.compile(
    r"(?P<prefix>\b(?:href|src|action|formaction|poster)\s*=\s*)(?P<quote>['\"])(?P<url>.*?)(?P=quote)",
    re.IGNORECASE | re.DOTALL,
)
TAG = re.compile(r'<!--.*?-->|<script\b[^>]*>.*?</script\s*>|<style\b[^>]*>.*?</style\s*>|<[^>]+>', re.IGNORECASE | re.DOTALL)


def local_url(value):
    try:
        url = urlsplit(value)
    except ValueError:
        return value
    if url.scheme.lower() not in ('', 'http', 'https') or url.netloc.lower() not in LEGACY_AUTHORITIES:
        return value
    path = '/' + url.path.lstrip('/')
    return path + ('?' + url.query if url.query else '') + ('#' + url.fragment if url.fragment else '')


def localize_html(source):
    def attribute(match):
        return match['prefix'] + match['quote'] + local_url(match['url']) + match['quote']

    def tag(match):
        text = match[0]
        if text.startswith('<!--'):
            return text
        # Do not rewrite strings in inline JavaScript or CSS.
        if re.match(r'<(?:script|style)\b', text, re.IGNORECASE):
            end = text.index('>') + 1
            return ATTRIBUTE.sub(attribute, text[:end]) + text[end:]
        return ATTRIBUTE.sub(attribute, text)

    return TAG.sub(tag, source)
