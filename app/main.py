"""The web app: feeder API, kiosk, browser dashboard and scheduler."""
import hashlib
import hmac
import json
import logging
import re
import secrets
import socket
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import segno
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.middleware.sessions import SessionMiddleware

from app import config, db, llm, notify, scanner
from app.config import SUB_RE
from app.kinds import KINDS, RARITIES, first_step, rarity
from app.sources.base import Post, reddit_post

log = logging.getLogger("gigbot.web")
LOCAL = ("127.0.0.1", "::1")
MAX_PASTE_BYTES = 100_000
PASTES_PER_MINUTE = 60
SKIP_REASONS = ("LOW PAY", "NOT MY SKILL", "SKETCHY", "OTHER")
TABS = ("new", "sent", "replied", "unknown", "funnel")
STAGE_LABELS = {"replied": "GOT REPLY", "quoted": "CALL OR QUOTE", "won": "WON", "finished": "FINISHED",
                "testimonial": "TESTIMONIAL"}


# Scheduler

scheduler = BackgroundScheduler(timezone=timezone.utc, job_defaults={"coalesce": True, "max_instances": 1,
                                                                     "misfire_grace_time": None})


def next_scan_at(cfg):
    """Counted from the last scan, so a restart does not cause an extra one."""
    last = int(db.get_meta("last_scan_at", 0))
    return last + cfg.scan.interval_minutes * 60


def schedule_scan():
    when = max(next_scan_at(config.load()), int(time.time()) + 10)
    scheduler.add_job(scan_job, "date", run_date=datetime.fromtimestamp(when, timezone.utc), id="scan",
                      replace_existing=True)


def scan_job():
    try:
        if scanner.run_scan() == "busy":
            return
    except Exception as e:
        log.exception("scan failed")
        notify.alert(config.load(), "scan", f"A scan crashed: {type(e).__name__}. See the Pi's log.")
        db.set_meta("last_scan_at", int(time.time()))  # wait a full interval before trying again
    else:
        notify.alert(config.load(), "scan", "")
    schedule_scan()


def kick_processing():
    """Screens new posts soon. Each call pushes the start back, so a batch is handled once."""
    scheduler.add_job(scanner.process_pending, "date", id="process", replace_existing=True,
                      run_date=datetime.now(timezone.utc) + timedelta(seconds=15))


def flush_job():
    notify.flush(config.load())


@asynccontextmanager
async def lifespan(app):
    cfg = config.load()
    scheduler.start()
    schedule_scan()
    scheduler.add_job(flush_job, "interval", minutes=5, id="flush", replace_existing=True)
    threading.Thread(target=notify.online, args=(cfg,), daemon=True).start()
    yield
    scheduler.shutdown(wait=False)


# App, access rules

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=config.ROOT / "app/static"), name="static")
templates = Jinja2Templates(directory=config.ROOT / "app/templates")


def is_local(request):
    """The machine's own screen. The Host check stops other websites from posing as it."""
    host = (request.url.hostname or "").strip("[]")
    return request.client is not None and request.client.host in LOCAL and host in (*LOCAL, "localhost")


def login_token():
    """Changes when the PIN or the secret changes, which logs everyone out."""
    pin, secret = config.secret("DASHBOARD_PIN"), config.secret("SESSION_SECRET")
    return hmac.new(secret.encode(), pin.encode(), hashlib.sha256).hexdigest() if pin and secret else None


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path in ("/api/paste", "/health"):
        return await call_next(request)
    origin = request.headers.get("origin")
    if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return PlainTextResponse("Wrong origin", 403)
    if not is_local(request) and not path.startswith("/static/"):
        token = login_token()
        if not token:
            return PlainTextResponse("Set DASHBOARD_PIN and SESSION_SECRET in .env to use GIGBOT from here.", 403)
        if path != "/login" and not hmac.compare_digest(str(request.session.get("ok", "")), token):
            if request.headers.get("hx-request"):
                return Response(status_code=401, headers={"HX-Redirect": "/login"})
            return RedirectResponse("/login", 303)
    return await call_next(request)


# Added last, so it runs first and guard() can read the session.
app.add_middleware(SessionMiddleware, secret_key=config.secret("SESSION_SECRET") or secrets.token_hex(32),
                   same_site="lax", max_age=30 * 86400)


@app.get("/health")
def health():
    return {"ok": True}


# Posts coming in

def reddit_id(url):
    """The t3 id from a full Reddit post link, or None."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    found = re.search(r"/comments/([a-z0-9]{1,12})(?:/|$)", parts.path.lower())
    return f"t3_{found[1]}" if is_reddit(host) and parts.scheme == "https" and found else None


def is_reddit(host):
    return host == "reddit.com" or host.endswith(".reddit.com")


class Paste(BaseModel):
    url: str = Field(max_length=1000)
    title: str = Field(min_length=1, max_length=300)
    body: str = ""
    author: str = Field(min_length=1, max_length=60)
    sub: str
    posted_at: int | float | str | None = Field(default=None, validate_default=True)

    @field_validator("title", "author", "url", mode="before")
    @classmethod
    def trim(cls, v):
        return v.strip() if isinstance(v, str) else v

    @field_validator("sub")
    @classmethod
    def plain_sub(cls, v):
        v = re.sub(r"^/?r/", "", v.strip())
        if not SUB_RE.fullmatch(v):
            raise ValueError("must be a plain sub name")
        return v

    @field_validator("posted_at")
    @classmethod
    def to_epoch(cls, v):
        now = int(time.time())
        if v is None or v == "":
            return now
        if isinstance(v, str) and not re.fullmatch(r"\d+(\.\d+)?", v):
            when = datetime.fromisoformat(v)
            v = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
        v = float(v)
        if not 1_000_000_000 < v < 10_000_000_000:
            raise ValueError("must be epoch seconds or ISO 8601")
        return min(int(v), now)


def paste_to_post(p, **extra):
    return reddit_post(reddit_id(p.url), p.sub, p.title, p.body[:20000], p.author, p.url, p.posted_at, **extra)


_paste_times = defaultdict(deque)


def seconds_until_allowed(address):
    """0 if this call is fine. Otherwise how long to wait. At most 60 calls per rolling minute."""
    now, times = time.monotonic(), _paste_times[address]
    while times and now - times[0] >= 60:
        times.popleft()
    if len(times) >= PASTES_PER_MINUTE:
        return int(60 - (now - times[0])) + 1
    times.append(now)
    return 0


def problem(code, reason, **headers):
    return JSONResponse({"status": "error", "reason": reason}, code, headers=headers)


def first_error(e):
    error = e.errors()[0]
    return f"{'.'.join(map(str, error['loc'])) or 'body'}: {error['msg']}"


@app.post("/api/paste")
async def api_paste(request: Request):
    """The feeder sends Reddit posts here. Guarded by its own key, so it needs no PIN."""
    wait = seconds_until_allowed(request.client.host if request.client else "")
    if wait:
        return problem(429, "too many requests", **{"Retry-After": str(wait)})
    key = config.secret("GIGBOT_PASTE_KEY")
    if not key:
        return problem(503, "GIGBOT_PASTE_KEY is not set on the server")
    if not hmac.compare_digest(request.headers.get("x-gigbot-key", "").encode(), key.encode()):
        return problem(401, "wrong or missing X-Gigbot-Key")
    length = request.headers.get("content-length", "")
    if not length.isdigit() or int(length) > MAX_PASTE_BYTES:
        return problem(413, "body too large")
    try:
        paste = Paste.model_validate_json(await request.body())
    except ValidationError as e:
        return problem(422, first_error(e))
    if not reddit_id(paste.url):
        return problem(422, "url: must be a full https://www.reddit.com/.../comments/... link")

    def save():
        result = scanner.ingest(paste_to_post(paste), config.load())
        db.source_ok("feeder", int(time.time()))
        return result
    status, reason, _ = await run_in_threadpool(save)
    if status == "added":
        kick_processing()
    return {"status": status, "reason": reason}


# Page helpers

def ago(ts):
    minutes = max(0, int(time.time()) - int(ts or 0)) // 60
    if minutes < 60:
        return f"{minutes}m ago"
    return f"{minutes // 60}h ago" if minutes < 48 * 60 else f"{minutes // 1440}d ago"


def lan_url(cfg):
    if cfg.dashboard.public_url:
        return cfg.dashboard.public_url
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # sends nothing, only picks the outgoing address
            address = s.getsockname()[0]
        except OSError:
            address = "127.0.0.1"
    return f"http://{address}:{cfg.dashboard.port}/"


templates.env.filters.update(ago=ago, pad=lambda n: f"{n:02d}", loads=json.loads, rarity=rarity)


def static(path):
    """The link changes with the file, so browsers never keep an old copy after an update."""
    return f"/static/{path}?v={(config.ROOT / 'app/static' / path).stat().st_mtime_ns}"


def stages(gig):
    """(last stage reached, next one). Either can be None."""
    done = [s for s, column in db.STAGES.items() if gig[column]]
    left = [s for s, column in db.STAGES.items() if not gig[column]]
    return (done[-1] if done else None), (left[0] if left else None)


templates.env.globals.update(static=static, stages=stages, first_step=first_step, STAGE_LABELS=STAGE_LABELS,
                             KINDS=KINDS, RARITIES=RARITIES, SKIP_REASONS=SKIP_REASONS)


def page(request, name, **context):
    return templates.TemplateResponse(request, name, context)


def act(toast=None, refresh=True):
    """An answer with no content. Both layouts listen for these two events."""
    events = ({"refresh": True} if refresh else {}) | ({"toast": toast} if toast else {})
    return Response(status_code=204, headers={"HX-Trigger": json.dumps(events)})


def find(gig_id):
    gig = db.gig(gig_id)
    if not gig or gig["status"] not in ("new", "sent", "skipped", "unknown"):
        raise HTTPException(404)
    return gig


def common(cfg):
    return {"stats": db.stats(cfg), "cfg": cfg, "next_scan": next_scan_at(cfg),
            "scanning": scanner.SCAN_LOCK.locked()}


# Browser layout

def board(tab, open_id):
    cfg = config.load()
    tab = tab if tab in TABS else "new"
    gigs = {"new": db.new_gigs, "unknown": db.unknown_gigs, "funnel": list}.get(
        tab, lambda: db.sent_gigs(replied=tab == "replied"))()
    if open_id not in [g["id"] for g in gigs]:
        open_id = gigs[0]["id"] if gigs else 0
    return common(cfg) | {"tab": tab, "gigs": gigs, "open_id": open_id,
                          "funnel": db.funnel() if tab == "funnel" else []}


@app.get("/")
def index(request: Request, tab: str = "new", open: int = 0):
    return page(request, "index.html", **board(tab, open))


@app.get("/partials/board")
def partial_board(request: Request, tab: str = "new", open: int = 0):
    return page(request, "_board.html", **board(tab, open))


@app.get("/gigs/{gig_id}/edit")
def edit(request: Request, gig_id: int):
    return page(request, "_edit.html", gig=find(gig_id))


@app.get("/gigs/{gig_id}/card")
def card(request: Request, gig_id: int):
    return page(request, "_card.html", gig=find(gig_id), open_id=gig_id, tab="new")


@app.get("/gigs/{gig_id}/skip")
def skip_choices(request: Request, gig_id: int):
    return page(request, "_skip.html", gig=find(gig_id))


# Kiosk layout

def kiosk_view(gig_id, position):
    cfg = config.load()
    gigs = db.new_gigs()
    ids = [g["id"] for g in gigs]
    i = ids.index(gig_id) if gig_id in ids else max(0, min(position, len(gigs) - 1))
    return common(cfg) | {
        "gig": gigs[i] if gigs else None, "i": i, "total": len(gigs),
        "previous_id": ids[i - 1] if gigs and i > 0 else 0, "next_id": ids[i + 1] if i + 1 < len(gigs) else 0,
        "last_summary": db.get_meta("last_scan_summary", "no scan yet"), "feeder": db.health().get("feeder")}


@app.get("/kiosk")
def kiosk(request: Request):
    return page(request, "kiosk.html", **kiosk_view(0, 0))


@app.get("/partials/kiosk")
def partial_kiosk(request: Request, id: int = 0, i: int = 0):
    return page(request, "_kiosk.html", **kiosk_view(id, i))


@app.get("/kiosk/drop")
def kiosk_drop(request: Request, after: int = 0):
    """The popup for the best gig that came in after this id."""
    gigs = [g for g in db.new_gigs() if g["id"] > after]
    if not gigs:
        return Response(status_code=204)
    gig = max(gigs, key=lambda g: g["score"] or 0)
    tier = list(RARITIES.values()).index(rarity(gig["score"])) + 1
    return page(request, "_drop.html", gig=gig, tier=tier, more=len(gigs) - 1,
                quiet=notify.is_quiet(config.load()))


@app.get("/kiosk/menu")
def kiosk_menu(request: Request):
    cfg = config.load()
    url = lan_url(cfg)
    qr = segno.make(url, error="m").svg_inline(omitsize=True, border=3, light="#fff")
    return page(request, "_kiosk_menu.html", qr=qr, url=url, feeder=db.health().get("feeder"), **common(cfg))


# Actions, shared by both layouts

@app.post("/scan")
def scan():
    if scanner.SCAN_LOCK.locked():
        return act("ALREADY SCANNING")
    threading.Thread(target=scan_job, daemon=True).start()
    return act("SCANNING...")


@app.post("/gigs/{gig_id}/send")
def send(gig_id: int):
    gig = find(gig_id)
    result, detail = notify.send_gig(gig, config.load())
    if result != "sent":
        return act(f"NOT SENT: {detail}", refresh=False)
    db.mark_delivered(gig_id, int(time.time()))
    return act("SENT TO PHONE")


@app.post("/gigs/{gig_id}/opened")
def opened(gig_id: int):
    find(gig_id)
    db.mark_delivered(gig_id, int(time.time()))
    return act("TAP I SENT IT WHEN YOU HAVE")


@app.post("/gigs/{gig_id}/contacted")
def contacted(gig_id: int, on: bool = Form(True)):
    """The owner says the client got the message. Nothing else may count as contacted."""
    find(gig_id)
    if not on:
        db.undo_sent(gig_id)
        return act("BACK IN NEW")
    return act("CLIENT CONTACTED" if db.mark_sent(gig_id, int(time.time())) else "THIS GIG WAS SKIPPED")


@app.post("/gigs/{gig_id}/redo")
def redo(gig_id: int):
    gig = find(gig_id)
    if not KINDS[gig["kind"]].prompt:
        raise HTTPException(404)
    try:
        message = llm.draft(gig, config.load(), previous=gig["message"])
    except llm.BudgetExceeded:
        return act("BUDGET HIT", refresh=False)
    except (llm.Unavailable, llm.Refused) as e:
        log.warning("redo failed: %s", e)
        return act("CLAUDE IS NOT AVAILABLE", refresh=False)
    if not message:
        return act("DRAFT FAILED, TRY AGAIN", refresh=False)
    db.update(gig_id, message=message)
    return act("NEW DRAFT READY")


@app.post("/gigs/{gig_id}/skip")
def skip(gig_id: int, reason: str = Form("OTHER")):
    find(gig_id)
    db.update(gig_id, only_if_status="new", status="skipped", skip_reason=reason[:40], skipped_at=int(time.time()))
    return act("SKIPPED")


@app.post("/gigs/{gig_id}/stage/{stage}")
def set_stage(gig_id: int, stage: str, on: bool = Form(True)):
    find(gig_id)
    if stage not in db.STAGES:
        raise HTTPException(404)
    db.set_stage(gig_id, stage, on, int(time.time()))
    return act()


@app.post("/gigs/{gig_id}/message")
def save_message(request: Request, gig_id: int, message: str = Form("")):
    gig = find(gig_id)
    message = message.strip().replace("\r\n", "\n")[:2000]
    clean = KINDS[gig["kind"]].finish(message, config.load())
    if not clean:
        return act("TOO SHORT AFTER CLEANING. NOT SAVED.", refresh=False)
    db.update(gig_id, message=clean)
    reply = page(request, "_card.html", gig=db.gig(gig_id), open_id=gig_id, tab="new")
    reply.headers["HX-Trigger"] = json.dumps({"toast": "SAVED" if clean == message else "SAVED, TEXT WAS CLEANED"})
    return reply


# Login

_wrong_pins = {"count": 0, "until": 0.0}


@app.get("/login")
def login_page(request: Request):
    return page(request, "login.html", error="")


@app.post("/login")
def login(request: Request, pin: str = Form("")):
    token, now = login_token(), time.monotonic()
    if now < _wrong_pins["until"]:
        return page(request, "login.html", error="TOO MANY TRIES. WAIT A MINUTE.")
    if not token or not hmac.compare_digest(pin.strip().encode(), config.secret("DASHBOARD_PIN").encode()):
        _wrong_pins["count"] += 1
        if _wrong_pins["count"] >= 5:
            _wrong_pins.update(count=0, until=now + 60)
        return page(request, "login.html", error="WRONG PIN")
    _wrong_pins["count"] = 0
    request.session["ok"] = token
    return RedirectResponse("/", 303)


# Settings, skipped, paste page

# Form field: (section, key, type). Lists are one item per line.
EDITABLE = {
    "subs": ("sources.reddit", "subs", list), "queries": ("sources.freelancer", "queries", list),
    "max_bids": ("sources.freelancer", "max_bids", int),
    "keywords": ("filters", "keywords", list), "interval_minutes": ("scan", "interval_minutes", int),
    "daily_goal": ("dm", "daily_goal", int),
    "intro_price_usd": ("offer", "intro_price_usd", int), "delivery_days": ("offer", "delivery_days", int),
    "screen_model": ("llm", "screen_model", str), "draft_model": ("llm", "draft_model", str),
    "monthly_budget_usd": ("llm", "monthly_budget_usd", float),
    "quiet_start": ("discord", "quiet_start", str), "quiet_end": ("discord", "quiet_end", str),
    "min_bid_score": ("discord", "min_bid_score", int),
    "here_for_90_plus": ("discord", "here_for_90_plus", bool), "sound": ("dashboard", "sound", bool),
}


def section(cfg, name):
    for part in name.split("."):
        cfg = getattr(cfg, part)
    return cfg


def settings_view(request, values=None, error="", saved=False):
    cfg = config.load()
    if values is None:
        values = {f: getattr(section(cfg, s), k) for f, (s, k, _) in EDITABLE.items()}
        values = {f: "\n".join(v) if isinstance(v, list) else v for f, v in values.items()}
    return page(request, "settings.html", v=values, error=error, saved=saved, cfg=cfg, spend=db.month_spend(cfg),
                health=db.health(), now=int(time.time()), discord_error=db.get_meta("discord_error"),
                last_summary=db.get_meta("last_scan_summary", "no scan yet"))


@app.get("/settings")
def settings(request: Request, saved: int = 0):
    return settings_view(request, saved=bool(saved))


@app.post("/settings")
async def save_settings(request: Request):
    form = await request.form()
    return await run_in_threadpool(_save_settings, request, {k: str(v) for k, v in form.items()})


def _save_settings(request, form):
    cfg = config.load()
    try:
        for field, (where, key, kind) in EDITABLE.items():
            raw = form.get(field, "").strip()
            if kind is bool:
                value = field in form
            elif kind is list:
                value = [line.strip() for line in raw.splitlines() if line.strip()]
            else:
                try:
                    value = kind(raw)
                except ValueError:
                    raise config.ConfigError(f"{field}: must be a number") from None
            setattr(section(cfg, where), key, value)
        config.save(cfg)
    except config.ConfigError as e:
        return settings_view(request, {f: form.get(f, "") for f in EDITABLE}, error=str(e))
    if scheduler.running:
        schedule_scan()
    return RedirectResponse("/settings?saved=1", 303)


@app.get("/skipped")
def skipped(request: Request):
    return page(request, "skipped.html", gigs=db.skipped_gigs())


@app.get("/paste")
def paste_page(request: Request):
    return page(request, "paste.html", v={}, error="", duplicate=None)


def manual_post(form):
    """A post the owner found. Raises ValueError with a readable reason."""
    url = form.get("url", "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("url: paste the full link, starting with https://")
    if not is_reddit(parts.hostname.lower()):
        title = form.get("title", "").strip()[:300]
        if not title:
            raise ValueError("title: is required")
        return Post("paste", hashlib.sha256(url.encode()).hexdigest()[:20], "apply",
                    parts.hostname.removeprefix("www.")[:30], title, form.get("body", "")[:20000],
                    form.get("author", "").strip()[:60], url, url, int(time.time()), manual=True)
    try:
        paste = Paste(**{k: form.get(k, "") for k in Paste.model_fields})
    except ValidationError as e:
        raise ValueError(first_error(e)) from None
    if reddit_id(paste.url):
        return paste_to_post(paste, manual=True)
    # Phone share links (/r/sub/s/...) hide the post id, so the author and title identify it.
    same = hashlib.sha256(f"{paste.author.lower()}|{paste.title.lower()}".encode()).hexdigest()[:20]
    return reddit_post(same, paste.sub, paste.title, paste.body[:20000], paste.author, url, paste.posted_at,
                       source="paste", manual=True)


@app.post("/paste")
async def paste_submit(request: Request):
    form = {k: str(v) for k, v in (await request.form()).items()}
    return await run_in_threadpool(_paste_submit, request, form)


def _paste_submit(request, form):
    try:
        post = manual_post(form)
    except ValueError as e:
        return page(request, "paste.html", v=form, error=str(e), duplicate=None)
    status, _, gig_id = scanner.ingest(post, config.load())
    if status == "duplicate":
        return page(request, "paste.html", v=form, error="Already have this one.", duplicate=db.gig(gig_id))
    kick_processing()
    return RedirectResponse("/", 303)


@app.exception_handler(404)
def not_found(request, exc):
    return HTMLResponse("Not found", 404)


def main():
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "apscheduler"):  # httpx logs full URLs, including the webhook
        logging.getLogger(noisy).setLevel(logging.WARNING)
    cfg = config.load()
    uvicorn.run(app, host=cfg.dashboard.host, port=cfg.dashboard.port, workers=1, proxy_headers=False,
                access_log=False)


if __name__ == "__main__":
    main()
