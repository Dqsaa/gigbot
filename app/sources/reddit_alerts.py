"""Reddit posts found by Google Alerts, read from the alerts' RSS feeds. Only google.com is loaded, never reddit.com."""
import calendar
import logging
import re
from urllib.parse import parse_qs, urlsplit

import feedparser

from app.sources import base
from app.text import html_to_text

log = logging.getLogger("gigbot.reddit_alerts")
SITE_NAME = re.compile(r"^r/\w+ on Reddit:\s*|(?:\s*:\s*r/\w+)?\s*[-–|]\s*Reddit$", re.I)


def unwrap(link):
    """The page a Google redirect link leads to. Any other link comes back as it is."""
    parts = urlsplit(link)
    if parts.hostname in ("google.com", "www.google.com") and parts.path == "/url":
        query = parse_qs(parts.query)
        return (query.get("url") or query.get("q") or [""])[0]
    return link


def parse(xml):
    feed = feedparser.parse(xml)
    if not feed.version:
        raise base.SourceDown("reply was not a feed")
    posts = []
    for entry in feed.entries:
        when = entry.get("published_parsed") or entry.get("updated_parsed")
        try:
            link = unwrap(entry.get("link", ""))
            post_id, sub = base.reddit_id(link), re.match(r"/r/(\w+)/comments/", urlsplit(link).path)
        except ValueError:  # a broken link
            continue
        if not post_id or not sub or not when:
            continue
        url = f"https://www.reddit.com/r/{sub[1]}/comments/{post_id.removeprefix('t3_')}/"
        posts.append(base.reddit_post(post_id, sub[1], SITE_NAME.sub("", html_to_text(entry.get("title"))),
                                      html_to_text(entry.get("summary")), "", url, calendar.timegm(when),
                                      partial=True))
    return posts


def fetch(cfg):
    feeds, posts, errors = cfg.sources.reddit_alerts.feeds, [], []
    if not feeds:
        raise base.SourceUnconfigured("no feeds in config.toml")
    with base.client(cfg.sources.reddit.user_agent) as http:
        for i, url in enumerate(feeds, 1):
            try:
                posts += parse(base.request(http, "GET", url).content)
            except base.SourceError as e:
                log.warning("feed %d: %s", i, e)  # not the link, which is private
                errors.append(e)
    if len(errors) == len(feeds):
        raise errors[0]
    return posts


def routes(cfg):
    return [("reddit_alerts", fetch)]
