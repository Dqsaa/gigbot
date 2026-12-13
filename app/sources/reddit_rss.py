"""Option a: public RSS. Reddit turned this off in November 2026."""
import calendar
import re

import feedparser

from app.sources import base
from app.text import html_to_text


def parse(xml, sub):
    posts = []
    for entry in feedparser.parse(xml).entries:
        when = entry.get("published_parsed") or entry.get("updated_parsed")
        if not re.fullmatch(r"t3_[a-z0-9]+", entry.get("id", "")) or not when:
            continue
        body = entry.content[0].value if entry.get("content") else entry.get("summary", "")
        posts.append(base.reddit_post(entry.id, sub, entry.get("title", ""), html_to_text(body),
                                      entry.get("author", ""), entry.get("link", ""), calendar.timegm(when)))
    return posts


def fetch(cfg):
    from app.sources.reddit import each_sub

    errors = []
    with base.client(cfg.sources.reddit.user_agent) as http:
        for host in ("www.reddit.com", "old.reddit.com"):
            def one(sub):
                reply = base.request(http, "GET", f"https://{host}/r/{sub}/new/.rss", params={"limit": 25})
                return parse(reply.content, sub)
            try:
                return each_sub(cfg, one)
            except base.SourceError as e:
                errors.append((host.split(".")[0], e))
    blocked = any(isinstance(e, base.SourceBlocked) for _, e in errors)
    raise (base.SourceBlocked if blocked else base.SourceDown)("; ".join(f"{h}: {e}" for h, e in errors))
