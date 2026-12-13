"""Builds freelancer.json, shaped like the real API reply. NOW is frozen in the test too."""
import json
from pathlib import Path

NOW = 1_797_150_000


def project(id, title, bids, low, high, rate=1.0, code="USD", type="fixed", hours=1, **extra):
    return {"id": id, "title": title, "status": "active", "seo_url": f"python/{id}", "language": "en",
            "currency": {"code": code, "exchange_rate": rate}, "description": f"Details for {title}", "type": type,
            "budget": {"minimum": low, "maximum": high}, "bid_stats": {"bid_count": bids, "bid_avg": 50.0},
            "time_submitted": NOW - int(hours * 3600), **extra}


PROJECTS = [
    project(1, "Fix Python scraper", 3, 30.0, 150.0),
    project(2, "Excel cleanup", 25, 2500.0, 12500.0, rate=0.010826, code="INR"),
    project(3, "Website bug", 26, 30.0, 250.0),
    project(4, "Python hourly", 1, 100.0, 400.0, rate=0.010826, code="INR", type="hourly"),
    project(5, "Data job with no budget", 0, None, None),
    project(6, "Old SQL job", 2, 30.0, 60.0, hours=7),
    project(7, "Python sin ingles", 1, 30.0, 60.0, language="es"),
    project(8, "API job, bids unknown", 0, 500.0, 900.0, bid_stats=None),
    project(9, "Java hourly", 4, 20.0, None, type="hourly"),
    {"id": 10, "language": "en", "status": "active"},
]

if __name__ == "__main__":
    Path(__file__).with_name("freelancer.json").write_text(
        json.dumps({"status": "success", "result": {"projects": PROJECTS, "total_count": len(PROJECTS)}}, indent=1))
