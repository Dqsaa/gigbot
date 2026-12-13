"""Sends the posts feeder saved to GIGBOT. Runs on the PC, from Windows Task Scheduler.

    python tools/feed.py [posts.json]

Needs GIGBOT_URL and GIGBOT_PASTE_KEY in .env. Standard library only.
Results go to the screen and to feed_out/feed.log.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "feed_out"


def say(text):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}"
    if sys.stdout:  # pythonw has no screen
        print(line.encode("ascii", "replace").decode())
    OUT.mkdir(exist_ok=True)
    log = OUT / "feed.log"
    if log.exists() and log.stat().st_size > 1_000_000:
        log.replace(OUT / "feed.old.log")
    with log.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def read_env():
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        key, eq, value = line.partition("=")
        if eq and not line.lstrip().startswith("#"):
            env[key.strip()] = value.strip().strip("\"'")
    return env


def send(url, key, post):
    """Returns GIGBOT's answer. Waits out rate limits."""
    request = urllib.request.Request(url, json.dumps(post).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Gigbot-Key": key})
    for _ in range(5):
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After") or 60))
                continue
            try:
                answer = json.load(e)
                reason = answer["reason"]
            except (ValueError, KeyError, TypeError):
                raise SystemExit(f"{url} answered HTTP {e.code}. Is that GIGBOT's address?") from None
            if e.code in (413, 422):  # only this post is bad
                return answer
            raise SystemExit(f"GIGBOT refused: {reason}") from None
    raise SystemExit("GIGBOT kept answering 429, too many requests")


def main():
    file = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / "posts.json"
    if not file.exists():
        raise SystemExit(f"{file} does not exist yet")
    # Skip a file that was already sent. Resending it would make a stopped feeder routine look alive.
    marker, stamp = OUT / ".last_sent", f"{file.resolve()}|{file.stat().st_mtime_ns}"
    if marker.exists() and marker.read_text(encoding="utf-8") == stamp and "--again" not in sys.argv:
        raise SystemExit(0)
    env = read_env()
    url, key = env.get("GIGBOT_URL", "").rstrip("/"), env.get("GIGBOT_PASTE_KEY", "")
    if not (url and key):
        raise SystemExit("Set GIGBOT_URL and GIGBOT_PASTE_KEY in .env")
    try:
        posts = json.loads(file.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        raise SystemExit(f"{file.name} is not valid JSON, maybe still being written: {e}") from None
    if not isinstance(posts, list):
        raise SystemExit(f"{file.name} must hold a JSON list")
    totals = Counter()
    for i, post in enumerate(posts):
        if i:
            time.sleep(1.1)  # GIGBOT allows 60 a minute
        try:
            answer = send(url + "/api/paste", key, post)
        except (OSError, ValueError) as e:
            raise SystemExit(f"Cannot reach GIGBOT at {url}: {e}") from None
        totals[answer["status"]] += 1
        title = post.get("title", "") if isinstance(post, dict) else ""
        say(f"{answer['status']:<10} {answer['reason']:<28} {str(title)[:70]}")
    say(", ".join(f"{s} {totals[s]}" for s in ("added", "duplicate", "filtered", "error")))
    OUT.mkdir(exist_ok=True)
    marker.write_text(stamp, encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if e.code:
            say(f"STOPPED: {e.code}")
            sys.exit(1)
