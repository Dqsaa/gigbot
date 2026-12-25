import json
import time

import pytest

from app import db, llm, notify, scanner
from app.sources import SOURCES, base
from tests.helpers import FakeClaude, bid, reddit, reply

DM = "Hey, I can fix this. I'd start with the selectors."
BID = "The layout changed. I'd fix the selectors."
ENDING = "I can do it for $75 and have it done in 7 days. Want me to send a quick sample?"


@pytest.fixture
def world(monkeypatch, cfg):
    """Fake sources, Claude and Discord. world.screen is what Haiku answers."""
    class World:
        reddit, freelancer = [], []
        screen = {"fit": True, "score": 80, "reason": "Good.", "pay": "$70"}
        sent = []
    cfg.sources.freelancer.enabled = True  # off by default, but the code stays
    w = World()
    w.sent, w.status = [], []

    def answer(request):
        if "output_config" in request and "format" in request["output_config"]:
            result = w.screen(request) if callable(w.screen) else w.screen
            return reply(json.dumps(result))
        return reply(BID if "bid messages" in request["system"] else DM)

    def source(name):
        def fetch(cfg):
            posts = getattr(w, name)
            if isinstance(posts, Exception):
                raise posts
            return posts
        return lambda cfg: [(name, fetch)]
    w.claude = FakeClaude(answer)
    monkeypatch.setattr(llm, "make_client", lambda: w.claude)
    monkeypatch.setitem(SOURCES, "reddit", source("reddit"))
    monkeypatch.setitem(SOURCES, "freelancer", source("freelancer"))
    monkeypatch.setattr(notify, "is_quiet", lambda cfg, now=None: False)
    monkeypatch.setattr(notify, "sleep", lambda s: None)

    def post(payload, thread=None, webhook="DISCORD_WEBHOOK_URL"):
        (w.status if "STATUS" in webhook else w.sent).append(payload)
        return "sent", "", {"channel_id": "t1"}
    monkeypatch.setattr(notify, "post", post)
    return w


def titles(w):
    return [p["thread_name"] for p in w.sent if "thread_name" in p]


def test_full_run(cfg, world):
    world.reddit = [reddit(1), reddit(2, title="[For Hire] Python dev"), reddit(1)]
    world.freelancer = [bid(1), bid(2, reject="too many bids")]
    assert scanner.run_scan(cfg) == "reddit 3, freelancer 2, matched 2, fits 2"
    assert db.gig(1)["message"] == f"{DM}\n{ENDING}"
    assert [g["message"] for g in db.new_gigs() if g["kind"] == "bid"] == [f"{BID} {ENDING}"]
    assert sorted(titles(world)) == ["Python bid", "[Hiring] Python scraper"]
    calls = len(world.claude.requests)
    assert scanner.run_scan(cfg).endswith("matched 0, fits 0")
    assert len(world.claude.requests) == calls and len(world.sent) == 4  # a post and a message each


def test_freelancer_is_not_asked_when_off(cfg, world):
    cfg.sources.freelancer.enabled = False
    world.freelancer = [bid(1)]
    assert "freelancer" not in scanner.run_scan(cfg) and db.gig(1) is None


def test_low_bids_stay_on_the_dashboard_only(cfg, world):
    world.screen = {"fit": True, "score": 79, "reason": "Ok.", "pay": "$40"}
    world.freelancer, world.reddit = [bid(1)], [reddit(1)]
    scanner.run_scan(cfg)
    assert titles(world) == ["[Hiring] Python scraper"]  # the minimum is for bids only
    held = [g for g in db.new_gigs() if g["kind"] == "bid"][0]
    assert held["discord_status"] == "held" and held["message"] is None
    assert sum("bid messages" in r["system"] for r in world.claude.requests) == 0
    cfg.discord.min_bid_score = 50  # lowering the limit later does not spend money on old bids
    scanner.process_pending(cfg)
    assert db.gig(held["id"])["message"] is None


def test_one_broken_source_does_not_stop_the_rest(cfg, world):
    world.reddit, world.freelancer = RuntimeError("boom"), [bid(1)]
    assert scanner.run_scan(cfg) == "reddit failing, freelancer 1, matched 1, fits 1"
    assert "boom" in db.health()["reddit"]["last_error"]


def test_routes_fall_back_in_order_and_blocked_ones_rest(cfg, world, monkeypatch):
    asked = []

    def route(name, result):
        def fetch(cfg):
            asked.append(name)
            if isinstance(result, Exception):
                raise result
            return result
        return name, fetch
    monkeypatch.setitem(SOURCES, "reddit", lambda cfg: [
        route("rss", base.SourceBlocked("captcha")), route("api", base.SourceUnconfigured("no key")),
        route("browser", [reddit(1)])])
    now = int(time.time())
    assert scanner.fetch_source("reddit", cfg, now)[1] == "1"
    assert scanner.fetch_source("reddit", cfg, now)[1] == "1"
    assert asked == ["rss", "api", "browser", "api", "browser"]
    scanner.fetch_source("reddit", cfg, now + db.DAY + 1)
    assert asked.count("rss") == 2


def test_summary_skips_blocked_reddit_once_posts_are_sent_in(cfg, world, monkeypatch):
    def blocked(cfg):
        raise base.SourceBlocked("captcha")
    monkeypatch.setitem(SOURCES, "reddit", lambda cfg: [("rss", blocked)])
    world.freelancer = []
    assert scanner.run_scan(cfg).startswith("reddit blocked, freelancer 0")
    db.source_ok("feeder", int(time.time()))
    assert scanner.run_scan(cfg).startswith("freelancer 0")


def test_rejections_and_expiry(cfg, world):
    world.screen = {"fit": False, "score": 10, "reason": "Full time job.", "pay": ""}
    scanner.ingest(reddit(1), cfg)
    scanner.ingest(reddit(2), cfg)
    db.update(2, posted_at=int(time.time()) - 80 * 3600)
    assert scanner.process_pending(cfg) == 0
    assert (db.gig(1)["status"], db.gig(1)["reject_reason"]) == ("rejected", "Full time job.")
    assert db.gig(2)["reject_reason"] == "expired before screening"
    assert world.sent == [] and len(world.claude.requests) == 1


def test_budget_stop_leaves_rows_waiting(cfg, world):
    cfg.llm.monthly_budget_usd = 0.0
    world.reddit = [reddit(1)]
    scanner.run_scan(cfg)
    assert db.gig(1)["status"] == "matched" and world.claude.requests == []
    cfg.llm.monthly_budget_usd = 0.01  # enough to screen, not to draft
    scanner.process_pending(cfg)
    assert db.gig(1)["status"] == "new" and db.gig(1)["message"] is None
    assert "No draft" in world.sent[0]["embeds"][0]["description"]
    scanner.process_pending(cfg)
    assert [s["content"][:27] for s in world.status] == ["The monthly Claude budget i"] * 2  # once per budget


def test_manual_posts_are_always_kept(cfg, world):
    world.screen = {"fit": False, "score": 5, "reason": "Not IT.", "pay": ""}
    scanner.ingest(reddit(1, title="Odd title", manual=True, age=999 * 3600), cfg)
    assert scanner.process_pending(cfg) == 1
    assert db.gig(1)["status"] == "new" and db.gig(1)["message"]
    cfg.llm.monthly_budget_usd = 0.0
    scanner.ingest(reddit(2, title="Another", manual=True), cfg)
    scanner.process_pending(cfg)
    assert (db.gig(2)["status"], db.gig(2)["score"]) == ("new", 0)


def test_unusable_answers_give_up_after_three_tries(cfg, world):
    world.screen = {"nonsense": 1}
    scanner.ingest(reddit(1), cfg)
    for _ in range(3):
        assert db.gig(1)["status"] == "matched"
        scanner.process_pending(cfg)
    assert db.gig(1)["reject_reason"] == "screen failed"


def test_api_outage_changes_nothing_and_bad_request_hits_one_row(cfg, world, monkeypatch):
    for i in range(3):
        scanner.ingest(reddit(i), cfg)

    def down(bad):
        def screen(gig, cfg):
            raise llm.Unavailable("x", bad)
        return screen
    monkeypatch.setattr(llm, "screen", down(False))
    scanner.process_pending(cfg)
    assert [g["screen_attempts"] for g in db.matched()] == [0, 0, 0]
    monkeypatch.setattr(llm, "screen", down(True))
    scanner.process_pending(cfg)
    assert sorted(g["screen_attempts"] for g in db.matched()) == [0, 0, 1]


def test_only_one_scan_at_a_time(cfg, world):
    with scanner.SCAN_LOCK:
        assert scanner.run_scan(cfg) == "busy"


def test_made_up_source_needs_no_other_change(cfg, world):
    post = base.Post("handshake", "msg1:0", "apply", "Handshake", "Part time Python tutor", "Body", "", "https://h.test",
                     "https://h.test/apply", int(time.time()), tags=["CAMPUS"])
    assert scanner.ingest(post, cfg)[0] == "added"
    assert scanner.process_pending(cfg) == 1
    embed = world.sent[0]["embeds"][0]
    assert embed["description"].startswith("FIT 80 · Handshake · CAMPUS · $70\nGood.\n[Apply here](")
    assert len(world.claude.requests) == 1  # screened, not drafted


def test_alerts_go_to_the_status_channel_once(cfg, world, monkeypatch):
    def down(gig, cfg):
        raise llm.Unavailable(f"HTTP 401: request {time.time_ns()}", needs_owner=True)
    real = llm.screen
    monkeypatch.setattr(llm, "screen", down)
    world.freelancer = [bid(1)]
    for _ in range(3):
        scanner.run_scan(cfg)
    assert len(world.status) == 1 and "HTTP 401" in world.status[0]["content"] and world.sent == []
    monkeypatch.setattr(llm, "screen", real)
    scanner.run_scan(cfg)
    world.freelancer = base.SourceBlocked("HTTP 403")  # it worked before, so this is news
    world.reddit = base.SourceBlocked("HTTP 404")
    scanner.run_scan(cfg)
    scanner.run_scan(cfg)
    assert sorted(s["content"] for s in world.status[1:]) == [
        "freelancer stopped working: HTTP 403", "reddit stopped working: HTTP 404"]


def test_routes_that_never_worked_stay_quiet(cfg, world):
    world.reddit = base.SourceBlocked("HTTP 404")
    scanner.run_scan(cfg)
    assert world.status == []
