"""Shared builders for tests."""
import time
from types import SimpleNamespace

from app import db
from app.sources.base import Post, reddit_post


def reddit(n=1, title="[Hiring] Python scraper", author=None, age=60, **kw):
    author = f"user{n}" if author is None else author
    return reddit_post(f"t3_a{n}", "forhire", title, "Fix my scraper", author,
                       f"https://www.reddit.com/r/forhire/comments/a{n}/x/", int(time.time()) - age, **kw)


def bid(n=1, title="Python bid", **kw):
    url = f"https://www.freelancer.com/projects/p{n}"
    return Post("freelancer", str(n), "bid", "Freelancer", title, "Fix it", "", url, url, int(time.time()) - 60,
                tags=["4 BIDS"], **kw)


def fit(post, score=85, message="Hello there. Can I help?", **values):
    """Saves a post as a screened fit and returns the row."""
    gig_id = db.add(post, None, int(time.time()))[2]
    db.update(gig_id, status="new", score=score, reason="Good fit.", pay="$70", message=message, **values)
    return db.gig(gig_id)


def reply(text, stop="end_turn", tokens=(1000, 100)):
    """A Claude reply. A thinking block comes first, as on the real API."""
    return SimpleNamespace(stop_reason=stop, usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1]),
                           content=[SimpleNamespace(type="thinking", thinking=""),
                                    SimpleNamespace(type="text", text=text)])


class FakeClaude:
    """Stands in for the Anthropic client. answer(request) returns a reply or raises."""

    def __init__(self, answer):
        self.answer, self.requests = answer, []
        self.messages = self

    def create(self, **request):
        self.requests.append(request)
        return self.answer(request)
