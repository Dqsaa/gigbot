"""Loads, checks and saves config.toml. Secrets come from .env only."""
import json
import os
import re
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

SUB_RE = re.compile(r"[A-Za-z0-9_]{2,21}")
ALERT_RE = re.compile(r"https://www\.google\.com/alerts/feeds/\d+/\d+")


class ConfigError(Exception):
    pass


@dataclass
class Scan:
    interval_minutes: int = 30
    timezone: str = "America/New_York"


@dataclass
class Filters:
    keywords: list = field(default_factory=lambda: ["python"])
    min_hourly_usd: float = 0.0


@dataclass
class RedditSource:
    enabled: bool = True
    max_age_hours: int = 72
    chain: list = field(default_factory=lambda: ["rss", "api"])
    subs: list = field(default_factory=lambda: ["forhire"])
    user_agent: str = "gigbot/1.0 (personal read only gig reader)"
    delay_min_seconds: float = 5.0
    delay_max_seconds: float = 10.0


@dataclass
class RedditAlertsSource:
    enabled: bool = False
    feeds: list = field(default_factory=list)


@dataclass
class FreelancerSource:
    enabled: bool = False
    max_age_hours: int = 6
    max_bids: int = 25
    sweet_min_usd: float = 30.0
    sweet_max_usd: float = 150.0
    queries: list = field(default_factory=lambda: ["python"])


@dataclass
class Sources:
    reddit: RedditSource = field(default_factory=RedditSource)
    reddit_alerts: RedditAlertsSource = field(default_factory=RedditAlertsSource)
    freelancer: FreelancerSource = field(default_factory=FreelancerSource)


@dataclass
class Dm:
    daily_goal: int = 2


@dataclass
class Offer:
    intro_price_usd: int = 75
    delivery_days: int = 7


@dataclass
class Llm:
    screen_model: str = "claude-haiku-5-5"
    draft_model: str = "claude-opus-5-5"
    monthly_budget_usd: float = 5.0
    body_char_limit: int = 3000
    prices: dict = field(default_factory=lambda: {
        "claude-haiku-5-5": [0.10, 0.50], "claude-opus-5-5": [4.0, 20.0]})


@dataclass
class DiscordTags:
    """Forum tag ids. Blank means no tag. A webhook cannot look these up."""
    reddit_dm: str = ""
    freelancer_bid: str = ""
    apply: str = ""
    fit_90_plus: str = ""


@dataclass
class Discord:
    quiet_start: str = "23:00"
    quiet_end: str = "08:00"
    here_for_90_plus: bool = False
    min_bid_score: int = 80
    tags: DiscordTags = field(default_factory=DiscordTags)


@dataclass
class Dashboard:
    host: str = "0.0.0.0"
    port: int = 8080
    public_url: str = ""
    dim_after_minutes: float = 0.0
    sound: bool = False


@dataclass
class Config:
    scan: Scan = field(default_factory=Scan)
    filters: Filters = field(default_factory=Filters)
    sources: Sources = field(default_factory=Sources)
    dm: Dm = field(default_factory=Dm)
    offer: Offer = field(default_factory=Offer)
    llm: Llm = field(default_factory=Llm)
    discord: Discord = field(default_factory=Discord)
    dashboard: Dashboard = field(default_factory=Dashboard)
    portfolio: list = field(default_factory=list)  # {name, url, fits}

    @property
    def tz(self):
        return ZoneInfo(self.scan.timezone)

    def max_age_seconds(self, source):
        # Posts pasted from a phone share link have source "paste" and follow the Reddit limit.
        return getattr(self.sources, source, self.sources.reddit).max_age_hours * 3600


def _fill(obj, data, where=""):
    known = {f.name for f in fields(obj)}
    for key, value in data.items():
        name = f"{where}{key}"
        if key not in known:
            raise ConfigError(f"{name}: unknown setting")
        current = getattr(obj, key)
        if is_dataclass(current):
            if not isinstance(value, dict):
                raise ConfigError(f"{name}: must be a section")
            _fill(current, value, f"{name}.")
            continue
        if isinstance(current, float) and type(value) is int:
            value = float(value)
        if type(value) is not type(current):
            raise ConfigError(f"{name}: must be {type(current).__name__}")
        setattr(obj, key, value)


def parse_hhmm(text):
    if not re.fullmatch(r"\d{2}:\d{2}", text):
        raise ValueError(text)
    return time.fromisoformat(text)


def _words(values):
    return bool(values) and all(isinstance(v, str) and v.strip(" *") for v in values)


def validate(cfg):
    def need(ok, message):
        if not ok:
            raise ConfigError(message)

    need(cfg.scan.interval_minutes >= 30, "scan.interval_minutes: must be 30 or more")
    try:
        cfg.tz
    except Exception:
        raise ConfigError(f"scan.timezone: unknown timezone {cfg.scan.timezone!r}") from None
    need(_words(cfg.filters.keywords), "filters.keywords: needs at least one keyword, none blank")
    reddit, freelancer = cfg.sources.reddit, cfg.sources.freelancer
    need(reddit.subs and all(isinstance(s, str) and SUB_RE.fullmatch(s) for s in reddit.subs),
         "sources.reddit.subs: needs plain sub names such as forhire")
    need(set(reddit.chain) <= {"rss", "api", "browser"},
         "sources.reddit.chain: only rss, api and browser are allowed")
    need(0 <= reddit.delay_min_seconds <= reddit.delay_max_seconds,
         "sources.reddit.delay_min_seconds: must be between 0 and delay_max_seconds")
    need(all(isinstance(f, str) and ALERT_RE.fullmatch(f) for f in cfg.sources.reddit_alerts.feeds),
         "sources.reddit_alerts.feeds: links must look like https://www.google.com/alerts/feeds/123/456")
    need(_words(freelancer.queries), "sources.freelancer.queries: needs at least one query, none blank")
    for name in ("reddit", "freelancer"):
        need(getattr(cfg.sources, name).max_age_hours > 0, f"sources.{name}.max_age_hours: must be above 0")
    need(cfg.dm.daily_goal >= 0, "dm.daily_goal: must be 0 or more")
    need(cfg.offer.intro_price_usd > 0, "offer.intro_price_usd: must be above 0")
    need(cfg.offer.delivery_days > 0, "offer.delivery_days: must be above 0")
    for i, item in enumerate(cfg.portfolio, 1):
        need(isinstance(item, dict) and set(item) == {"name", "url", "fits"}, f"portfolio {i}: needs name, url and fits")
        need(isinstance(item["name"], str) and item["name"].strip(), f"portfolio {i}: name is blank")
        need(isinstance(item["url"], str) and re.fullmatch(r"https?://\S+|", item["url"]),
             f"portfolio {i}: url must start with https://, or be blank")
        need(isinstance(item["fits"], list) and _words(item["fits"]), f"portfolio {i}: fits needs at least one word")
    need(cfg.llm.monthly_budget_usd >= 0, "llm.monthly_budget_usd: must be 0 or more")
    need(cfg.llm.body_char_limit > 0, "llm.body_char_limit: must be above 0")
    for key in ("screen_model", "draft_model"):
        model = getattr(cfg.llm, key)
        price = cfg.llm.prices.get(model)
        need(isinstance(price, list) and len(price) == 2
             and all(isinstance(p, (int, float)) and p >= 0 for p in price),
             f"llm.{key}: no price for {model!r} in llm.prices")
    for key in ("quiet_start", "quiet_end"):
        try:
            parse_hhmm(getattr(cfg.discord, key))
        except ValueError:
            raise ConfigError(f"discord.{key}: use HH:MM, such as 23:00") from None
    need(0 <= cfg.discord.min_bid_score <= 100, "discord.min_bid_score: must be 0 to 100")
    for f in fields(cfg.discord.tags):
        need(re.fullmatch(r"\d{15,22}|", getattr(cfg.discord.tags, f.name)),
             f"discord.tags.{f.name}: must be the tag's id, a long number in quotes")
    need(0 < cfg.dashboard.port < 65536, "dashboard.port: must be 1 to 65535")
    return cfg


def path():
    return Path(os.environ.get("GIGBOT_CONFIG") or ROOT / "config.toml")


def load(file=None):
    file = Path(file or path())
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{file} is missing. Copy config.example.toml to config.toml.") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{file.name}: {e}") from None
    cfg = Config()
    _fill(cfg, data)
    return validate(cfg)


def _value(v):
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{key} = {_value(x)}" for key, x in v.items()) + "}"
    return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")


def _dump(obj, name=""):
    items = obj.items() if isinstance(obj, dict) else [(f.name, getattr(obj, f.name)) for f in fields(obj)]
    plain, nested = [], []
    for key, value in items:
        (nested if is_dataclass(value) or isinstance(value, dict) else plain).append((key, value))
    out = []
    if plain:
        if name:
            out.append(f"[{name}]")
        quote = json.dumps if isinstance(obj, dict) else str
        out += [f"{quote(k)} = {_value(v)}" for k, v in plain] + [""]
    for key, value in nested:
        out += _dump(value, f"{name}.{key}" if name else key)
    return out


def save(cfg, file=None):
    file = Path(file or path())
    validate(cfg)
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text("\n".join(_dump(cfg)), encoding="utf-8")
    os.replace(tmp, file)


def secret(name):
    return os.environ.get(name, "").strip()
