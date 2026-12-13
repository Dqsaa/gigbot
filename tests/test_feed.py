"""Runs tools/feed.py against a tiny local server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools import feed


@pytest.fixture
def gigbot(tmp_path, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        answers, got = [], []

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            self.got.append((self.path, self.headers["X-Gigbot-Key"], json.loads(body)))
            code, reply = self.answers.pop(0) if self.answers else (200, '{"status": "added", "reason": "ok"}')
            self.send_response(code)
            self.send_header("Retry-After", "3")
            self.end_headers()
            self.wfile.write(reply.encode())

        def log_message(self, *args):
            pass
    Handler.answers, Handler.got = [], []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.waits = []
    monkeypatch.setattr(feed, "ROOT", tmp_path)
    monkeypatch.setattr(feed, "OUT", tmp_path / "feed_out")
    monkeypatch.setattr(feed.time, "sleep", Handler.waits.append)
    monkeypatch.setattr(feed.sys, "argv", ["feed.py"])
    (tmp_path / ".env").write_text(f"# note\nGIGBOT_URL=http://127.0.0.1:{server.server_port}/\nGIGBOT_PASTE_KEY='k'\n")
    (tmp_path / "feed_out").mkdir()
    Handler.file = tmp_path / "feed_out/posts.json"
    Handler.file.write_text(json.dumps([{"title": "café 1"}, {"title": "2"}]), encoding="utf-8")
    yield Handler
    server.shutdown()
    server.server_close()


def test_sends_once_per_file(gigbot, capsys):
    feed.main()
    assert [g[2]["title"] for g in gigbot.got] == ["café 1", "2"]
    assert gigbot.got[0][:2] == ("/api/paste", "k") and gigbot.waits == [1.1]
    assert "added 2, duplicate 0, filtered 0, error 0" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        feed.main()
    assert e.value.code == 0 and len(gigbot.got) == 2


def test_rate_limit_waits_and_one_bad_post_is_skipped(gigbot, capsys):
    gigbot.answers += [(429, "{}"), (422, '{"status": "error", "reason": "sub: bad"}')]
    feed.main()
    assert gigbot.waits == [3, 1.1] and "added 1, duplicate 0, filtered 0, error 1" in capsys.readouterr().out


@pytest.mark.parametrize("code, reply, message", [
    (404, "Not found", "GIGBOT's address"), (500, "oops", "GIGBOT's address"),
    (401, '{"status": "error", "reason": "wrong key"}', "wrong key"), (200, "<html>", "Cannot reach"),
])
def test_failures_keep_the_file_for_next_time(gigbot, code, reply, message):
    gigbot.answers.append((code, reply))
    with pytest.raises(SystemExit, match=message):
        feed.main()
    feed.main()  # not marked as sent, so this sends everything
    assert len(gigbot.got) == 3


def test_half_written_file(gigbot):
    gigbot.file.write_text('[{"title": "a"')
    with pytest.raises(SystemExit, match="still being written"):
        feed.main()
