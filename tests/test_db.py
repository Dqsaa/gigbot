import threading
import time
from datetime import datetime

from app import db
from tests.helpers import bid, fit, reddit

NOW = int(time.time())


def test_same_id_is_a_duplicate_even_when_filtered():
    assert db.add(reddit(1), None, NOW)[0] == "added"
    assert db.add(reddit(1, title="[Hiring] Edited"), None, NOW)[:2] == ("duplicate", "same post id")
    assert db.add(reddit(2), "no keyword", NOW)[:2] == ("filtered", "no keyword")
    assert db.gig(2)["body"] == ""
    assert db.add(reddit(2), None, NOW)[0] == "duplicate"
    assert db.add(bid(1), None, NOW)[0] == "added"  # ids are per source


def test_cross_posts():
    assert db.add(reddit(1, author="Bob"), None, NOW)[0] == "added"
    assert db.add(reddit(2, "[HIRING] python-scraper!", author="bob"), None, NOW)[:2] == \
        ("duplicate", "cross post of gig 1")
    assert db.add(reddit(3, author="alice"), None, NOW)[0] == "added"
    assert db.add(reddit(4, author="bob"), None, NOW + 8 * db.DAY)[0] == "added"


def test_pasting_a_dropped_post_brings_it_back():
    db.add(reddit(1), "no keyword", NOW)
    assert db.add(reddit(1, manual=True), None, NOW)[0] == "added"
    row = db.gig(1)
    assert (row["status"], row["manual"], row["reject_reason"], row["body"]) == ("matched", 1, None, "Fix my scraper")
    db.update(1, status="skipped")
    assert db.add(reddit(1, manual=True), None, NOW)[0] == "duplicate"


def test_two_threads_cannot_add_one_post_twice():
    results = []
    threads = [threading.Thread(target=lambda: results.append(db.add(reddit(1), None, NOW)[0])) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["added"] + ["duplicate"] * 7


def test_mark_sent_keeps_first_time():
    fit(reddit(1))
    assert db.mark_sent(1, 100) and db.mark_sent(1, 200)
    assert db.gig(1)["sent_at"] == 100
    assert not db.mark_sent(99, 1)


def test_streak_uses_local_days_across_daylight_saving(cfg):
    def at(*parts):
        return int(datetime(*parts, tzinfo=cfg.tz).timestamp())
    # US clocks change on 2026-03-08, so that day has 23 hours.
    for i, when in enumerate([at(2026, 3, 7, 23, 50), at(2026, 3, 8, 23, 55), at(2026, 3, 9, 0, 5),
                              at(2026, 3, 9, 12, 0), at(2026, 3, 5, 12, 0)]):
        fit(reddit(i))
        db.mark_sent(i + 1, when)
    stats = db.stats(cfg, at(2026, 3, 9, 20, 0))
    assert (stats["streak"], stats["today"], stats["sent"]) == (3, 2, 5)
    assert db.stats(cfg, at(2026, 3, 10, 8, 0))["streak"] == 3  # nothing sent yet today
    assert db.stats(cfg, at(2026, 3, 11, 8, 0))["streak"] == 0


def test_counts(cfg):
    assert db.stats(cfg)["new"] == 0
    for i in range(3):
        fit(reddit(i))
    db.mark_sent(1, NOW)
    db.update(1, replied_at=NOW)
    stats = db.stats(cfg)
    assert (stats["new"], stats["sent"], stats["replied"], stats["newest_id"]) == (2, 1, 1, 3)


def test_month_spend_starts_over(cfg):
    db.log_call(1, "screen", "m", 1, 1, 2.5)
    now = datetime.now(cfg.tz)
    next_month = now.replace(year=now.year + now.month // 12, month=now.month % 12 + 1, day=1, hour=0, minute=1)
    assert db.month_spend(cfg) == 2.5
    assert db.month_spend(cfg, next_month.timestamp()) == 0


def test_source_rest_rules():
    for _ in range(2):
        db.source_failed("x", "failing", "boom", NOW)
    assert db.source_ready("x", NOW)
    db.source_failed("x", "failing", "boom", NOW)
    assert not db.source_ready("x", NOW) and db.source_ready("x", NOW + db.DAY + 1)
    db.source_ok("x", NOW)
    assert db.health()["x"]["failures"] == 0 and db.source_ready("x", NOW)
    db.source_failed("y", "unconfigured", "no key", NOW)
    assert db.source_ready("y", NOW)


def test_old_compose_links_become_profile_links():
    fit(reddit(1, author="some_user"))
    db.update(1, action_url="https://www.reddit.com/message/compose/?to=some_user")
    db._ready.clear()  # as after a restart
    assert db.gig(1)["action_url"] == "https://www.reddit.com/user/some_user/"


def test_old_database_gets_the_forum_column(tmp_path, monkeypatch):
    fit(reddit(1))
    with db.connect() as con:
        con.execute("ALTER TABLE gigs DROP COLUMN discord_thread")
    db._ready.clear()
    db.update(1, discord_thread="5")
    assert db.gig(1)["discord_thread"] == "5" and db.gig(1)["status"] == "new"


def test_demo_data(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("GIGBOT_DB", "restored by monkeypatch")
    db.demo(str(tmp_path / "demo.db"))
    stats = db.stats(cfg)
    assert (stats["new"], stats["sent"], stats["replied"]) == (3, 7, 2)
