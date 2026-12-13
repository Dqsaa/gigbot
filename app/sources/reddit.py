"""Direct Reddit routes. All are expected to be off: Reddit closed RSS, its API and logged-out
pages to bots. The real Reddit source is POST /api/paste. These stay in case access returns."""
import random

from app.sources import base, reddit_api, reddit_browser, reddit_rss

FETCHERS = {"rss": reddit_rss.fetch, "api": reddit_api.fetch, "browser": reddit_browser.fetch}


def routes(cfg):
    return [(name, FETCHERS[name]) for name in cfg.sources.reddit.chain]


def each_sub(cfg, fetch_one):
    """Reads subs one by one. One bad sub is skipped, but if the first two fail, stop asking."""
    reddit = cfg.sources.reddit
    posts, errors, worked = [], [], False
    for i, sub in enumerate(reddit.subs):
        if i:
            base.sleep(random.uniform(reddit.delay_min_seconds, reddit.delay_max_seconds))
        try:
            posts += fetch_one(sub)
            worked = True
        except base.SourceError as e:
            errors.append(e)
            if not worked and len(errors) == 2:
                break
    if not posts:
        raise errors[0] if errors else base.SourceDown("no posts found")
    return posts
