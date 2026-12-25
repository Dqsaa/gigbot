import json
from datetime import datetime

import httpx
import pytest

from app import db, notify
from tests.helpers import bid, fit, reddit

DM_TAG, BID_TAG, TOP_TAG = "111111111111111111", "222222222222222222", "333333333333333333"


@pytest.fixture
def discord(monkeypatch):
    """A fake Discord. box.sent holds (webhook, thread, payload). Set .replies to script answers."""
    class Discord:
        pass
    box = Discord()
    box.replies, box.sent, box.waits, box.quiet = [], [], [], False

    def handler(request):
        assert request.url.params["wait"] == "true"
        thread = request.url.params.get("thread_id")
        box.sent.append((request.url.path.split("/")[-1], thread, json.loads(request.content)))
        new = f"thread{len(box.sent)}"
        return box.replies.pop(0) if box.replies else httpx.Response(200, json={"id": "1", "channel_id": thread or new})
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/api/webhooks/1/forum")
    monkeypatch.setenv("DISCORD_STATUS_WEBHOOK_URL", "https://discord.test/api/webhooks/2/status")
    monkeypatch.setattr(notify, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(notify, "sleep", box.waits.append)
    monkeypatch.setattr(notify, "is_quiet", lambda cfg, now=None: box.quiet)
    box.posts = lambda: [p["thread_name"] for hook, _, p in box.sent if "thread_name" in p]
    box.status = lambda: [p["content"] for hook, _, p in box.sent if hook == "status"]
    return box


def lines(gig, cfg):
    return notify.build_post(gig, cfg)["embeds"][0]["description"].split("\n")


# Payloads

def test_dm_post_is_three_lines(cfg):
    gig = fit(reddit(1, author="some_user"), score=92)
    assert lines(gig, cfg) == [
        r"FIT 92 · r/forhire · $70 · u/some\_user", "Good fit.",
        r"[Open post](https://www.reddit.com/r/forhire/comments/a1/x/) · "
        r"[Message u/some\_user](https://www.reddit.com/user/some_user/)"]
    p = notify.build_post(gig, cfg)
    assert p["thread_name"] == "[Hiring] Python scraper" and p["allowed_mentions"] == {"parse": []}
    assert list(p["embeds"][0]) == ["color", "description"] and not {"content", "flags"} & set(p)


def test_bid_and_apply_posts(cfg):
    assert lines(fit(bid(1)), cfg) == ["FIT 85 · Freelancer · 4 BIDS · $70", "Good fit.",
                                       "[Open project](https://www.freelancer.com/projects/p1)"]
    post = bid(2)
    post.kind = "apply"
    assert lines(fit(post, message=None), cfg)[2].startswith("[Apply here](")
    assert "No draft yet" in lines(fit(bid(3), message=None), cfg)[3]


def test_slavelabour_shows_the_bid_comment_step(cfg):
    gig = fit(reddit(1))
    assert "$bid" not in "".join(lines(gig, cfg))
    assert any("comment $bid" in line for line in lines(gig | {"label": "r/slavelabour"}, cfg))


def test_tags(cfg):
    assert notify.build_post(fit(reddit(1), score=95), cfg)["applied_tags"] == []
    cfg.discord.tags.reddit_dm, cfg.discord.tags.freelancer_bid = DM_TAG, BID_TAG
    cfg.discord.tags.fit_90_plus = TOP_TAG
    assert notify.build_post(db.gig(1), cfg)["applied_tags"] == [DM_TAG, TOP_TAG]
    assert notify.build_post(fit(bid(1), score=89), cfg)["applied_tags"] == [BID_TAG]


def test_message_is_the_exact_text(cfg):
    gig = fit(reddit(1), message="Use `this`, not *that*.\nText me at x")
    assert notify.build_message(gig)["content"] == gig["message"]
    assert len(notify.build_message(gig | {"message": "m" * 5000})["content"]) < 2000


def test_limits_and_untrusted_text(cfg):
    gig = fit(reddit(1, title="@everyone " + "t" * 400, author="x](https://evil.test) [y"), score=95)
    gig["reason"] = "r" * 5000
    p = notify.build_post(gig, cfg)
    text = p["embeds"][0]["description"]
    assert len(p["thread_name"]) == 100 and len(text) < 4096
    assert "](https://evil.test)" not in text.replace(r"\](", "")
    assert p["allowed_mentions"] == {"parse": []}
    cfg.discord.here_for_90_plus = True
    assert notify.build_post(gig, cfg)["content"] == "@here"
    assert "@here" not in notify.build_message(gig)["content"]  # so it is never copied


# Quiet hours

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
    assert discord.posts() == ["Python bid"] and all(p["flags"] == 4096 for _, _, p in discord.sent)
    discord.quiet = False
    notify.flush(cfg)
    assert discord.posts()[1:] == ["[Hiring] Python scraper"] and "flags" not in discord.sent[2][2]
    notify.flush(cfg)
    assert len(discord.sent) == 4


# Delivery

def test_each_gig_gets_a_post_then_the_message_alone(cfg, discord):
    gig = fit(reddit(1))
    assert notify.send_gig(gig, cfg) == ("sent", "")
    (hook, no_thread, first), (_, thread, second) = discord.sent
    assert hook == "forum" and no_thread is None and "thread_name" in first
    assert thread == "thread1" and second["content"] == gig["message"] and "embeds" not in second
    assert second["flags"] == 4096  # one buzz per gig
    assert db.gig(1)["discord_thread"] == "thread1" and db.gig(1)["discord_status"] == "sent"


def test_sending_again_adds_the_new_text_to_the_same_post(cfg, discord):
    notify.send_gig(fit(reddit(1)), cfg)
    db.update(1, message="New draft.")
    notify.send_gig(db.gig(1), cfg)
    _, thread, payload = discord.sent[2]
    assert len(discord.sent) == 3 and thread == "thread1" and payload["content"] == "New draft."
    assert "flags" not in payload


def test_apply_gigs_have_no_second_message(cfg, discord):
    post = bid(1)
    post.kind = "apply"
    gig = fit(post, message=None)
    notify.send_gig(gig, cfg)
    assert len(discord.sent) == 1
    notify.send_gig(gig, cfg)
    assert discord.sent[1][1] == "thread1" and "thread_name" not in discord.sent[1][2]


def test_retry_after_half_a_delivery_does_not_open_a_second_post(cfg, discord):
    fit(reddit(1), discord_status="pending")
    discord.replies = [httpx.Response(200, json={"channel_id": "t9"}), httpx.Response(500)]
    notify.flush(cfg)
    assert db.gig(1)["discord_status"] == "pending"
    notify.flush(cfg)
    assert len(discord.posts()) == 1 and discord.sent[-1][1] == "t9"
    assert db.gig(1)["discord_status"] == "sent"


def test_deleted_post_is_opened_again(cfg, discord):
    fit(reddit(1), discord_thread="gone1")
    discord.replies = [httpx.Response(404, json={"code": 10003})]
    assert notify.send_gig(db.gig(1), cfg) == ("sent", "")
    assert db.gig(1)["discord_thread"] == "thread2" and len(discord.posts()) == 1


@pytest.mark.parametrize("answer", [httpx.Response(404, json={"code": 10087}), httpx.Response(400, json={"code": 50035})])
def test_wrong_tag_id_still_posts_the_gig(cfg, discord, answer):
    cfg.discord.tags.reddit_dm = DM_TAG
    discord.replies = [answer]
    assert notify.send_gig(fit(reddit(1)), cfg) == ("sent", "")
    assert [p.get("applied_tags") for _, _, p in discord.sent] == [[DM_TAG], [], None]


@pytest.mark.parametrize("code, hint", [(220003, "Forum channel"), (40067, "requires a tag")])
def test_setup_mistakes_keep_gigs_waiting(cfg, discord, code, hint):
    fit(reddit(1), discord_status="pending")
    discord.replies = [httpx.Response(400, json={"code": code})]
    notify.flush(cfg)
    assert db.gig(1)["discord_status"] == "pending" and hint in db.get_meta("discord_error")
    assert hint in discord.status()[0]


def test_rate_limit_then_success(cfg, discord):
    discord.replies = [httpx.Response(429, json={"retry_after": 1.5})]
    assert notify.send_gig(fit(reddit(1)), cfg) == ("sent", "")
    assert discord.waits == [1.5]
    discord.replies = [httpx.Response(429, json={"retry_after": 900})]
    assert notify.send_gig(db.gig(1), cfg)[0] == "stop"


def test_dead_webhook_keeps_everything_pending_and_alerts_once(cfg, discord):
    for i in range(3):
        fit(reddit(i), discord_status="pending")
    for _ in range(2):
        discord.replies = [httpx.Response(404, json={"code": 10015})]
        notify.flush(cfg)
    assert len(db.pending_discord()) == 3 and "webhook" in db.get_meta("discord_error")
    assert len(discord.status()) == 1
    notify.flush(cfg)
    assert db.pending_discord() == [] and db.get_meta("discord_error") == ""


def test_one_refused_message_does_not_block_the_rest(cfg, discord):
    fit(reddit(1), discord_status="pending")
    fit(reddit(2), discord_status="pending")
    discord.replies = [httpx.Response(400, text="bad embed")]
    notify.flush(cfg)
    assert [db.gig(i)["discord_status"] for i in (1, 2)] == ["failed", "sent"]


def test_online_goes_to_the_status_channel(cfg, discord):
    notify.online(cfg)
    assert [hook for hook, _, _ in discord.sent] == ["status"]
    discord.quiet = True
    notify.online(cfg)
    assert len(discord.sent) == 1


def test_unsent_alert_is_tried_again(cfg, discord):
    discord.replies = [httpx.Response(500)]
    notify.alert(cfg, "x", "Broken")
    notify.alert(cfg, "x", "Broken")
    notify.alert(cfg, "x", "Broken, other words")
    assert discord.status() == ["Broken", "Broken"]
    notify.alert(cfg, "x", "")
    notify.alert(cfg, "x", "Broken again")
    assert discord.status()[-1] == "Broken again"


def test_network_errors_never_show_the_webhook(cfg, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/api/webhooks/1/secret")

    def handler(request):
        raise httpx.ConnectError(f"failed {request.url}")
    monkeypatch.setattr(notify, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    assert notify.post({}) == ("stop", "ConnectError", {})


def test_samples_send(cfg, discord):
    assert [notify._deliver(g, cfg, False)[0] for g in notify.samples()] == ["sent"] * 3
    assert len(discord.posts()) == 3 and len(discord.sent) == 5
