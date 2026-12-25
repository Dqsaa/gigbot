"""What each kind of gig does. Drafting, Discord and both dashboards read this table."""
from collections.abc import Callable
from dataclasses import dataclass

from app import prompts, text


@dataclass(frozen=True)
class Kind:
    link_label: str  # Discord link text. {author} becomes the poster's name
    color: int  # Discord stripe
    prompt: str | None = None  # None means no drafted message
    finish: Callable = lambda raw, cfg: (raw or "").strip() or None
    noun: str = ""  # "REDO DM"
    tag: str = ""  # which of discord.tags the forum post gets
    silent_at_night: bool = False  # send during quiet hours without a sound, instead of waiting
    needs_min_score: bool = False  # drafted and sent to Discord only from discord.min_bid_score up
    proof: bool = False  # may hold a portfolio link. Never for Freelancer, which bans links
    to_person: bool = False  # action_url is the poster's profile, so Discord also shows the name and the post link


KINDS = {
    "dm": Kind("Message u/{author}", 0xFF2BD6, prompts.DM, lambda raw, cfg: text.finish_dm(raw), "DM",
               tag="reddit_dm", proof=True, to_person=True),
    "bid": Kind("Open project", 0x39FF14, prompts.BID, lambda raw, cfg: text.finish_bid(raw), "BID",
                tag="freelancer_bid", silent_at_night=True, needs_min_score=True),
    "apply": Kind("Apply here", 0x00E5FF, tag="apply"),
}


# Subs with their own rule about what to do before a DM. The owner does it by hand.
FIRST_STEPS = {"r/slavelabour": "FIRST comment $bid on the post, then send the DM."}


def first_step(gig):
    return FIRST_STEPS.get((gig["label"] or "").lower(), "")


# The lowest score of each rarity, in order.
RARITIES = {0: "Common", 60: "Uncommon", 75: "Rare", 85: "Epic", 90: "Legendary", 99: "Exotic"}


def rarity(score):
    return RARITIES[max(low for low in RARITIES if low <= (score or 0))]
