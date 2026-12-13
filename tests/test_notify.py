import json
from datetime import datetime

import httpx
import pytest

from app import db, notify
from tests.helpers import bid, fit, reddit


@pytest.fixture
def discord(monkeypatch):
    """Records every message. Set .replies to script responses, .quiet for night."""
    class Discord:
        replies, sent, waits, quiet = [], [], [], False
    box = Discord()
    box.replies, box.sent, box.waits = [], [], []

    def handler(request):
        assert request.url.params["wait"] == "true"
        box.sent.append(json.loads(request.content))
        return box.replies.pop(0) if box.replies else httpx.Response(200, json={"id": "1"})
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/api/webhooks/1/secret")
    monkeypatch.setattr(notify, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(notify, "sleep", box.waits.append)
    monkeypatch.setattr(notify, "is_quiet", lambda cfg, now=None: box.quiet)
    return box


def titles(box):
    return [m["embeds"][0]["title"] for m in box.sent]


def test_dm_payload(cfg):
    gig = fit(reddit(1, author="some_user"), message="Use `this`.\nText me at x")
    p = notify.build_payload(gig, cfg)
    e = p["embeds"][0]
    assert p["content"] == "Use `this`.\nText me at x" and "description" not in e
    assert {f["name"]: f["value"] for f in e["fields"]} == {
        "FIT": "85", "FROM": "r/forhire", "PAY": "$70", "WHY": "Good fit.",
        "TO": "u/some\\_user",
        "SEND IT": "[Open post](https://www.reddit.com/r/forhire/comments/a1/x/)\n"
                   "[Message u/some\\_user](https://www.reddit.com/user/some_user/)"}
    assert p["allowed_mentions"] == {"parse": []} and "flags" not in p


def test_author_cannot_add_a_link(cfg):
    p = notify.build_payload(fit(reddit(1, author="x](https://evil.test) [y")), cfg)
    value = p["embeds"][0]["fields"][-1]["value"]
    assert "](https://evil.test)" not in value.replace("\\]", "") and "/user/x%5D%28https" in value


def test_bid_and_apply_payloads(cfg):
    b = notify.build_payload(fit(bid(1)), cfg, silent=True)
    fields = {f["name"]: f["value"] for f in b["embeds"][0]["fields"]}
    assert fields["FROM"] == "Freelancer · 4 BIDS" and fields["SEND IT"].startswith("[Open project]")
    assert b["flags"] == 4096
    post = bid(2)
    post.kind = "apply"
    a = notify.build_payload(fit(post, message=None), cfg)["embeds"][0]
    assert a["description"] == "Good fit." and a["fields"][-1]["name"] == "APPLY"


def test_size_limits_and_mentions(cfg):
    gig = fit(reddit(1, title="@everyone " + "t" * 400), score=95, message="m" * 9000)
    gig["reason"] = "r" * 5000
    p = notify.build_payload(gig, cfg)
    e = p["embeds"][0]
    assert len(e["title"]) == 256 and len(p["content"]) < 2000
    assert all(len(f["value"]) <= 1024 for f in e["fields"])
    assert len(e["title"]) + sum(len(f["name"] + f["value"]) for f in e["fields"]) <= 6000
    assert p["allowed_mentions"] == {"parse": []}
    cfg.discord.here_for_90_plus = True
    here = notify.build_payload(gig, cfg)["content"]
    assert here.startswith("@here\nmmm") and len(here) < 2000


def test_no_draft_text(cfg):
    assert "No draft" in notify.build_payload(fit(reddit(1), message=None), cfg)["embeds"][0]["description"]


@pytest.mark.parametrize("hour, quiet", [(22, False), (23, True), (3, True), (7, True), (8, False), (12, False)])
def test_quiet_hours_cross_midnight(cfg, hour, quiet):
    assert notify.is_quiet(cfg, datetime(2026, 12, 13, hour, tzinfo=cfg.tz).timestamp()) is quiet


def test_quiet_hours_same_day_and_off(cfg):
    cfg.discord.quiet_start, cfg.discord.quiet_end = "01:00", "05:00"
    at = lambda h: notify.is_quiet(cfg, datetime(2026, 12, 13, h, tzinfo=cfg.tz).timestamp())  # noqa: E731
    assert at(3) and not at(6) and not at(0)
    cfg.discord.quiet_end = "01:00"
    assert not at(1) and not at(3)


def test_night_sends_bids_silently_and_holds_dms(cfg, discord):
    fit(reddit(1), discord_status="pending")
    fit(bid(1), discord_status="pending")
    discord.quiet = True
    notify.flush(cfg)
    assert titles(discord) == ["Python bid"] and discord.sent[0]["flags"] == 4096
    discord.quiet = False
    notify.flush(cfg)
    assert titles(discord)[1:] == ["[Hiring] Python scraper"] and "flags" not in discord.sent[1]
    notify.flush(cfg)
    assert len(discord.sent) == 2


def test_rate_limit_then_success(cfg, discord):
    discord.replies = [httpx.Response(429, json={"retry_after": 1.5})]
    assert notify.send_gig(fit(reddit(1)), cfg) == ("sent", "")
    assert discord.waits == [1.5] and db.gig(1)["discord_status"] == "sent"
    discord.replies = [httpx.Response(429, json={"retry_after": 900})]
    assert notify.send_gig(db.gig(1), cfg)[0] == "stop"


def test_dead_webhook_keeps_everything_pending(cfg, discord):
    for i in range(3):
        fit(reddit(i), discord_status="pending")
    discord.replies = [httpx.Response(404)]
    notify.flush(cfg)
    assert len(discord.sent) == 1 and len(db.pending_discord()) == 3
    assert "webhook" in db.get_meta("discord_error")
    notify.flush(cfg)
    assert db.pending_discord() == [] and db.get_meta("discord_error") == ""


def test_one_refused_message_does_not_block_the_rest(cfg, discord):
    fit(reddit(1), discord_status="pending")
    fit(reddit(2), discord_status="pending")
    discord.replies = [httpx.Response(400, text="bad embed")]
    notify.flush(cfg)
    assert [db.gig(i)["discord_status"] for i in (1, 2)] == ["failed", "sent"]


def test_network_errors_never_show_the_webhook(cfg, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/api/webhooks/1/secret")

    def handler(request):
        raise httpx.ConnectError(f"failed {request.url}")
    monkeypatch.setattr(notify, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    assert notify.post({}) == ("stop", "ConnectError")


def test_samples_build(cfg):
    assert len([notify.build_payload(g, cfg) for g in notify.samples()]) == 3
