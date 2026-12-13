"""GIGBOT must never write to Reddit or Freelancer. This fails if code for it ever appears."""
import re

from app.config import ROOT


def test_no_write_endpoints():
    bad = re.compile(r"/api/(comment|submit|compose|vote|subscribe|editusertext|del)\b|praw|grant_type.{0,6}password"
                     r"|/bids/|freelancer\.com/api/(?!projects/0\.1/projects/active)")
    files = [f for folder in ("app", "tools") for f in (ROOT / folder).rglob("*") if f.suffix in (".py", ".js", ".html")
             and f.name != "htmx.min.js"]
    assert len(files) > 20
    assert [f.name for f in files if bad.search(f.read_text(encoding="utf-8"))] == []
