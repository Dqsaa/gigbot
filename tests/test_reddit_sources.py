from pathlib import Path

import httpx
import pytest

from app.sources import SOURCES, base, reddit_api, reddit_browser, reddit_rss

FIX = Path(__file__).parent / "fixtures"
OK, GONE = (FIX / "reddit_rss_ok.xml").read_bytes(), (FIX / "reddit_rss_404.xml").read_bytes()


def test_rss_parses_posts():
    posts = reddit_rss.parse(OK, "forhire")
    assert [p.source_id for p in posts] == ["t3_aaa111", "t3_aaa222", "t3_aaa333", "t3_aaa444"]
    first = posts[0]
    assert (first.source, first.kind, first.label, first.author) == ("reddit", "dm", "r/forhire", "client_one")
    assert first.body == "My scraper broke & I need help.\nPays $70"
    assert first.action_url == "https://www.reddit.com/user/client_one/"
    assert first.posted_at == 1797163200
    assert posts[3].author == ""


def test_rss_shut_down(cfg, web):
    asked = []

    def handler(request):
        asked.append(request.url.host)
        if request.url.host.startswith("old"):
            return httpx.Response(302, headers={"location": "https://old.reddit.com/login/?x=1"})
        return httpx.Response(404, content=GONE)
    web(handler)
    with pytest.raises(base.SourceBlocked, match="404.*login"):
        reddit_rss.fetch(cfg)
    assert len(asked) == 4  # two subs per host, then it stops asking


def test_rss_waits_out_one_429_and_skips_one_bad_sub(cfg, web):
    replies = [httpx.Response(429, headers={"x-ratelimit-reset": "36"}), httpx.Response(200, content=OK),
               httpx.Response(404)] + [httpx.Response(200, content=GONE) for _ in cfg.sources.reddit.subs[2:]]
    waits = web(lambda request: replies.pop(0))
    assert len(reddit_rss.fetch(cfg)) == 4
    assert waits[0] == 36 and all(5 <= w <= 10 for w in waits[1:])


def test_network_error_is_source_down(cfg, web):
    def handler(request):
        raise httpx.ConnectTimeout("slow")
    web(handler)
    with pytest.raises(base.SourceDown, match="ConnectTimeout"):
        reddit_rss.fetch(cfg)


def test_api_needs_credentials(cfg):
    with pytest.raises(base.SourceUnconfigured):
        reddit_api.fetch(cfg)


def test_api_reads_posts(cfg, web, monkeypatch):
    monkeypatch.setenv("REDDIT_CLIENT_ID", "id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "secret")
    cfg.sources.reddit.subs = ["forhire"]
    child = {"data": {"name": "t3_b1", "title": "[Hiring] SQL", "selftext": "hi", "author": "ann",
                      "permalink": "/r/forhire/comments/b1/x/", "created_utc": 1797000000.0}}

    def handler(request):
        if request.url.path.endswith("access_token"):
            assert request.method == "POST" and b"password" not in request.content
            return httpx.Response(200, json={"access_token": "tok"})
        assert request.headers["authorization"] == "Bearer tok"
        return httpx.Response(200, json={"data": {"children": [child]}})
    web(handler)
    assert reddit_api.fetch(cfg)[0].url == "https://www.reddit.com/r/forhire/comments/b1/x/"


def test_browser_route_is_off_by_default_and_stops_at_captcha(cfg):
    assert [name for name, _ in SOURCES["reddit"](cfg)] == ["rss", "api"]
    for title, url in [("Reddit - Prove your humanity", "https://x"), ("", "https://www.reddit.com/login/")]:
        with pytest.raises(base.SourceBlocked):
            reddit_browser.check_blocked(title, url)
