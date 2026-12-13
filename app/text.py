"""Text cleaning. Pure functions only."""
import html
import re

# Hyphen, soft hyphen, every Unicode hyphen and dash, minus sign.
DASHES = r"[\-\u00ad\u2010-\u2015\u2212\u2e3a\u2e3b\ufe58\ufe63\uff0d]"


def html_to_text(value):
    value = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", value or "")
    value = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", value)
    value = html.unescape(re.sub(r"<[^>]+>", "", value)).replace("\xa0", " ")
    value = re.sub(r"[ \t]+", " ", value)
    return re.sub(r"\s*\n\s*", "\n", value).strip()
