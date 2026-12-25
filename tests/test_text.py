import re

import pytest

from app.config import Offer
from app.text import DASHES, assemble, finish_bid, finish_dm, html_to_text, strip_dashes


@pytest.mark.parametrize("raw, clean", [
    ("5-10 hours", "5 to 10 hours"),
    ("5 – 10 hours", "5 to 10 hours"),
    ("$15-$20", "$15 to $20"),
    ("front-end work", "front end work"),
    ("I can help - no problem", "I can help, no problem"),
    ("word—word", "word, word"),
    ("word — word", "word, word"),
    ("wait--what", "wait, what"),
    ("- first\n- second", "first\nsecond"),
    ("ends badly —.", "ends badly."),
    ("ends with one -", "ends with one"),
    ("well, - ok", "well, ok"),
    ("co­operate", "cooperate"),
    ("no dashes here.", "no dashes here."),
])
def test_strip_dashes(raw, clean):
    assert strip_dashes(raw) == clean


@pytest.mark.parametrize("code", [0x2D, 0xAD, *range(0x2010, 0x2016), 0x2212, 0x2E3A, 0x2E3B, 0xFE58, 0xFE63, 0xFF0D])
def test_every_dash_character_is_removed(code):
    dash = chr(code)
    for raw in (f"a{dash}b", f"a {dash} b", f"1{dash}2", f"{dash} a", f"a {dash}", dash * 3):
        assert not re.search(DASHES, strip_dashes(raw)), f"U+{code:04X} in {raw!r}"


def test_finish_dm():
    assert finish_dm('"Hey - I can fix it."') == "Hey, I can fix it."
    assert finish_dm("```\nHey `you`.\n```") == "Hey 'you'."
    assert finish_dm("See https://x.test/a-b-c - ok") == "See https://x.test/a-b-c, ok"
    assert finish_dm("odd \ue000 character") == "odd character"
    assert finish_dm(" . ") is None and finish_dm("") is None


@pytest.mark.parametrize("extra", [
    "I can do it for $500.", "That's 200 dollars.", "Done in 2 days.", "You'll have it by tomorrow.",
    "I'd finish within a few hours.", "Is that ok?", "See https://evil.test.", "Text me at 240 555 1234.",
])
def test_only_the_config_sets_price_time_and_question(extra):
    good = "Your scraper broke. I'd fix the selectors first."
    ending = "I can do it for $60 and have it done in 1 day. Want me to send a quick sample?"
    assert assemble(f"{good} {extra}", Offer(60, 1)) == f"{good} {ending}"
    assert assemble(f"Your scraper broke. {extra}", Offer(60, 1)) is None


@pytest.mark.parametrize("bad", [
    "Text me at 240 555 1234.", "Call me on 240-555-1234.", "Reach me at 240–555–1234.",
    "Mail sai@example.com today.", "Mail sai (at) example dot com.", "See https://example.org/x.",
    "My site is mysite.dev.", "I am @someone there.", "Find me on WhatsApp.", "Use Telegram for chat.",
    "Just email me.", "More at github.com/someone.",
])
def test_finish_bid_drops_contact_details(bad):
    good = "Your scraper broke on the new layout. I'd fix the selectors first. How often does it run?"
    assert finish_bid(f"{good} {bad}") == good
    assert finish_bid(f"{bad} {good}") == good


def test_finish_bid_keeps_normal_text_and_fails_when_short():
    text = "Your 500 rows need a 2 step cleanup. I'd use Python 3.13 and Node.js for it. Is $50 to $150 right?"
    assert finish_bid(text) == text
    assert finish_bid("Fix it. Text me at 240 555 1234.") is None
    assert finish_bid("") is None


def test_html_to_text():
    assert html_to_text("<p>One &amp; two<br>three</p><script>x()</script><li>four</li>") == "One & two\nthree\nfour"
    assert html_to_text(None) == ""
