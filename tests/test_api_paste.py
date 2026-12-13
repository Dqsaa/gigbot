import json
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import db, llm, main

KEY = "test-key"


@pytest.fixture
def kicked(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "kick_processing", lambda: calls.append(1))
    return calls


@pytest.fixture
def api(monkeypatch, kicked):
    """A PC on the home network, with no PIN."""
    monkeypatch.setenv("GIGBOT_PASTE_KEY", KEY)
    main._paste_times.clear()
    return TestClient(main.app, client=("192.168.1.20", 5000), base_url="http://192.168.1.50:8080")


def post(n=1, **kw):
    return {"url": f"https://www.reddit.com/r/forhire/comments/1ab{n}/slug/", "title": "[Hiring] Python scraper",
            "body": "Fix it", "author": f"user{n}", "sub": "forhire"} | kw


def send(api, data, key=KEY):
    return api.post("/api/paste", json=data, headers={"X-Gigbot-Key": key} if key is not None else {})


def test_added(api, kicked):
    r = send(api, post(author="u/client", sub="r/forhire"))
    assert (r.status_code, r.json()) == (200, {"status": "added", "reason": "queued for screening"})
    row = db.gig(1)
    assert (row["source"], row["source_id"], row["kind"], row["label"], row["author"]) == \
        ("reddit", "t3_1ab1", "dm", "r/forhire", "client")
    assert kicked == [1] and db.health()["feeder"]["last_ok_at"]


def test_duplicates(api, kicked):
    send(api, post())
    other_link = post(url="https://old.reddit.com/r/forhire/comments/1AB1?utm=x")
    assert send(api, other_link).json() == {"status": "duplicate", "reason": "same post id"}
    assert send(api, post(2, author="USER1", sub="hiring")).json() == \
        {"status": "duplicate", "reason": "cross post of gig 1"}
    assert kicked == [1]


def test_filtered(api, kicked):
    assert send(api, post(title="[For Hire] Python dev")).json() == {"status": "filtered", "reason": "no tag"}
    assert send(api, post(2, title="[Hiring] Dog walker")).json()["reason"] == "no keyword"
    assert send(api, post(3, posted_at=int(time.time()) - 73 * 3600)).json()["reason"] == "too old"
    assert send(api, post(1)).json()["status"] == "duplicate"  # seen before, even though filtered
    assert kicked == []


def test_key(api, monkeypatch):
    for key in ("wrong", "", None):
        assert send(api, post(), key).status_code == 401
    assert send(api, post(), "é".encode("latin-1")).status_code == 401
    monkeypatch.setenv("GIGBOT_PASTE_KEY", "")
    assert send(api, post(), "").status_code == 503
    assert db.gig(1) is None


@pytest.mark.parametrize("change", [
    {"url": "https://evil.com/r/x/comments/1ab/"}, {"url": "http://www.reddit.com/r/x/comments/1ab/"},
    {"url": "https://notreddit.com/comments/1ab/"}, {"url": "https://www.reddit.com/r/forhire/"},
    {"url": "javascript:alert(1)"}, {"title": " "}, {"title": "x" * 301}, {"title": None}, {"author": ""},
    {"sub": "../etc"}, {"posted_at": "yesterday"}, {"posted_at": 5}, {"posted_at": "nan"}, {"body": 5},
])
def test_bad_fields(api, change):
    r = send(api, post(**change))
    assert r.status_code == 422 and r.json()["status"] == "error", r.text
    assert next(iter(change)) in r.json()["reason"]


def test_bad_bodies(api):
    headers = {"X-Gigbot-Key": KEY}
    assert api.post("/api/paste", content=b"nope", headers=headers).status_code == 422
    assert api.post("/api/paste", content=b"[]", headers=headers).status_code == 422
    assert send(api, post(body="x" * 100_001)).status_code == 413
    assert api.post("/api/paste", content=iter([b"{}"]), headers=headers).status_code == 413  # no length given


def test_times(api):
    hour_ago = int(time.time()) - 3600
    iso = datetime.fromtimestamp(hour_ago, timezone.utc).isoformat().replace("+00:00", "Z")
    for i, when in enumerate([hour_ago, str(hour_ago), iso, iso.rstrip("Z")], 1):
        assert send(api, post(i, posted_at=when)).json()["status"] == "added"
        assert db.gig(i)["posted_at"] == hour_ago
    send(api, post(8))
    send(api, post(9, posted_at=int(time.time()) + 9999))  # a future time is treated as now
    assert all(abs(db.gig(i)["posted_at"] - time.time()) < 5 for i in (5, 6))


def test_rate_limit(api):
    codes = [send(api, post(i, title="x")).status_code for i in range(61)]
    assert codes == [200] * 60 + [429]
    r = send(api, post())
    assert 1 <= int(r.headers["retry-after"]) <= 61 and r.json()["status"] == "error"
    other = TestClient(main.app, client=("192.168.1.21", 5000))
    assert send(other, post()).status_code == 200


def test_never_calls_claude_in_the_request(api, monkeypatch):
    monkeypatch.setattr(llm, "make_client", lambda: pytest.fail("called Claude"))
    assert send(api, post()).json()["status"] == "added"
    assert db.gig(1)["status"] == "matched"


def test_sample_file(api):
    sample = json.loads((main.config.ROOT / "tests/fixtures/feed_sample.json").read_text(encoding="utf-8"))
    assert [send(api, p).json()["status"] for p in sample] == ["added", "duplicate", "filtered", "filtered", "added"]
