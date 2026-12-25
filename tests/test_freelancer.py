import json
from pathlib import Path

import httpx
import pytest

from app import filters
from app.sources import base, freelancer
from tests.fixtures.make_freelancer import NOW

DATA = json.loads((Path(__file__).parent / "fixtures/freelancer.json").read_text())


@pytest.fixture
def posts(cfg, web):
    web(lambda request: httpx.Response(200, json=DATA))
    return {p.source_id: p for p in freelancer.fetch(cfg)}


def test_fields(posts):
    p = posts["1"]
    assert (p.source, p.kind, p.label, p.tags) == ("freelancer", "bid", "Freelancer", ["3 BIDS"])
    assert p.url == p.action_url == "https://www.freelancer.com/projects/python/1"
    assert p.source_pay == "$30 to $150 fixed" and p.bonus == 15
    assert posts["4"].tags == ["1 BID"]
    assert "7" not in posts and "10" not in posts  # not English, and broken


def test_pay_in_usd(posts):
    assert posts["2"].source_pay == "$27 to $135 fixed"
    assert posts["4"].source_pay == "$1 to $4/hr"
    assert posts["5"].source_pay == ""
    assert posts["9"].source_pay == "$20+/hr"


def test_which_ones_pass(cfg, posts):
    reasons = {i: filters.check(p, cfg, NOW) for i, p in posts.items()}
    assert reasons == {"1": None, "2": None, "3": "too many bids", "4": None, "5": None, "6": "too old",
                       "8": None, "9": None}
    assert posts["8"].tags == [] and posts["8"].bonus == 0


def test_minimum_hourly_pay_still_works(cfg, web):
    cfg.filters.min_hourly_usd = 15.0
    web(lambda request: httpx.Response(200, json=DATA))
    assert {p.source_id: p.reject for p in freelancer.fetch(cfg)}["4"] == "low pay"


def test_one_bad_query_is_fine_but_all_bad_is_down(cfg, web):
    replies = [httpx.Response(500)] + [httpx.Response(200, json=DATA)] * 9
    web(lambda request: replies.pop(0))
    assert freelancer.fetch(cfg)
    web(lambda request: httpx.Response(200, json={"status": "error"}))
    with pytest.raises(base.SourceDown):
        freelancer.fetch(cfg)
    web(lambda request: httpx.Response(200, text="<html>"))
    with pytest.raises(base.SourceDown, match="JSON"):
        freelancer.fetch(cfg)
