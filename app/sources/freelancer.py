"""Freelancer.com public project search. No key needed. Read only."""
import time

from app import filters
from app.sources import base

URL = "https://www.freelancer.com/api/projects/0.1/projects/active/"


def _usd(value, rate):
    return None if value is None else float(value) * rate


def _pay(kind, low, high):
    unit = "/hr" if kind == "hourly" else " fixed"
    if low is None and high is None:
        return ""
    if low is None or high is None or round(low) == round(high):
        return f"${round(high if low is None else low):,}{'+' if high is None else ''}{unit}"
    return f"${round(low):,} to ${round(high):,}{unit}"


def to_post(p, cfg):
    settings = cfg.sources.freelancer
    budget = p.get("budget") or {}
    rate = float((p.get("currency") or {}).get("exchange_rate") or 0)
    low, high = (_usd(budget.get(k), rate) if rate else None for k in ("minimum", "maximum"))
    bids = (p.get("bid_stats") or {}).get("bid_count")
    reject = None
    if bids is not None and bids > settings.max_bids:
        reject = "too many bids"
    elif p.get("type") == "hourly" and high is not None and high < cfg.filters.min_hourly_usd:
        reject = "low pay"
    url = "https://www.freelancer.com/projects/" + p["seo_url"]
    return base.Post(
        source="freelancer", source_id=str(p["id"]), kind="bid", label="Freelancer", title=p["title"].strip(),
        body=p.get("description") or p.get("preview_description") or "", author="", url=url, action_url=url,
        posted_at=int(p["time_submitted"]), source_pay=_pay(p.get("type"), low, high),
        tags=[] if bids is None else [f"{bids} BID{'' if bids == 1 else 'S'}"],
        bonus=filters.bid_bonus(bids, p.get("type"), low, high, cfg), reject=reject)


def fetch(cfg):
    settings, found, errors, broken = cfg.sources.freelancer, {}, [], None
    since = int(time.time()) - settings.max_age_hours * 3600
    with base.client(cfg.sources.reddit.user_agent) as http:
        for i, query in enumerate(settings.queries):
            if i:
                base.sleep(2)
            try:
                data = base.get_json(http, URL, params={
                    "query": query, "limit": 100, "full_description": "true",
                    "sort_field": "time_updated", "from_time": since})
                projects = data["result"]["projects"]
            except base.SourceBlocked:
                raise
            except base.SourceDown as e:
                errors.append(e)
                continue
            except (KeyError, TypeError) as e:
                errors.append(base.SourceDown(f"unexpected reply: {e!r}"))
                continue
            for p in projects:
                try:
                    if p.get("language") == "en" and p.get("status") == "active":
                        found[p["id"]] = to_post(p, cfg)
                except (KeyError, TypeError, ValueError, AttributeError) as e:
                    broken = e
    if not found and broken:
        raise base.SourceDown(f"unexpected project data: {broken!r}")
    if len(errors) == len(settings.queries):
        raise errors[0]
    return list(found.values())


def routes(cfg):
    return [("freelancer", fetch)]
