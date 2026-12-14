"""The pipeline: fetch, filter, dedupe, screen, draft, queue for Discord."""
import logging
import sys
import threading
import time

from app import config, db, filters, llm, notify
from app.kinds import KINDS
from app.sources import SOURCES, base

log = logging.getLogger("gigbot.scanner")
SCAN_LOCK = threading.Lock()
PROCESS_LOCK = threading.Lock()
MAX_TRIES = 3


def ingest(post, cfg, now=None):
    """The one way in for every gig, pulled or pushed. Returns (status, reason, gig_id)."""
    now = now or int(time.time())
    return db.add(post, None if post.manual else filters.check(post, cfg, now), now)


def fetch_source(name, cfg, now):
    """Tries a source's routes in order. Returns (posts, short summary)."""
    summary = "paused"
    for route, fetch in SOURCES[name](cfg):
        if not db.source_ready(route, now):
            continue
        try:
            posts = fetch(cfg)
        except base.SourceError as e:
            log.warning("%s: %s", route, e)
            db.source_failed(route, e.status, e, now)
            if e.status != "unconfigured":
                summary = e.status
        except Exception as e:
            log.exception("%s crashed", route)
            db.source_failed(route, "failing", repr(e), now)
            summary = "failing"
        else:
            db.source_ok(route, now)
            return posts, str(len(posts))
    return [], summary


def _screen_all(cfg, now):
    """Returns (fits, budget_hit)."""
    fits = 0
    for gig in db.matched():
        gid, manual = gig["id"], gig["manual"]
        if not manual and now - gig["posted_at"] > cfg.max_age_seconds(gig["source"]):
            db.update(gid, status="rejected", reject_reason="expired before screening")
            continue
        unscored = dict(status="new", score=0, reason="Added by hand, not scored.", pay="PAY ?")
        stop = False
        try:
            result = llm.screen(gig, cfg)
        except llm.BudgetExceeded:
            by_hand = [g for g in db.matched() if g["manual"]]
            for other in by_hand:
                db.update(other["id"], **unscored)
            return fits + len(by_hand), True
        except llm.Refused:
            db.update(gid, **(unscored if manual else dict(status="rejected", reject_reason="model refused")))
            fits += bool(manual)
            continue
        except llm.Unavailable as e:
            log.warning("screening stopped: %s", e)
            if e.needs_owner:
                notify.alert(cfg, "claude", f"Claude is not working: {e}")
            if not e.bad_request:
                break
            # Either this post is the problem or the account is. Count one try, then stop.
            result, stop = None, True
        if result is None:
            tries = gig["screen_attempts"] + 1
            if tries < MAX_TRIES:
                db.update(gid, screen_attempts=tries)
            else:
                db.update(gid, **(unscored if manual else dict(status="rejected", reject_reason="screen failed")))
                fits += bool(manual)
        else:
            notify.alert(cfg, "claude", "")
            keep = result["fit"] or manual
            db.update(gid, status="new" if keep else "rejected", reject_reason=None if keep else result["reason"],
                      score=result["score"], reason=result["reason"], pay=result["pay"])
            fits += bool(keep)
        if stop:
            break
    return fits, False


def _too_low(gig, cfg):
    """Low bids stay on the dashboard. They are drafted only when the owner taps REDO."""
    return KINDS[gig["kind"]].needs_min_score and (gig["score"] or 0) < cfg.discord.min_bid_score


def _draft_all(cfg):
    """Returns True if the budget stopped it."""
    for gig in db.new_gigs():
        if gig["discord_status"] == "held" or _too_low(gig, cfg):
            continue
        if not KINDS[gig["kind"]].prompt or gig["message"] or gig["draft_attempts"] >= MAX_TRIES:
            continue
        message, stop = None, False
        try:
            message = llm.draft(gig, cfg)
        except llm.BudgetExceeded:
            return True
        except llm.Refused:
            pass
        except llm.Unavailable as e:
            log.warning("drafting stopped: %s", e)
            if e.needs_owner:
                notify.alert(cfg, "claude", f"Claude is not working: {e}")
            if not e.bad_request:
                return False
            stop = True
        if message:
            db.update(gig["id"], message=message)
        else:
            db.update(gig["id"], draft_attempts=gig["draft_attempts"] + 1)
        if stop:
            return False
    return False


def _queue_discord(cfg, budget_hit):
    for gig in db.new_gigs():
        if gig["discord_status"] != "none":
            continue
        kind = KINDS[gig["kind"]]
        if _too_low(gig, cfg):
            db.update(gig["id"], discord_status="held")
        elif gig["message"] or not kind.prompt or gig["draft_attempts"] >= MAX_TRIES or budget_hit:
            db.update(gig["id"], discord_status="pending")


def process_pending(cfg=None):
    """Screens, drafts and queues everything waiting. Safe to call any time. Returns new fits."""
    cfg = cfg or config.load()
    with PROCESS_LOCK:
        fits, budget_hit = _screen_all(cfg, int(time.time()))
        budget_hit = _draft_all(cfg) or budget_hit
        _queue_discord(cfg, budget_hit)
    if budget_hit:  # once per month and budget
        key = f"budget {time.strftime('%Y-%m')} {cfg.llm.monthly_budget_usd}"
        notify.alert(cfg, key, "The monthly Claude budget is used up. Raise it in settings, or wait for next month.")
    notify.flush(cfg)
    return fits


def _alert_sources(cfg):
    """Only for sources that used to work, so the dead Reddit routes stay quiet."""
    for name, row in db.health().items():
        broken = row["last_ok_at"] and (row["status"] == "blocked" or row["failures"] >= 3)
        notify.alert(cfg, f"source {name}", f"{name} stopped working: {row['last_error']}" if broken else "")


def run_scan(cfg=None, use_llm=True):
    """One full scan. Returns a summary, or "busy" if one is already running."""
    if not SCAN_LOCK.acquire(blocking=False):
        return "busy"
    try:
        cfg = cfg or config.load()
        now, parts, matched = int(time.time()), [], 0
        fed = (db.health().get("feeder") or {}).get("last_ok_at")
        for name in SOURCES:
            if not getattr(cfg.sources, name).enabled:
                continue
            posts, summary = fetch_source(name, cfg, now)
            if not (name == "reddit" and fed and summary in ("paused", "blocked")):  # posts are sent in instead
                parts.append(f"{name} {summary}")
            matched += sum(ingest(post, cfg)[0] == "added" for post in posts)
        fits = process_pending(cfg) if use_llm else 0
        summary = ", ".join([*parts, f"matched {matched}", f"fits {fits}"])
        db.set_meta("last_scan_at", int(time.time()))
        db.set_meta("last_scan_summary", summary)
        _alert_sources(cfg)
        log.info("scan: %s", summary)
        return summary
    finally:
        SCAN_LOCK.release()


def main():
    if "--once" not in sys.argv:
        sys.exit("Usage: python -m app.scanner --once [--no-llm]")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    print(run_scan(use_llm="--no-llm" not in sys.argv))
    for gig in db.matched() + db.new_gigs():
        score = "" if gig["score"] is None else gig["score"]
        print(f"{gig['status']:<8} {score:>3} {gig['label']:<12} {gig['title'][:60]}  {gig['url']}")


if __name__ == "__main__":
    main()
