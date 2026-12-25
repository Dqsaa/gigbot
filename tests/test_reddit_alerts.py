"""The fixture copies the shape of a Google Alerts feed. Its posts and ids are made up."""
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db, filters, main, notify, scanner
from app.sources import SOURCES, base, reddit_alerts
from tests.helpers import fit, reddit

XML = (Path(__file__).parent / "fixtures/google_alerts.xml").read_bytes()
NOW = 1_798_142_400  # an hour or so after the entries
FEED = "https://www.google.com/alerts/feeds/1/"
HEADERS = {"X-Gigbot-Key": "k"}


@pytest.fixture
def on(cfg):
    cfg.sources.reddit_alerts.enabled, cfg.sources.reddit_alerts.feeds = True, [FEED + "1", FEED + "2"]
    return cfg


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("GIGBOT_PASTE_KEY", "k")
    monkeypatch.setattr(main, "kick_processing", lambda: None)
    main._paste_times.clear()
    return TestClient(main.app)


def paste(api, post_id="1ab1", **kw):
    return api.post("/api/paste", headers=HEADERS, json={
        "url": f"https://www.reddit.com/r/forhire/comments/{post_id}/slug/", "title": "[Hiring] Dog app in Python",
        "body": "The whole post", "author": "ann", "sub": "forhire"} | kw).json()


def test_links_are_unwrapped_and_only_reddit_posts_kept():
    posts = reddit_alerts.parse(XML)
    assert [(p.source, p.source_id, p.label) for p in posts] == [
        ("reddit", "t3_1ab1", "r/forhire"), ("reddit", "t3_1ab2", "r/slavelabour"),
        ("reddit", "t3_1ab3", "r/hiring"), ("reddit", "t3_1ab4", "r/forhire")]
    assert [p.title for p in posts] == [
        "[Hiring] Fix my Python scraper, it's broken", "Need help cleaning up a customer list",
        "[Hiring] Google Sheets automation", "Looking for a person to walk my dog"]
    first = posts[0]
    assert first.body == "I need someone to fix a Python scraper & export to Excel. ..."
    assert first.url == first.action_url == "https://www.reddit.com/r/forhire/comments/1ab1/"
    assert first.author == "" and first.posted_at == 1798140600


def test_no_author_or_tag_is_fine_but_other_filters_still_apply(cfg):
    posts = reddit_alerts.parse(XML)
    assert [filters.check(p, cfg, NOW) for p in posts] == [None, None, None, "no keyword"]
    assert filters.check(posts[0], cfg, NOW + 73 * 3600) == "too old"


def test_only_google_is_loaded(on, web):
    asked = []

    def handler(request):
        asked.append(request.url.host)
        return httpx.Response(200, content=XML)
    web(handler)
    assert [name for name, _ in SOURCES["reddit_alerts"](on)] == ["reddit_alerts"]
    assert len(reddit_alerts.fetch(on)) == 8 and asked == ["www.google.com"] * 2


def test_a_redirect_is_not_followed(on, web):
    web(lambda request: httpx.Response(302, headers={"location": "https://www.reddit.com/r/forhire/"}))
    with pytest.raises(base.SourceDown, match="302"):
        reddit_alerts.fetch(on)


def test_one_bad_feed_is_fine_but_all_bad_is_down(on, web):
    replies = [httpx.Response(400), httpx.Response(200, content=XML)]
    web(lambda request: replies.pop(0))
    assert len(reddit_alerts.fetch(on)) == 4
    web(lambda request: httpx.Response(200, text="<html>Sorry</html>"))
    with pytest.raises(base.SourceDown, match="not a feed"):
        reddit_alerts.fetch(on)
    on.sources.reddit_alerts.feeds = []
    with pytest.raises(base.SourceUnconfigured):
        reddit_alerts.fetch(on)


def test_scan_adds_each_post_once(on, web, monkeypatch):
    monkeypatch.setattr(scanner.time, "time", lambda: NOW)
    on.sources.reddit.enabled = False
    web(lambda request: httpx.Response(200, content=XML))  # both feeds hold the same posts
    assert scanner.run_scan(on, use_llm=False) == "reddit_alerts 8, matched 3, fits 0"
    assert scanner.run_scan(on, use_llm=False) == "reddit_alerts 8, matched 0, fits 0"


def test_dedupes_with_api_paste_both_ways(cfg, api):
    first, second = reddit_alerts.parse(XML)[:2]
    assert scanner.ingest(first, cfg, NOW)[0] == "added"
    assert paste(api) == {"status": "duplicate", "reason": "same post id"}
    assert paste(api, "1ab2")["status"] == "added"
    assert scanner.ingest(second, cfg, NOW)[:2] == ("duplicate", "same post id")
    assert db.gig(2)["author"] == "ann" and db.gig(3) is None


def test_full_post_is_judged_again_if_the_snippet_was_dropped(cfg, api):
    dropped = reddit_alerts.parse(XML)[3]
    assert scanner.ingest(dropped, cfg, NOW)[:2] == ("filtered", "no keyword")
    assert scanner.ingest(dropped, cfg, NOW)[0] == "duplicate"
    assert paste(api, "1ab4")["status"] == "added"
    gig = db.gig(1)
    assert (gig["status"], gig["author"], gig["body"], gig["reject_reason"]) == ("matched", "ann", "The whole post", None)
    db.update(1, status="rejected")
    assert paste(api, "1ab4")["status"] == "duplicate"  # once is enough


def test_full_post_can_be_filtered_too(cfg, api):
    scanner.ingest(reddit_alerts.parse(XML)[3], cfg, NOW)
    assert paste(api, "1ab4", title="[For Hire] Python dev") == {"status": "filtered", "reason": "no tag"}
    assert db.gig(1)["status"] == "filtered" and db.gig(1)["reject_reason"] == "no tag" and db.gig(2) is None


def test_discord_and_dashboards_link_to_the_post(cfg):
    gig = fit(reddit_alerts.parse(XML)[0])
    text = notify.build_post(gig, cfg)["embeds"][0]["description"]
    assert "[Open post](https://www.reddit.com/r/forhire/comments/1ab1/)" in text
    assert "Message u/" not in text and "/user/" not in text and "u/ " not in text
    local = TestClient(main.app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8080")
    html = local.get("/").text
    assert 'data-open="https://www.reddit.com/r/forhire/comments/1ab1/"' in html and "/user/" not in html
    assert "/user/user1/" in fit(reddit(1))["action_url"]  # posts with an author still open the profile
