"""SQLite. Every query lives here. Times are UTC epoch seconds."""
import json
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from app.config import ROOT

SCHEMA = """
CREATE TABLE IF NOT EXISTS gigs (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_id TEXT NOT NULL, content_key TEXT, kind TEXT NOT NULL,
  label TEXT, tags TEXT NOT NULL DEFAULT '[]', title TEXT, body TEXT, author TEXT, url TEXT, action_url TEXT,
  posted_at INTEGER, found_at INTEGER, source_pay TEXT, bonus INTEGER NOT NULL DEFAULT 0,
  manual INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, reject_reason TEXT, score INTEGER, reason TEXT, pay TEXT,
  message TEXT, screen_attempts INTEGER NOT NULL DEFAULT 0, draft_attempts INTEGER NOT NULL DEFAULT 0,
  discord_status TEXT NOT NULL DEFAULT 'none', discord_thread TEXT, sent_at INTEGER, replied_at INTEGER, skipped_at INTEGER,
  skip_reason TEXT, delivered_at INTEGER, quoted_at INTEGER, won_at INTEGER, finished_at INTEGER,
  testimonial_at INTEGER, UNIQUE (source, source_id));
CREATE INDEX IF NOT EXISTS gigs_status ON gigs (status);
CREATE INDEX IF NOT EXISTS gigs_content_key ON gigs (content_key);
CREATE TABLE IF NOT EXISTS llm_calls (
  id INTEGER PRIMARY KEY, ts INTEGER, gig_id INTEGER, purpose TEXT, model TEXT, input_tokens INTEGER,
  output_tokens INTEGER, cost_usd REAL, estimated INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS source_health (
  name TEXT PRIMARY KEY, status TEXT, failures INTEGER NOT NULL DEFAULT 0, last_ok_at INTEGER, last_error TEXT,
  retry_at INTEGER);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
-- Gigs saved before DMs linked to the poster's profile.
UPDATE gigs SET action_url = 'https://www.reddit.com/user/' || author || '/' WHERE action_url LIKE '%/message/compose/%';
"""
DAY = 86400
# What can happen after a client was contacted, in order.
STAGES = {"replied": "replied_at", "quoted": "quoted_at", "won": "won_at", "finished": "finished_at",
          "testimonial": "testimonial_at"}
QUEUED = "queued for screening"
_ready = set()
_setup = threading.Lock()  # switching to WAL fails at once if another thread is doing it


def path():
    return os.environ.get("GIGBOT_DB") or str(ROOT / "gigbot.db")


def _migrate(con):
    """Adds the columns an older database lacks. All or nothing."""
    con.execute("BEGIN IMMEDIATE")
    have = [r["name"] for r in con.execute("PRAGMA table_info(gigs)")]
    for column in ("discord_thread TEXT", "delivered_at INTEGER", "quoted_at INTEGER", "won_at INTEGER",
                   "finished_at INTEGER", "testimonial_at INTEGER"):
        if column.split()[0] not in have:
            con.execute(f"ALTER TABLE gigs ADD COLUMN {column}")
    if "delivered_at" not in have:  # V1 called a gig sent when it only reached the owner's phone
        con.execute("UPDATE gigs SET status='unknown', delivered_at=sent_at, sent_at=NULL WHERE status='sent'")
    con.execute("COMMIT")


@contextmanager
def connect():
    """One short transaction. Commits on success, rolls back on error, always closes."""
    file = path()
    con = sqlite3.connect(file, timeout=5, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        with _setup:
            if file not in _ready:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(SCHEMA)
                _migrate(con)
                _ready.add(file)
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


def _rows(sql, *args):
    with connect() as con:
        return [dict(r) for r in con.execute(sql, args)]


# Gigs

def content_key(post):
    """Same person, same title: the same job posted in several subs."""
    if post.kind != "dm" or not post.author:
        return None
    return post.author.lower() + "|" + re.sub(r"[\W_]+", "", post.title.lower())


def add(post, reason, now):
    """Saves a post. Returns (status, reason, gig_id), status being added, duplicate or filtered."""
    key = content_key(post)
    row = dict(source=post.source, source_id=post.source_id, content_key=key, kind=post.kind, label=post.label,
               tags=json.dumps(post.tags), title=post.title, body="" if reason else post.body, author=post.author,
               url=post.url, action_url=post.action_url, posted_at=post.posted_at, found_at=now,
               source_pay=post.source_pay, bonus=post.bonus, manual=int(post.manual),
               status="filtered" if reason else "matched", reject_reason=reason)
    with connect() as con:
        old = con.execute("SELECT id, status, author FROM gigs WHERE source=? AND source_id=?",
                          (post.source, post.source_id)).fetchone()
        why = "same post id"
        if not old and key:
            old = con.execute("SELECT id, status, author FROM gigs WHERE content_key=? AND found_at>? ORDER BY id LIMIT 1",
                              (key, now - 7 * DAY)).fetchone()
            why = f"cross post of gig {old['id']}" if old else why
        # Judge a dropped post again if the owner pasted it, or if only a Google Alerts snippet was judged before.
        again = post.manual or (old and post.author and not old["author"])
        if old and not (again and old["status"] in ("filtered", "rejected")):
            return "duplicate", why, old["id"]
        if old:
            del row["source"], row["source_id"]
            row["screen_attempts"] = 0
            con.execute(f"UPDATE gigs SET {', '.join(k + '=?' for k in row)} WHERE id=?", (*row.values(), old["id"]))
            gig_id = old["id"]
        else:
            gig_id = con.execute(f"INSERT INTO gigs ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                                 tuple(row.values())).lastrowid
        return ("filtered", reason, gig_id) if reason else ("added", QUEUED, gig_id)


def gig(gig_id):
    rows = _rows("SELECT * FROM gigs WHERE id=?", gig_id)
    return rows[0] if rows else None


def update(gig_id, only_if_status=None, **values):
    """Column names come from our own code, never from a request. Returns True if a row changed."""
    sql = f"UPDATE gigs SET {', '.join(k + '=?' for k in values)} WHERE id=?"
    args = [*values.values(), gig_id]
    if only_if_status:
        sql += " AND status=?"
        args.append(only_if_status)
    with connect() as con:
        return con.execute(sql, args).rowcount > 0


def matched():
    return _rows("SELECT * FROM gigs WHERE status='matched' ORDER BY posted_at DESC, id DESC")


def new_gigs():
    return _rows("SELECT * FROM gigs WHERE status='new' ORDER BY delivered_at IS NOT NULL, found_at DESC, id DESC")


def sent_gigs(replied=False):
    extra = " AND replied_at IS NOT NULL" if replied else ""
    return _rows(f"SELECT * FROM gigs WHERE status='sent'{extra} ORDER BY sent_at DESC, id DESC LIMIT 200")


def unknown_gigs():
    return _rows("SELECT * FROM gigs WHERE status='unknown' ORDER BY delivered_at DESC, id DESC")


def skipped_gigs():
    return _rows("SELECT * FROM gigs WHERE status='skipped' ORDER BY skipped_at DESC LIMIT 100")


def pending_discord():
    return _rows("SELECT * FROM gigs WHERE status='new' AND discord_status='pending' ORDER BY found_at, id")


def mark_delivered(gig_id, now):
    """The gig reached the owner. That says nothing about the client."""
    with connect() as con:
        con.execute("UPDATE gigs SET delivered_at=COALESCE(delivered_at, ?) WHERE id=?", (now, gig_id))


def mark_sent(gig_id, now):
    """The client was contacted. Keeps the first sent_at, so pressing the button twice changes nothing."""
    with connect() as con:
        return con.execute("UPDATE gigs SET sent_at=COALESCE(sent_at, CASE status WHEN 'unknown' THEN delivered_at END, ?), "
                           "status='sent' WHERE id=? AND status IN ('new', 'sent', 'unknown')",
                           (now, gig_id)).rowcount > 0


def undo_sent(gig_id):
    clear = ", ".join(f"{column}=NULL" for column in STAGES.values())
    with connect() as con:
        con.execute(f"UPDATE gigs SET status='new', sent_at=NULL, {clear} WHERE id=? AND status='sent'", (gig_id,))


def set_stage(gig_id, stage, on, now):
    """Reaching a stage also fills the ones before it. Undoing one clears the ones after it."""
    columns = list(STAGES.values())
    i = columns.index(STAGES[stage])
    change = [f"{c}=COALESCE({c}, :now)" for c in columns[:i + 1]] if on else [f"{c}=NULL" for c in columns[i:]]
    with connect() as con:
        con.execute(f"UPDATE gigs SET {', '.join(change)} WHERE id=:id AND status='sent'", {"now": now, "id": gig_id})


def funnel():
    """How far contacted clients got, one row per source."""
    counts = ", ".join(f"COUNT({column}) AS {stage}" for stage, column in STAGES.items())
    return _rows(f"SELECT source, COUNT(*) AS contacted, {counts} FROM gigs WHERE status='sent' GROUP BY source "
                 "ORDER BY source")


def local_date(ts, tz):
    return datetime.fromtimestamp(ts, timezone.utc).astimezone(tz).date()


def stats(cfg, now=None):
    now = now or int(time.time())
    with connect() as con:
        new, sent, replied, unknown = con.execute(
            "SELECT COALESCE(SUM(status='new'), 0), COALESCE(SUM(status='sent'), 0), "
            "COALESCE(SUM(status='sent' AND replied_at IS NOT NULL), 0), COALESCE(SUM(status='unknown'), 0) "
            "FROM gigs").fetchone()
        times = [r[0] for r in con.execute("SELECT sent_at FROM gigs WHERE status='sent'")]
        newest = con.execute("SELECT MAX(id) FROM gigs WHERE status='new'").fetchone()[0]
    dates = [local_date(t, cfg.tz) for t in times]
    days, today = set(dates), local_date(now, cfg.tz)
    day, streak = today if today in days else today - timedelta(days=1), 0
    while day in days:
        streak, day = streak + 1, day - timedelta(days=1)
    return {"new": new, "sent": sent, "replied": replied, "streak": streak, "today": dates.count(today),
            "newest_id": newest or 0, "unknown": unknown}


# Claude costs

def log_call(gig_id, purpose, model, input_tokens, output_tokens, cost, estimated=False, error=None):
    with connect() as con:
        con.execute("INSERT INTO llm_calls (ts, gig_id, purpose, model, input_tokens, output_tokens, cost_usd, "
                    "estimated, error) VALUES (?,?,?,?,?,?,?,?,?)",
                    (int(time.time()), gig_id, purpose, model, input_tokens, output_tokens, cost, int(estimated),
                     error))


def month_spend(cfg, now=None):
    local = datetime.fromtimestamp(now or time.time(), cfg.tz)
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    return _rows("SELECT COALESCE(SUM(cost_usd), 0) AS total FROM llm_calls WHERE ts>=?", int(start))[0]["total"]


# Source health

def health():
    return {r["name"]: r for r in _rows("SELECT * FROM source_health ORDER BY name")}


def source_ready(name, now):
    row = health().get(name)
    return not (row and row["retry_at"] and row["retry_at"] > now)


def source_ok(name, now):
    with connect() as con:
        con.execute("INSERT INTO source_health (name, status, last_ok_at) VALUES (?, 'ok', ?) ON CONFLICT (name) "
                    "DO UPDATE SET status='ok', failures=0, last_ok_at=excluded.last_ok_at, last_error=NULL, "
                    "retry_at=NULL", (name, now))


def source_failed(name, status, error, now):
    """Blocked sources rest for a day. So do sources that failed 3 times in a row."""
    failures = (health().get(name) or {}).get("failures", 0) + (status != "unconfigured")
    rest = status == "blocked" or (status == "failing" and failures >= 3)
    with connect() as con:
        con.execute("INSERT INTO source_health (name, status, failures, last_error, retry_at) VALUES (?,?,?,?,?) "
                    "ON CONFLICT (name) DO UPDATE SET status=excluded.status, failures=excluded.failures, "
                    "last_error=excluded.last_error, retry_at=excluded.retry_at",
                    (name, status, failures, str(error)[:300], now + DAY if rest else None))


# Small values

def get_meta(key, default=None):
    rows = _rows("SELECT value FROM meta WHERE key=?", key)
    return rows[0]["value"] if rows else default


def set_meta(key, value):
    with connect() as con:
        con.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value=excluded.value",
                    (key, str(value)))


def demo(file):
    """Fills a separate database with sample gigs."""
    for old in (file, file + "-wal", file + "-shm"):
        if os.path.exists(old):
            os.remove(old)
    os.environ["GIGBOT_DB"] = file
    _ready.discard(file)
    now = int(time.time())
    dm = ("Hey, saw your post about the final website updates. I can take the landing page fixes, debugging the "
          "scraper and the Google Ads setup. I build Python tools like this for my own projects, so finding why the "
          "scraper breaks is where I'd start.\nI can do it for $75 and have it done in 7 days. Want me to send a quick "
          "sample?")
    bid = ("Your price scraper probably broke because the shop changed its page layout. I'd compare the saved pages "
           "with the live ones first, then fix the selectors. I can do it for $75 and have it done in 7 days. Want me "
           "to send a quick sample?")
    rows = [
        ("reddit", "dm", "r/forhire", [], "[Hiring] Debug web scraper + landing page fixes", 92, "$70", dm, 12),
        ("freelancer", "bid", "Freelancer", ["4 BIDS"], "Fix Python scraper for product prices", 88, "$30 to $150",
         bid, 35),
        ("paste", "apply", "Handshake", [], "Part time data entry, Google Sheets, 10 hrs/wk", 78, "$15 to 20/HR",
         None, 60),
    ]
    rows += [("reddit", "dm", "r/hiring", [], f"[Hiring] Sent sample {i + 1}", 80, "$50", dm, (i % 4) * 1440 + 1)
             for i in range(7)]
    with connect() as con:
        for i, (source, kind, label, tags, title, score, pay, message, age) in enumerate(rows):
            when, sent = now - age * 60, i >= 3
            con.execute(
                "INSERT INTO gigs (source, source_id, kind, label, tags, title, score, pay, message, posted_at, "
                "found_at, status, reason, url, action_url, body, author, sent_at, replied_at, discord_status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'sent')",
                (source, f"demo{i}", kind, label, json.dumps(tags), title, score, pay, message, when, when,
                 "sent" if sent else "new", "Clear task with fair pay.", "https://example.com/post",
                 "https://example.com/act", "Sample body", "sample_user", when if sent else None,
                 when if i in (3, 4) else None))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--demo":
        demo(sys.argv[2])
        print(f"Demo data written to {sys.argv[2]}")
    else:
        sys.exit("Usage: python -m app.db --demo demo.db")
