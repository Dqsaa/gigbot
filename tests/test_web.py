import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import config, db, llm, main, notify
from app.kinds import rarity
from tests.helpers import FakeClaude, bid, fit, reddit, reply


@pytest.fixture(autouse=True)
def quiet_background(monkeypatch):
    monkeypatch.setattr(main, "kick_processing", lambda: None)
    main._wrong_pins.update(count=0, until=0.0)


@pytest.fixture
def local():
    """The Pi's own screen."""
    return TestClient(main.app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8080")


@pytest.fixture
def phone(monkeypatch):
    monkeypatch.setenv("DASHBOARD_PIN", "123456")
    monkeypatch.setenv("SESSION_SECRET", "s" * 64)
    return TestClient(main.app, client=("192.168.1.30", 5000), base_url="http://192.168.1.50:8080",
                      follow_redirects=False)


def events(response):
    return json.loads(response.headers["hx-trigger"])


# Access

def test_no_pin_means_no_outside_access():
    outside = TestClient(main.app, client=("192.168.1.30", 5000))
    for path in ("/", "/kiosk", "/settings", "/paste", "/login", "/partials/board"):
        assert outside.get(path).status_code == 403, path
    assert outside.post("/scan").status_code == 403
    assert outside.get("/health").json() == {"ok": True}


def test_pin_login(phone, monkeypatch):
    assert phone.get("/").headers["location"] == "/login"
    assert phone.get("/partials/board", headers={"HX-Request": "true"}).headers["hx-redirect"] == "/login"
    fit(reddit(1))
    assert phone.post("/gigs/1/skip").headers["location"] == "/login" and db.gig(1)["status"] == "new"
    assert "WRONG PIN" in phone.post("/login", data={"pin": "000000"}).text
    assert phone.post("/login", data={"pin": "123456"}).headers["location"] == "/"
    assert phone.get("/").status_code == 200
    monkeypatch.setenv("DASHBOARD_PIN", "999999")  # a new PIN logs everyone out
    assert phone.get("/").status_code == 303


def test_lockout(phone, monkeypatch):
    for _ in range(5):
        phone.post("/login", data={"pin": "0"})
    assert "TOO MANY" in phone.post("/login", data={"pin": "123456"}).text
    assert phone.get("/").status_code == 303
    monkeypatch.setattr(main.time, "monotonic", lambda now=time.monotonic(): now + 61)
    assert phone.post("/login", data={"pin": "123456"}).status_code == 303


def test_other_websites_cannot_press_buttons(local):
    fit(reddit(1))
    assert local.post("/gigs/1/skip", headers={"Origin": "https://evil.test"}).status_code == 403
    assert local.post("/gigs/1/skip", headers={"Origin": "null"}).status_code == 403
    assert db.gig(1)["status"] == "new"
    assert local.post("/gigs/1/skip", headers={"Origin": "http://127.0.0.1:8080"}).status_code == 204


def test_local_access_needs_a_local_host_name():
    rebound = TestClient(main.app, client=("127.0.0.1", 5000), base_url="http://evil.test:8080")
    assert rebound.get("/").status_code == 403


# Pages

def test_every_page_renders_empty_and_full(local):
    paths = ["/", "/?tab=sent", "/?tab=replied", "/?tab=funnel", "/?tab=unknown", "/?tab=nonsense&open=99", "/kiosk", "/partials/kiosk", "/kiosk/menu",
             "/settings", "/skipped", "/paste", "/login"]
    for path in paths:
        assert local.get(path).status_code == 200, path
    fit(reddit(1))
    fit(bid(1))
    fit(reddit(2), message=None, draft_attempts=3)
    db.mark_sent(1, int(time.time()))
    for path in paths:
        assert local.get(path).status_code == 200, path
    assert "Draft failed" in local.get("/?open=3").text


def test_static_links_change_with_the_file(local):
    for path in ("/", "/kiosk"):
        links = re.findall(r'(?:src|href)="(/static/[^"]+)"', local.get(path).text)
        assert len(links) >= 4 and all(re.search(r"\?v=\d+$", link) for link in links)
        assert all(local.get(link).status_code == 200 for link in links)


def test_board_shows_counts_tags_and_one_open_card(local):
    fit(reddit(1))
    fit(bid(1), score=91)
    html = local.get("/").text
    assert "NEW 2" in html and "4 BIDS" in html and "FIT 91" in html and "REDO BID" in html
    assert html.count("COPY + OPEN") == 1
    assert "TODAY 0/2" in html


def test_untrusted_text_is_escaped(local):
    fit(reddit(1, title='[Hiring] <script>alert(1)</script> "x" python'), message='"><img src=x onerror=alert(1)>')
    db.update(1, reason="<b>bold</b>", pay="<i>")
    for path in ("/", "/kiosk", "/gigs/1/edit"):
        html = local.get(path).text
        assert "<script>alert" not in html and "<img src=x" not in html and "<i>" not in html


def test_unknown_source_and_kind_apply_needs_no_template_change(local):
    post = bid(1, title="Campus job")
    post.source, post.kind, post.label, post.tags = "handshake", "apply", "Handshake", ["CAMPUS"]
    fit(post, message=None)
    for path in ("/", "/kiosk"):
        html = local.get(path).text
        assert "Handshake" in html and "CAMPUS" in html and "Good fit." in html and "REDO" not in html


# Kiosk

def test_kiosk_paging(local):
    for i in range(3):
        fit(reddit(i))
    first = local.get("/kiosk").text
    assert "1/3 ›" in first and 'data-previous="0"' in first and 'data-next-gig="2"' in first
    middle = local.get("/partials/kiosk?id=2").text
    assert "2/3 ›" in middle and 'data-previous="3"' in middle and 'data-next-gig="1"' in middle
    last = local.get("/partials/kiosk?id=1").text
    assert "3/3<" in last and 'data-next-gig="0"' in last
    db.update(1, status="skipped")
    assert "2/2<" in local.get("/partials/kiosk?id=1&i=2").text  # gone, so the nearest one
    assert "FIT" in local.get("/partials/kiosk?id=999&i=-5").text


@pytest.mark.parametrize("score, name", [(None, "Common"), (0, "Common"), (59, "Common"), (60, "Uncommon"),
                                         (75, "Rare"), (85, "Epic"), (90, "Legendary"), (98, "Legendary"),
                                         (99, "Exotic"), (100, "Exotic")])
def test_rarity(score, name):
    assert rarity(score) == name


def test_drop_shows_the_best_new_gig(local):
    assert local.get("/kiosk/drop?after=0").status_code == 204
    for i, score in enumerate((99, 70, 88), start=1):
        fit(reddit(i), score=score, title=f"<i>Gig {i}</i>")
    html = local.get("/kiosk/drop?after=1").text
    assert "r-epic" in html and 'data-drop="3"' in html and "+1 MORE" in html and "<i>Gig" not in html
    assert html.count('class="on"') == 4
    assert "r-exotic" in local.get("/kiosk/drop?after=0").text
    assert local.get("/kiosk/drop?after=3").status_code == 204


def test_sound_setting_and_quiet_hours(local, monkeypatch, cfg):
    fit(reddit(1), score=99)
    assert 'data-sound="0"' in local.get("/partials/kiosk").text
    cfg.dashboard.sound = True
    config.save(cfg)
    assert 'data-sound="1"' in local.get("/partials/kiosk").text
    for quiet in (True, False):
        monkeypatch.setattr(notify, "is_quiet", lambda cfg: quiet)
        assert f'data-tier="6" data-quiet="{int(quiet)}"' in local.get("/kiosk/drop").text


def test_kiosk_menu_qr_has_no_pin(local, monkeypatch, cfg):
    monkeypatch.setenv("DASHBOARD_PIN", "987654")
    cfg.dashboard.public_url = "http://pi.test:8080/"
    config.save(cfg)
    made = []
    real = main.segno.make
    monkeypatch.setattr(main.segno, "make", lambda text, **kw: (made.append(text), real(text, **kw))[1])
    html = local.get("/kiosk/menu").text
    assert made == ["http://pi.test:8080/"] and "987654" not in html and "<svg" in html
    assert "REDDIT FED NEVER" in html
    db.source_ok("feeder", int(time.time()) - 300)
    assert "REDDIT FED 5M AGO" in local.get("/kiosk/menu").text


# Actions

def test_send_to_phone_is_not_a_contact(local, monkeypatch, cfg):
    fit(reddit(1))
    monkeypatch.setattr(notify, "post", lambda payload, *a, **k: ("stop", "webhook is missing or was deleted", {}))
    r = local.post("/gigs/1/send")
    assert "NOT SENT" in events(r)["toast"] and "refresh" not in events(r)
    assert db.gig(1)["delivered_at"] is None
    monkeypatch.setattr(notify, "post", lambda payload, *a, **k: ("sent", "", {"channel_id": "t1"}))
    assert events(local.post("/gigs/1/send"))["refresh"] is True
    gig = db.gig(1)
    assert gig["status"] == "new" and gig["delivered_at"] and gig["sent_at"] is None
    assert db.stats(cfg)["sent"] == 0 and "ON PHONE" in local.get("/kiosk").text
    local.post("/gigs/1/contacted")
    assert db.stats(cfg)["sent"] == 1


def test_open_skip_and_reply(local):
    fit(reddit(1))
    fit(reddit(2))
    local.post("/gigs/1/opened")
    assert db.gig(1)["status"] == "new" and db.gig(1)["delivered_at"]
    assert events(local.post("/gigs/1/contacted"))["toast"] == "CLIENT CONTACTED"
    assert "GOT REPLY" in local.get("/?tab=sent").text and "UNDO SENT" in local.get("/?tab=sent").text
    local.post("/gigs/1/stage/replied")
    assert db.gig(1)["status"] == "sent" and db.gig(1)["replied_at"]
    html = local.get("/?tab=replied").text
    assert "UNDO GOT REPLY" in html and "CALL OR QUOTE" in html
    local.post("/gigs/1/stage/replied", data={"on": "false"})
    assert db.gig(1)["replied_at"] is None
    assert local.post("/gigs/1/stage/status").status_code == 404
    local.post("/gigs/2/skip", data={"reason": "LOW PAY"})
    assert db.gig(2)["skip_reason"] == "LOW PAY" and "LOW PAY" in local.get("/skipped").text
    local.post("/gigs/1/skip")  # a sent gig cannot be skipped by a late tap
    assert db.gig(1)["status"] == "sent"
    assert events(local.post("/gigs/2/contacted"))["toast"] == "THIS GIG WAS SKIPPED"
    local.post("/gigs/1/contacted", data={"on": "false"})
    assert db.gig(1)["status"] == "new" and db.gig(1)["sent_at"] is None


def test_funnel_and_unknown_tabs(local):
    fit(reddit(1))
    fit(reddit(2))
    db.mark_sent(1, int(time.time()))
    db.set_stage(1, "won", True, int(time.time()))
    html = local.get("/?tab=funnel").text
    table = re.sub(r"<[^>]+>|\s+", " ", html[html.index("<table"):html.index("</table")])
    assert re.sub(" +", " ", table).strip() == (
        "REDDIT ALL CONTACTED 1 1 GOT REPLY 1 1 CALL OR QUOTE 1 1 WON 1 1 FINISHED 0 0 TESTIMONIAL 0 0")
    assert "UNKNOWN (V1)" not in html
    db.update(2, status="unknown")
    assert "UNKNOWN (V1) 1" in local.get("/").text and "I SENT IT" in local.get("/?tab=unknown").text


def test_slavelabour_card_says_to_comment_first(local):
    fit(reddit(1))
    assert "$bid" not in local.get("/").text
    db.update(1, label="r/slavelabour")
    for path in ("/", "/kiosk"):
        assert "FIRST comment $bid" in local.get(path).text


def test_actions_on_missing_or_hidden_gigs(local):
    db.add(reddit(1), "no keyword", int(time.time()))
    for path in ("send", "opened", "redo", "skip", "contacted", "stage/won", "message"):
        assert local.post(f"/gigs/1/{path}").status_code == 404, path
        assert local.post(f"/gigs/77/{path}").status_code == 404, path


def test_redo_drafts_a_held_bid(local, monkeypatch):
    fit(bid(1), score=60, message=None, discord_status="held")
    assert "Tap REDO to write one" in local.get("/").text and "Tap REDO to write one" in local.get("/kiosk").text
    monkeypatch.setattr(llm, "make_client", lambda: FakeClaude(lambda r: reply("The page broke. I'd fix it.")))
    local.post("/gigs/1/redo")
    assert db.gig(1)["message"].startswith("The page broke. I'd fix it. I can do it for $75") and db.gig(1)["discord_status"] == "held"


def test_redo(local, monkeypatch, cfg):
    fit(reddit(1), message="Old text")
    fake = FakeClaude(lambda request: reply("Brand new text. And more."))
    monkeypatch.setattr(llm, "make_client", lambda: fake)
    assert events(local.post("/gigs/1/redo"))["toast"] == "NEW DRAFT READY"
    assert db.gig(1)["message"].startswith("Brand new text")
    assert "Old text" in fake.requests[0]["messages"][0]["content"]
    cfg.llm.monthly_budget_usd = 0.0
    config.save(cfg)
    assert events(local.post("/gigs/1/redo"))["toast"] == "BUDGET HIT"
    assert db.gig(1)["message"].startswith("Brand new text") and len(fake.requests) == 1


def test_editing_cleans_by_kind(local):
    fit(reddit(1))
    fit(bid(1))
    r = local.post("/gigs/1/message", data={"message": "My own - text"})
    assert db.gig(1)["message"] == "My own, text"
    assert "CLEANED" in events(r)["toast"] and 'id="card-1"' in r.text
    local.post("/gigs/2/message", data={"message": "I can fix it. Is it urgent? Email me at a@b.com."})
    assert db.gig(2)["message"] == "I can fix it. Is it urgent?"
    r = local.post("/gigs/2/message", data={"message": "a@b.com"})
    assert "NOT SAVED" in events(r)["toast"] and db.gig(2)["message"] == "I can fix it. Is it urgent?"


def test_scan_button(local, monkeypatch):
    ran = []
    monkeypatch.setattr(main, "scan_job", lambda: ran.append(1))
    assert events(local.post("/scan"))["toast"] == "SCANNING..."
    with main.scanner.SCAN_LOCK:
        assert events(local.post("/scan"))["toast"] == "ALREADY SCANNING"
        assert "SCANNING" in local.get("/kiosk").text
    html = local.get("/kiosk").text
    assert 'hx-post="/scan"' in html and "sent in: never" in html
    db.source_ok("feeder", int(time.time()) - 300)
    assert "sent in: never" not in local.get("/kiosk").text
    time.sleep(0.05)
    assert ran == [1]


# Schedule

def test_restart_keeps_the_schedule(cfg):
    now = int(time.time())
    db.set_meta("last_scan_at", now - 600)
    main.schedule_scan()
    job = main.scheduler.get_job("scan")
    assert abs(job.trigger.run_date.timestamp() - (now + 1200)) <= 1
    db.set_meta("last_scan_at", now - 99999)
    main.schedule_scan()
    assert main.scheduler.get_jobs()[-1].trigger.run_date.timestamp() == pytest.approx(now + 10, abs=2)


def test_a_crashing_scan_waits_a_full_interval(monkeypatch, cfg):
    monkeypatch.setattr(main.scanner, "run_scan", lambda: 1 / 0)
    main.scan_job()
    assert main.next_scan_at(cfg) >= time.time() + cfg.scan.interval_minutes * 60 - 10


# Settings and paste page

def form_values(html):
    values = dict(re.findall(r'<input name="(\w+)" value="([^"]*)"', html))
    values |= dict(re.findall(r'<textarea name="(\w+)"[^>]*>([^<]*)<', html))
    return values


def test_settings_round_trip(local, cfg):
    form = form_values(local.get("/settings").text)
    assert len(form) == len(main.EDITABLE) - 2  # all but the two checkboxes
    assert local.post("/settings", data=form, follow_redirects=False).headers["location"] == "/settings?saved=1"
    assert config.load() == cfg
    form |= {"queries": "python\n\n  go bot \n", "min_bid_score": "70", "sound": "on", "monthly_budget_usd": "7.5"}
    local.post("/settings", data=form)
    new = config.load()
    assert new.sources.freelancer.queries == ["python", "go bot"]
    assert (new.discord.min_bid_score, new.dashboard.sound, new.llm.monthly_budget_usd) == (70, True, 7.5)


@pytest.mark.parametrize("change, message", [
    ({"intro_price_usd": "0"}, "intro_price_usd"), ({"interval_minutes": "soon"}, "interval_minutes"),
    ({"draft_model": "mystery"}, "no price"), ({"keywords": ""}, "keywords"),
])
def test_bad_settings_change_nothing(local, cfg, change, message):
    form = form_values(local.get("/settings").text) | {"daily_goal": "9"} | change
    html = local.post("/settings", data=form).text
    assert "NOT SAVED" in html and message in html and 'value="9"' in html
    assert config.load() == cfg


def test_settings_never_show_secrets(local, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "DISCORD_WEBHOOK_URL", "DISCORD_STATUS_WEBHOOK_URL", "GIGBOT_PASTE_KEY", "DASHBOARD_PIN"):
        monkeypatch.setenv(name, f"secret-{name}")
    assert "secret-" not in local.get("/settings").text


def paste(**kw):
    return {"url": "https://www.reddit.com/r/forhire/comments/1xyz/a/", "title": "Odd title", "body": "b",
            "author": "ann", "sub": "forhire", "posted_at": ""} | kw


def test_paste_page(local):
    assert local.post("/paste", data=paste(), follow_redirects=False).status_code == 303
    row = db.gig(1)
    assert (row["source"], row["source_id"], row["status"], row["manual"]) == ("reddit", "t3_1xyz", "matched", 1)
    assert "Already have this one" in local.post("/paste", data=paste()).text


def test_paste_share_link_and_other_sites(local):
    share = "https://www.reddit.com/r/forhire/s/AbC123"
    local.post("/paste", data=paste(url=share))
    local.post("/paste", data=paste(url=share.replace("AbC", "ZzZ")))  # same author and title
    assert db.gig(1)["source"] == "paste" and db.gig(1)["kind"] == "dm" and db.gig(2) is None
    local.post("/paste", data=paste(url="https://jobs.example.com/1", author="", sub=""))
    assert (db.gig(2)["kind"], db.gig(2)["label"]) == ("apply", "jobs.example.com")


@pytest.mark.parametrize("change", [{"url": "javascript:alert(1)"}, {"url": "nope"}, {"author": ""}, {"sub": "a b"},
                                    {"title": ""}, {"posted_at": "yesterday"}])
def test_paste_page_errors_keep_the_text(local, change):
    html = local.post("/paste", data=paste(body="my long text", **change)).text
    assert 'role="alert"' in html and "my long text" in html
    assert db.gig(1) is None
