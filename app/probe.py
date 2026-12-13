"""Tests every source and prints what it found: python -m app.probe [--reddit]"""
import sys
import time

from app import config, filters
from app.sources import SOURCES, base
from app.sources.reddit import FETCHERS


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = config.load()
    base.SAVE_DIR = config.ROOT / "probe_out"
    chain = cfg.sources.reddit.chain
    routes = [(n, f if n in chain else None) for n, f in FETCHERS.items()]
    if "--reddit" not in sys.argv:
        routes += [r for name, get in SOURCES.items() if name != "reddit" for r in get(cfg)]
    now, seen = int(time.time()), []
    print(f"{'ROUTE':<12}{'RESULT':<14}{'POSTS':>6}{'MATCHED':>9}  DETAIL", flush=True)
    for name, fetch in routes:
        posts, result, detail = [], "WORKS", ""
        if fetch is None:
            result, detail = "OFF", "not in chain"
        else:
            try:
                posts = fetch(cfg)
            except base.SourceError as e:
                result, detail = {"failing": "DOWN"}.get(e.status, e.status.upper()), str(e)
        checked = [(p, filters.check(p, cfg, now)) for p in posts]
        seen += checked
        print(f"{name:<12}{result:<14}{len(posts):>6}{sum(not r for _, r in checked):>9}  {detail}", flush=True)
    print()
    for p, reason in sorted(seen, key=lambda x: (x[1] or "", -x[0].posted_at)):
        age = f"{(now - p.posted_at) / 3600:.1f}h"
        print(f"{reason or 'MATCH':<14}{age:>6}  {p.label:<12} {' '.join(p.tags):<8} {p.source_pay:<22} "
              f"+{p.bonus:<3} {p.title[:60]}")
        if not reason:
            print(f"{'':<22}{p.url}")


if __name__ == "__main__":
    main()
