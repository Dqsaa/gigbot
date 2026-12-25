"""What every source shares: the Post shape, errors and a polite GET."""
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

SAVE_DIR: Path | None = None  # the probe sets this to keep raw responses


class SourceError(Exception):
    status = "failing"


class SourceDown(SourceError):
    """Timeout, server error or bad data. Try again next scan."""


class SourceBlocked(SourceError):
    """Login page, CAPTCHA, 401 or 403. Leave it alone for a day."""
    status = "blocked"


class SourceUnconfigured(SourceError):
    """Missing credentials or package. Not a failure."""
    status = "unconfigured"


@dataclass
class Post:
    source: str
    source_id: str
    kind: str
    label: str
    title: str
    body: str
    author: str
    url: str
    action_url: str
    posted_at: int
    source_pay: str = ""
    tags: list = field(default_factory=list)
    bonus: int = 0
    manual: bool = False
    reject: str | None = None
    partial: bool = False  # only a snippet, with no author


def is_reddit(host):
    return host == "reddit.com" or host.endswith(".reddit.com")


def reddit_id(url):
    """The t3 id from a full Reddit post link, or None."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    found = re.search(r"/comments/([a-z0-9]{1,12})(?:/|$)", parts.path.lower())
    return f"t3_{found[1]}" if is_reddit(host) and parts.scheme == "https" and found else None


def reddit_post(post_id, sub, title, body, author, url, posted_at, **extra):
    """Every Reddit route builds posts here, so ids match and dedupe works across routes."""
    author = re.sub(r"^/?u/", "", (author or "").strip())
    return Post(source=extra.pop("source", "reddit"), source_id=post_id, kind="dm", label=f"r/{sub}",
                title=title.strip(), body=(body or "").strip(), author=author, url=url,
                # The profile, not a compose link: the Reddit app does not reliably fill in the recipient.
                action_url=f"https://www.reddit.com/user/{quote(author, safe='')}/" if author else url,
                posted_at=int(posted_at), **extra)


def sleep(seconds):
    time.sleep(seconds)


def _save(response):
    if SAVE_DIR:
        response.read()
        SAVE_DIR.mkdir(exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9]+", "_", str(response.url).split("://")[1])[:120]
        (SAVE_DIR / f"{name}.{response.status_code}.txt").write_bytes(response.content)


def client(user_agent):
    return httpx.Client(timeout=30, headers={"User-Agent": user_agent}, event_hooks={"response": [_save]})


def _wait_seconds(response):
    for header in ("retry-after", "x-ratelimit-reset"):
        try:
            return min(120.0, max(1.0, float(response.headers[header])))
        except (KeyError, ValueError):
            pass
    return 60.0


def request(http, method, url, **kwargs):
    """One polite request. Waits out a single 429, then gives up."""
    for attempt in (0, 1):
        try:
            response = http.request(method, url, **kwargs)
        except httpx.HTTPError as e:
            raise SourceDown(f"{type(e).__name__}: {e}") from None
        if response.status_code != 429 or attempt:
            break
        sleep(_wait_seconds(response))
    code = response.status_code
    if code in (401, 403):
        raise SourceBlocked(f"HTTP {code}")
    if 300 <= code < 400:
        if "/login" in response.headers.get("location", ""):
            raise SourceBlocked("redirected to a login page")
        raise SourceDown(f"HTTP {code} redirect")
    if code != 200:
        raise SourceDown(f"HTTP {code}")
    return response


def get_json(http, url, method="GET", **kwargs):
    try:
        return request(http, method, url, **kwargs).json()
    except ValueError:
        raise SourceDown("reply was not JSON") from None
