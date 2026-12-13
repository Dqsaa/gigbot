"""Option c: logged-out headless Chromium. Off unless "browser" is in sources.reddit.chain.

Never logs in, clicks or types, and never tries to get past a CAPTCHA. Selectors are unconfirmed,
because Reddit only ever served a CAPTCHA page.
"""
import random
from datetime import datetime

from app.sources import base

READ_POSTS = """els => els.map(e => ({
  id: e.id, title: e.getAttribute('post-title'), author: e.getAttribute('author'),
  link: e.getAttribute('permalink'), at: e.getAttribute('created-timestamp'),
  body: e.querySelector('[slot="text-body"]')?.innerText || ''}))"""


def check_blocked(title, url):
    if "prove your humanity" in title.lower() or "/login" in url:
        raise base.SourceBlocked("CAPTCHA or login page")


def to_posts(rows, sub):
    return [base.reddit_post(r["id"], sub, r["title"], r["body"], r["author"],
                             "https://www.reddit.com" + r["link"], datetime.fromisoformat(r["at"]).timestamp())
            for r in rows if r["id"] and r["title"] and r["link"] and r["at"]]


def fetch(cfg):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise base.SourceUnconfigured("playwright is not installed") from None
    reddit, posts = cfg.sources.reddit, []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font")
                           else r.continue_())
                for i, sub in enumerate(reddit.subs):
                    if i:
                        base.sleep(random.uniform(reddit.delay_min_seconds, reddit.delay_max_seconds))
                    page.goto(f"https://www.reddit.com/r/{sub}/new/", wait_until="domcontentloaded", timeout=45000)
                    check_blocked(page.title(), page.url)
                    page.wait_for_selector("shreddit-post", timeout=15000)
                    posts += to_posts(page.eval_on_selector_all("shreddit-post", READ_POSTS), sub)
            finally:
                browser.close()
    except Error as e:
        raise base.SourceDown(str(e).splitlines()[0]) from None
    if not posts:
        raise base.SourceDown("no posts found")
    return posts
