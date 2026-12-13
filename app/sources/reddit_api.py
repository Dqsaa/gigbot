"""Option b: official API, app-only token, read only. Needs an app approved before Nov 2026."""
from app import config
from app.sources import base


def parse(data, sub):
    posts = []
    for child in data["data"]["children"]:
        p = child["data"]
        posts.append(base.reddit_post(p["name"], sub, p["title"], p.get("selftext", ""), p.get("author", ""),
                                      "https://www.reddit.com" + p["permalink"], p["created_utc"]))
    return posts


def fetch(cfg):
    from app.sources.reddit import each_sub

    key, secret = config.secret("REDDIT_CLIENT_ID"), config.secret("REDDIT_CLIENT_SECRET")
    if not (key and secret):
        raise base.SourceUnconfigured("no REDDIT_CLIENT_ID")
    with base.client(cfg.sources.reddit.user_agent) as http:
        token = base.get_json(http, "https://www.reddit.com/api/v1/access_token", method="POST",
                              auth=(key, secret), data={"grant_type": "client_credentials"}).get("access_token")
        if not token:
            raise base.SourceBlocked("no access token")

        def one(sub):
            data = base.get_json(http, f"https://oauth.reddit.com/r/{sub}/new",
                                 params={"limit": 25, "raw_json": 1}, headers={"Authorization": f"Bearer {token}"})
            try:
                return parse(data, sub)
            except (KeyError, TypeError) as e:
                raise base.SourceDown(f"unexpected reply: {e!r}") from None
        return each_sub(cfg, one)
