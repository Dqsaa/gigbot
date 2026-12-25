"""Discord: one forum post per gig, the quiet hours queue and a status channel."""
import json
import logging
import re
import sys
import threading
import time
from datetime import datetime

import httpx

from app import config, db
from app.config import parse_hhmm
from app.kinds import KINDS, first_step

log = logging.getLogger("gigbot.notify")
LOCK = threading.RLock()  # two senders at once would open two posts for one gig
SILENT = 4096  # Discord's SUPPRESS_NOTIFICATIONS flag
BATCH = 10


def sleep(seconds):
    time.sleep(seconds)


def client():
    return httpx.Client(timeout=20)


def is_quiet(cfg, now=None):
    start, end = parse_hhmm(cfg.discord.quiet_start), parse_hhmm(cfg.discord.quiet_end)
    clock = datetime.fromtimestamp(now or time.time(), cfg.tz).time()
    return start <= clock < end if start <= end else clock >= start or clock < end


def _cut(value, limit):
    value = str(value or "").strip()
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _plain(value):
    """Escapes Discord formatting, so a name like a_b_c shows as typed and cannot add a link."""
    return re.sub(r"([\\*_~`|\[\]<>])", r"\\\1", " ".join(str(value or "").split()))


def _link(label, url):
    return f"[{label}]({url.replace('(', '%28').replace(')', '%29')})"


def build_post(gig, cfg, silent=False):
    """The first message of a gig's own forum post: a three line embed."""
    kind, author = KINDS[gig["kind"]], _plain(gig.get("author"))
    facts = [f"FIT {gig['score'] or 0}", _plain(gig["label"] or gig["source"]),
             *map(_plain, json.loads(gig["tags"] or "[]")), _plain(gig["pay"] or "PAY ?")]
    links = [_link(kind.link_label.replace("{author}", author), gig["action_url"])]
    if kind.to_person and not author:  # Google Alerts does not say who posted
        links = [_link("Open post", gig["url"])]
    elif kind.to_person:
        facts.append(f"u/{author}")
        links.insert(0, _link("Open post", gig["url"]))
    lines = [_cut(" · ".join(facts), 500), _cut(_plain(gig["reason"]), 600), " · ".join(links),
             first_step(gig)]
    if kind.prompt and not gig["message"]:
        lines.append("No draft yet. Open the dashboard and tap REDO.")
    tags = cfg.discord.tags
    top = (gig["score"] or 0) >= 90
    payload = {"username": "GIGBOT", "allowed_mentions": {"parse": []},
               "thread_name": _cut(" ".join((gig["title"] or "").split()), 100) or "Untitled",
               "applied_tags": [t for t in (getattr(tags, kind.tag, ""), tags.fit_90_plus if top else "") if t],
               "embeds": [{"color": kind.color, "description": "\n".join(filter(None, lines))}]}
    if silent:
        payload["flags"] = SILENT
    elif cfg.discord.here_for_90_plus and top:
        payload.update(content="@here", allowed_mentions={"parse": ["everyone"]})
    return payload


def build_message(gig, silent=False):
    """The DM or bid alone as plain text, so Copy Text on a phone grabs exactly that."""
    return {"username": "GIGBOT", "allowed_mentions": {"parse": []}, "content": _cut(gig["message"], 1900)} | (
        {"flags": SILENT} if silent else {})


def post(payload, thread=None, webhook="DISCORD_WEBHOOK_URL"):
    """Returns (result, detail, reply). result: sent, failed (bad message), gone (no such forum post)
    or stop (try later)."""
    url = config.secret(webhook)
    if not url:
        return "stop", f"no {webhook}", {}
    for _ in range(4):
        try:
            with client() as http:
                reply = http.post(url, params={"wait": "true"} | ({"thread_id": thread} if thread else {}),
                                  json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            return "stop", type(e).__name__, {}  # never str(e), which can contain the webhook
        try:
            data = reply.json()
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        code = data.get("code")
        if reply.is_success:
            return "sent", "", data
        if code == 220003:
            return "stop", f"{webhook} must be a webhook of a Forum channel", {}
        if code == 40067:
            return "stop", "the forum requires a tag, so fill in [discord.tags] in config.toml", {}
        if reply.status_code == 400 or code == 10087:  # 10087 is an unknown tag
            log.error("Discord refused a message: %s", reply.text[:300])
            return "failed", "Discord refused the message", {}
        if reply.status_code == 404 and thread and code != 10015:  # 10015 is an unknown webhook
            return "gone", "the forum post was deleted", {}
        if reply.status_code in (401, 403, 404):
            return "stop", "webhook is missing or was deleted", {}
        if reply.status_code != 429:
            return "stop", f"Discord error {reply.status_code}", {}
        try:
            wait = float(data["retry_after"])
        except (ValueError, KeyError, TypeError):
            wait = 5.0
        if wait > 60:
            break
        sleep(wait)
    return "stop", "rate limited", {}


def _open_post(gig, cfg, silent):
    payload = build_post(gig, cfg, silent)
    result = post(payload)
    if result[0] == "failed" and payload["applied_tags"]:  # a wrong tag id must not hide a gig
        log.warning("posting without tags, check [discord.tags] in config.toml")
        result = post(payload | {"applied_tags": []})
    return result


def _deliver(gig, cfg, silent):
    """Opens the gig's forum post, then adds the message. A gig that has a post only gets the message."""
    thread, opened = gig.get("discord_thread"), False
    if not thread:
        result, detail, reply = _open_post(gig, cfg, silent)
        if result != "sent":
            return result, detail
        thread, opened = reply.get("channel_id"), True
        if gig.get("id"):
            db.update(gig["id"], discord_thread=thread)  # saved first, so a retry cannot open a second post
    if gig["message"]:
        # One buzz per gig: the post already made a sound.
        return post(build_message(gig, silent or opened), thread)[:2]
    if opened:
        return "sent", ""
    again = build_post(gig, cfg, silent)
    del again["thread_name"], again["applied_tags"]
    return post(again, thread)[:2]


def send_gig(gig, cfg, silent=False):
    with LOCK:
        gig = db.gig(gig["id"]) or gig  # another thread may have just opened its post
        result, detail = _deliver(gig, cfg, silent)
        if result == "gone":
            db.update(gig["id"], discord_thread=None)
            result, detail = _deliver(gig | {"discord_thread": None}, cfg, silent)
        db.set_meta("discord_error", detail if result == "stop" else "")
        if result != "stop":
            db.update(gig["id"], discord_status=result)
    alert(cfg, "forum", f"Cannot post gigs: {detail}" if result == "stop" else "")
    return result, detail


def alert(cfg, key, text):
    """Tells the status channel once when a problem starts. An empty text means it is over."""
    key = f"alert {key}"
    if bool(text) == bool(db.get_meta(key)):  # not the exact text, which can hold a new request id each time
        return
    if not text or status(text, silent=is_quiet(cfg)):
        db.set_meta(key, text)


def status(text, silent=False):
    """Status and errors go to their own channel, so the forum only has gigs."""
    payload = {"username": "GIGBOT", "allowed_mentions": {"parse": []}, "content": _cut(text, 1900)}
    return post(payload | ({"flags": SILENT} if silent else {}), webhook="DISCORD_STATUS_WEBHOOK_URL")[0] == "sent"


def flush(cfg):
    """Sends what is waiting. At night only kinds marked silent_at_night go out, without a sound."""
    with LOCK:
        quiet = is_quiet(cfg)
        waiting = [g for g in db.pending_discord() if not quiet or KINDS[g["kind"]].silent_at_night]
        for i, gig in enumerate(waiting[:BATCH]):
            if i:
                sleep(1)
            result, detail = send_gig(gig, cfg, silent=quiet)
            if result == "stop":
                log.warning("Discord: %s", detail)
                return


def online(cfg):
    if not is_quiet(cfg):
        status("GIGBOT online.")


def samples():
    common = {"source": "sample", "tags": "[]", "score": 92, "url": "https://www.reddit.com/r/forhire/"}
    return [
        common | {"kind": "dm", "label": "r/forhire", "title": "[Hiring] Sample DM gig", "pay": "$70",
                  "reason": "Clear scraping task with fair pay.",
                  "message": "Hey, this is a sample DM.\nWant me to send a quick sample?",
                  "author": "spez", "action_url": "https://www.reddit.com/user/spez/"},
        common | {"kind": "bid", "label": "Freelancer", "tags": '["4 BIDS"]', "title": "Sample bid gig",
                  "pay": "$30 to $150", "reason": "Small fix with a clear goal.",
                  "message": "This is a sample bid. Does it copy well?",
                  "action_url": "https://www.freelancer.com/"},
        common | {"kind": "apply", "label": "Sample", "title": "Sample apply gig", "pay": "$20/HR",
                  "reason": "Part time data work.", "message": None, "action_url": "https://example.com/"},
    ]


def main():
    if "--test" not in sys.argv:
        sys.exit("Usage: python -m app.notify --test")
    cfg = config.load()
    print("status", "sent" if status("GIGBOT online.") else "NOT sent, check DISCORD_STATUS_WEBHOOK_URL")
    for gig in samples():
        print(gig["kind"], *_deliver(gig, cfg, silent=False))


if __name__ == "__main__":
    main()
