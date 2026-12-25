"""Cheap checks that run before any Claude call. Pure functions only."""
import re

TAG_RE = re.compile(r"\[\s*(hiring|task)\s*\]", re.I)


def keyword_re(keywords):
    parts = [re.escape(k[:-1]) + r"\w*" if k.endswith("*") else re.escape(k) for k in map(str.strip, keywords)]
    return re.compile(r"\b(?:" + "|".join(parts) + r")\b", re.I)


def check(post, cfg, now):
    """None keeps the post. Anything else is the reason it was dropped."""
    if post.reject:
        return post.reject
    if now - post.posted_at > cfg.max_age_seconds(post.source):
        return "too old"
    if post.source == "reddit" and not post.partial:
        if post.author.lower() in ("", "[deleted]", "automoderator"):
            return "no author"
        if not TAG_RE.search(post.title):
            return "no tag"
    if not keyword_re(cfg.filters.keywords).search(f"{post.title}\n{post.body}"):
        return "no keyword"
    return None


def bid_bonus(bids, price_type, low, high, cfg):
    """Extra score for few bids and for small fixed price jobs."""
    bonus = 0
    if bids is not None:
        bonus += 10 if bids <= 2 else 5 if bids <= 5 else 0
    if price_type == "fixed" and not (low is None and high is None):
        low, high = low if low is not None else high, high if high is not None else low
        sweet = cfg.sources.freelancer
        if low <= sweet.sweet_max_usd and high >= sweet.sweet_min_usd:
            bonus += 10
    return bonus
