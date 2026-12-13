"""Registry of pull sources.

Each entry is a function `routes(cfg)` returning [(route_name, fetch)], best route first.
`fetch(cfg)` returns a list of Post or raises a SourceError. The scanner uses the first route
that works. Most sources have exactly one route.
"""
from app.sources import freelancer, reddit

SOURCES = {
    "reddit": reddit.routes,
    "freelancer": freelancer.routes,
}
