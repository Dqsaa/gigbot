import pytest

from app import config


def test_example_loads(cfg):
    assert cfg.discord.min_bid_score == 80
    assert len(cfg.sources.freelancer.queries) == 10
    assert cfg.max_age_seconds("freelancer") == 6 * 3600
    assert cfg.max_age_seconds("paste") == 72 * 3600


def test_save_then_load_is_identical(cfg):
    cfg.filters.keywords = ['we"ird\\', "café", "sql"]
    cfg.sources.reddit.subs = ["forhire"]
    cfg.discord.tags.apply = "123456789012345678"
    cfg.sources.reddit_alerts.feeds = ["https://www.google.com/alerts/feeds/1/2"]
    cfg.portfolio = [{"name": 'A "scraper"', "url": "https://github.com/a/book-scraper", "fits": ["scrap*", "csv"]}]
    config.save(cfg)
    assert config.load() == cfg


def test_defaults_match_the_goal(cfg):
    for c in (cfg, config.Config()):
        assert not c.sources.freelancer.enabled and c.filters.min_hourly_usd == 0
    assert "slavelabour" in cfg.sources.reddit.subs


@pytest.mark.parametrize("change, name", [
    (lambda c: setattr(c.offer, "intro_price_usd", 0), "intro_price_usd"),
    (lambda c: setattr(c.offer, "delivery_days", 0), "delivery_days"),
    (lambda c: setattr(c, "portfolio", [{"name": "a", "url": "x"}]), "portfolio 1"),
    (lambda c: setattr(c, "portfolio", [{"name": "a", "url": "javascript:x", "fits": ["b"]}]), "portfolio 1: url"),
    (lambda c: setattr(c, "portfolio", [{"name": "a", "url": "", "fits": []}]), "portfolio 1: fits"),
    (lambda c: setattr(c.scan, "interval_minutes", 5), "interval_minutes"),
    (lambda c: setattr(c.scan, "timezone", "Mars/Base"), "timezone"),
    (lambda c: setattr(c.filters, "keywords", []), "keywords"),
    (lambda c: setattr(c.filters, "keywords", ["*"]), "keywords"),
    (lambda c: setattr(c.sources.freelancer, "queries", [""]), "queries"),
    (lambda c: setattr(c.sources.reddit, "subs", ["r/forhire"]), "subs"),
    (lambda c: setattr(c.sources.reddit, "chain", ["login"]), "chain"),
    (lambda c: setattr(c.sources.reddit_alerts, "feeds", ["https://www.reddit.com/r/forhire/new/.rss"]), "feeds"),
    (lambda c: setattr(c.sources.reddit_alerts, "feeds", [5]), "feeds"),
    (lambda c: setattr(c.llm, "monthly_budget_usd", -1.0), "monthly_budget_usd"),
    (lambda c: setattr(c.llm, "draft_model", "mystery"), "draft_model"),
    (lambda c: setattr(c.discord, "quiet_start", "25:00"), "quiet_start"),
    (lambda c: setattr(c.discord, "quiet_end", "8am"), "quiet_end"),
    (lambda c: setattr(c.discord, "min_bid_score", 101), "min_bid_score"),
    (lambda c: setattr(c.discord.tags, "apply", "Apply"), "discord.tags.apply"),
])
def test_bad_values_name_the_setting(cfg, change, name):
    change(cfg)
    with pytest.raises(config.ConfigError, match=name):
        config.save(cfg)
    config.load()  # the file on disk was not touched


@pytest.mark.parametrize("text, name", [
    ("[dm]\nphone = '1'", "dm.phone"), ("[dm]\ndaily_goal = 'two'", "dm.daily_goal"),
    ("[sources.myspace]\nenabled = true", "sources.myspace"), ("[dm", "config.toml"),
])
def test_bad_files(text, name):
    config.path().write_text(text)
    with pytest.raises(config.ConfigError, match=name):
        config.load()


def test_missing_file():
    config.path().unlink()
    with pytest.raises(config.ConfigError, match="config.example.toml"):
        config.load()
