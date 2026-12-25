"""Text cleaning. Pure functions only."""
import html
import re

# Hyphen, soft hyphen, every Unicode hyphen and dash, minus sign.
DASHES = r"[\-\u00ad\u2010-\u2015\u2212\u2e3a\u2e3b\ufe58\ufe63\uff0d]"
LONG_DASHES = r"[\u2013-\u2015\u2e3a\u2e3b\ufe58]"

# Freelancer.com suspends accounts for sharing contact details.
CONTACT_RE = re.compile(
    r"[\w.+-]+\s*(?:@|\(at\)|\[at\])\s*\w|(?<!\w)@\w{2,}|https?://|www\.|"
    r"\b[\w-]+\.(?:com|net|org|io|dev|me|co|app|ai|gg|ly|edu)\b|"
    r"\b(?:text|call|dm|email|message) me\b|\b(?:whatsapp|telegram|skype)\b|"
    r"\+?\d(?:[\s().\-\u2010-\u2015]*\d){6,}", re.I)
# A price or a deadline in Claude's own words. Those come from the config only.
PROMISE_RE = re.compile(
    r"[$€£₹]\s*\d|\b\d+\s*(?:usd|dollars|bucks)\b|"
    r"\b(?:in|within|by|under)\s+(?:\w+\s+){0,3}(?:minutes?|hours?|days?|weeks?|today|tonight|tomorrow)\b", re.I)
URL_RE = re.compile(r"https?://\S+")
QUESTION = "Want me to send a quick sample?"
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def html_to_text(value):
    value = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", value or "")
    value = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", value)
    value = html.unescape(re.sub(r"<[^>]+>", "", value)).replace("\xa0", " ")
    value = re.sub(r"[ \t]+", " ", value)
    return re.sub(r"\s*\n\s*", "\n", value).strip()


def strip_dashes(value):
    """Links keep theirs, because a link without them is broken."""
    value = value.replace("\ue000", "")  # our own placeholder
    links = URL_RE.findall(value)
    value = _strip_dashes(URL_RE.sub("\ue000", value))
    return re.sub("\ue000", lambda _: links.pop(0), value)


def _strip_dashes(value):
    value = value.replace("\u00ad", "")  # soft hyphens are invisible
    value = re.sub(rf"(?m)^[ \t]*{DASHES}+[ \t]*", "", value)
    value = re.sub(rf"(?<=\d)[ \t]*{DASHES}+[ \t]*(?=\$?\d)", " to ", value)
    value = re.sub(rf"[ \t]+{DASHES}+(?=\s|$)|[ \t]*(?:{LONG_DASHES}+|--+)[ \t]*", ", ", value)
    value = re.sub(DASHES, " ", value)
    value = re.sub(r"[ \t]+([,.!?;:])", r"\1", value)
    value = re.sub(r",(?:[ \t]*,)+", ",", value)
    value = re.sub(r",[ \t]*(?=[.!?;:])|,[ \t]*$", "", value, flags=re.M)
    return re.sub(r"[ \t]{2,}", " ", value).strip()


def _unwrap(raw):
    raw = re.sub(r"(?m)^\s*```\w*\s*$", "", raw or "").replace("`", "'").strip()
    quoted = len(raw) > 1 and raw[0] in "\"'\u201c" and raw[-1] in "\"'\u201d"
    return raw[1:-1].strip() if quoted else raw


def finish_dm(raw):
    """Cleans a DM. None if nothing is left."""
    value = strip_dashes(_unwrap(raw))
    return value if re.search(r"\w", value) else None


def finish_bid(raw):
    """Cleans a bid and drops any sentence with contact details. None if too little is left."""
    kept = [s for s in SENTENCE_RE.split(_unwrap(raw)) if s.strip() and not CONTACT_RE.search(s)]
    value = strip_dashes(" ".join(kept))
    return value if len(SENTENCE_RE.split(value)) >= 2 else None


def assemble(raw, offer, proof=None, between=" "):
    """Claude's two sentences, then the proof link, price, time and question, which Claude never writes.
    None if fewer than two sentences are usable."""
    kept = [s.strip() for s in SENTENCE_RE.split(_unwrap(raw)) if s.strip() and not s.strip().endswith("?")
            and not CONTACT_RE.search(s) and not PROMISE_RE.search(s)]
    if len(kept) < 2:
        return None
    parts = [strip_dashes(" ".join(kept))]
    if proof:
        parts.append(f"Here's something I worked on: {strip_dashes(proof['name'])}, {proof['url']}")
    days = f"{offer.delivery_days} day{'' if offer.delivery_days == 1 else 's'}"
    parts.append(f"I can do it for ${offer.intro_price_usd} and have it done in {days}. {QUESTION}")
    return between.join(parts)
