import shutil
import socket

import pytest

from app import config


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Temporary config and database, no secrets, no network."""
    cfg_file = tmp_path / "config.toml"
    shutil.copy(config.ROOT / "config.example.toml", cfg_file)
    monkeypatch.setenv("GIGBOT_CONFIG", str(cfg_file))
    monkeypatch.setenv("GIGBOT_DB", str(tmp_path / "test.db"))
    for name in ("GIGBOT_PASTE_KEY", "ANTHROPIC_API_KEY", "DISCORD_WEBHOOK_URL", "DASHBOARD_PIN",
                 "SESSION_SECRET", "REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET"):
        monkeypatch.setenv(name, "")
    real = socket.socket.connect

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"test tried to reach {address}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture
def cfg():
    return config.load()
