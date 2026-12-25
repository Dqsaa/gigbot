import pytest

from app import filters
from app.sources.base import Post, reddit_post

NOW = 1_797_150_000


def post(title, author="bob", age=0, body="", **kw):
    return reddit_post("t3_x", "forhire", title, body, author, "https://x", NOW - age, **kw)


@pytest.mark.parametrize("title, reason", [
    ("[Hiring] Python script", None), ("[TASK] excel help", None), ("[ hiring ] Web scraper", None),
    ("[Hiring] Scraping, automated APIs", None), ("[Hiring] IT support person", None),
    ("[Hiring] AI tutor", None), ("[HIRING] websites", None),
    ("[For Hire] Python developer", "no tag"), ("Hiring a Python dev", "no tag"),
    ("[Hiring] Email writer to maintain lists", "no keyword"),
    ("[Hiring] JavaScript dev", "no keyword"),
])
def test_reddit_titles(cfg, title, reason):
    assert filters.check(post(title), cfg, NOW) == reason


def test_keywords_in_the_body_count(cfg):
    assert filters.check(post("[Task] Need help today", body="Clean up my Excel file"), cfg, NOW) is None
    assert filters.check(post("[Task] Need help today", body="Walk my dog"), cfg, NOW) == "no keyword"
    assert filters.check(post("Need help today", body="[Hiring] Excel"), cfg, NOW) == "no tag"  # titles only


@pytest.mark.parametrize("author", ["", "[deleted]", "AutoModerator", None])
def test_missing_authors(cfg, author):
    assert filters.check(post("[Hiring] Python", author), cfg, NOW) == "no author"


def test_age_limit_is_per_source(cfg):
    assert filters.check(post("[Hiring] Python", age=71 * 3600), cfg, NOW) is None
    assert filters.check(post("[Hiring] Python", age=73 * 3600), cfg, NOW) == "too old"
    bid = Post("freelancer", "1", "bid", "Freelancer", "Python", "", "", "u", "u", NOW - 7 * 3600)
    assert filters.check(bid, cfg, NOW) == "too old"
    bid.posted_at = NOW - 5 * 3600
    assert filters.check(bid, cfg, NOW) is None
    bid.reject = "too many bids"
    assert filters.check(bid, cfg, NOW) == "too many bids"


@pytest.mark.parametrize("bids, kind, low, high, bonus", [
    (0, "fixed", 30, 150, 20), (2, "fixed", 500, 900, 10), (3, "fixed", 100, 400, 15), (5, "hourly", 30, 60, 5),
    (6, "fixed", 10, 20, 0), (9, "fixed", 150, 300, 10), (None, "fixed", 30, 60, 10), (None, "hourly", None, None, 0),
    (6, "fixed", None, None, 0), (6, "fixed", 50, None, 10),
])
def test_bid_bonus(cfg, bids, kind, low, high, bonus):
    assert filters.bid_bonus(bids, kind, low, high, cfg) == bonus
