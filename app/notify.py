"""Discord webhook: payloads, the quiet hours queue and sending."""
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
from app.kinds import KINDS

log = logging.getLogger("gigbot.notify")
LOCK = threading.Lock()  # two flushes at once would send twice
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
    return re.sub(r"([\\*_~`|\[\]()<>])", r"\\\1", value or "")


def _link(label, url):
    return f"[{label}]({url.replace('(', '%28').replace(')', '%29')})"


def build_payload(gig, cfg, silent=False):
    """The message goes in content as plain text, because phones cannot copy text out of an embed."""
    kind, author = KINDS[gig["kind"]], _plain(gig.get("author"))
    origin = " · ".join([gig["label"] or gig["source"], *json.loads(gig["tags"] or "[]")])
    fields = [{"name": "FIT", "value": str(gig["score"] or 0), "inline": True},
              {"name": "FROM", "value": _cut(origin, 200), "inline": True},
              {"name": "PAY", "value": _cut(gig["pay"] or "PAY ?", 100), "inline": True}]
    if kind.prompt and gig["reason"]:
        fields.append({"name": "WHY", "value": _cut(gig["reason"], 500)})
    links = [_link(kind.link_label.replace("{author}", author), gig["action_url"])]
    if kind.to_person:
        fields.append({"name": "TO", "value": _cut(f"u/{author}", 200)})
        links.insert(0, _link("Open post", gig["url"]))
    fields.append({"name": "SEND IT" if kind.prompt else "APPLY", "value": "\n".join(links)})
    payload = {"username": "GIGBOT", "allowed_mentions": {"parse": []},
               "embeds": [{"title": _cut(gig["title"], 256) or "Untitled", "url": gig["url"], "color": kind.color,
                           "fields": fields}]}
    if not kind.prompt:
        payload["embeds"][0]["description"] = _cut(gig["reason"] or "No details.", 1000)
    elif gig["message"]:
        payload["content"] = _cut(gig["message"], 1900)
    else:
        payload["embeds"][0]["description"] = "No draft yet. Open the dashboard and tap REDO."
    if silent:
        payload["flags"] = SILENT
    elif cfg.discord.here_for_90_plus and (gig["score"] or 0) >= 90:
        payload.update(content=f"@here\n{payload.get('content', '')}".strip(), allowed_mentions={"parse": ["everyone"]})
    return payload


def post(payload):
    """Returns (result, detail). result: sent, failed (bad message) or stop (try later)."""
    url = config.secret("DISCORD_WEBHOOK_URL")
    if not url:
        return "stop", "no DISCORD_WEBHOOK_URL"
    for _ in range(4):
        try:
            with client() as http:
                reply = http.post(url, params={"wait": "true"}, json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            return "stop", type(e).__name__  # never str(e), which can contain the webhook
        if reply.is_success:
            return "sent", ""
        if reply.status_code == 400:
            log.error("Discord refused a message: %s", reply.text[:300])
            return "failed", "Discord refused the message"
        if reply.status_code in (401, 403, 404):
            return "stop", "webhook is missing or was deleted"
        if reply.status_code != 429:
            return "stop", f"Discord error {reply.status_code}"
        try:
            wait = float(reply.json()["retry_after"])
        except (ValueError, KeyError, TypeError):
            wait = 5.0
        if wait > 60:
            break
        sleep(wait)
    return "stop", "rate limited"


def send_gig(gig, cfg, silent=False):
    result, detail = post(build_payload(gig, cfg, silent))
    db.set_meta("discord_error", detail if result == "stop" else "")
    if result != "stop":
        db.update(gig["id"], discord_status=result)
    return result, detail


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
    if config.secret("DISCORD_WEBHOOK_URL") and not is_quiet(cfg):
        post({"username": "GIGBOT", "content": "GIGBOT online. Watching Freelancer and the Reddit feeder."})


def samples():
    common = {"source": "sample", "tags": "[]", "score": 92, "url": "https://www.reddit.com/r/forhire/"}
    return [
        common | {"kind": "dm", "label": "r/forhire", "title": "[Hiring] Sample DM gig", "pay": "$70",
                  "reason": "Clear scraping task with fair pay.",
                  "message": "Hey, this is a sample DM.\nText me at 000 000 0000",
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
    print("online", post({"username": "GIGBOT", "content": "GIGBOT online."}))
    for gig in samples():
        print(gig["kind"], post(build_payload(gig, cfg)))


if __name__ == "__main__":
    main()
