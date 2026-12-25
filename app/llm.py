"""Claude calls: screening with Haiku, drafts with Opus. Every call is budgeted and logged."""
import json
import sys
import threading

import anthropic

from app import config, db, prompts, text
from app.kinds import KINDS
from app.filters import keyword_re

LOCK = threading.Lock()  # one call at a time, so two calls cannot both pass the budget check
SCREEN_TOKENS, DRAFT_TOKENS = 2000, 4000
SCREEN_SCHEMA = {
    "type": "object",
    "properties": {"fit": {"type": "boolean"}, "score": {"type": "integer"},
                   "reason": {"type": "string"}, "pay": {"type": "string"}},
    "required": ["fit", "score", "reason", "pay"],
    "additionalProperties": False,
}


class BudgetExceeded(Exception):
    pass


class Unavailable(Exception):
    """The API could not answer, so stop for now.

    bad_request: this gig may be the cause. needs_owner: it will not fix itself, such as a bad key.
    """

    def __init__(self, message, bad_request=False, needs_owner=False):
        super().__init__(message)
        self.bad_request, self.needs_owner = bad_request, needs_owner


class Refused(Exception):
    pass


def make_client():
    key = config.secret("ANTHROPIC_API_KEY")
    if not key:
        raise Unavailable("no ANTHROPIC_API_KEY", needs_owner=True)
    # No SDK retries: a hidden retry would be a cost we never logged. The next scan is the retry.
    return anthropic.Anthropic(api_key=key, max_retries=0, timeout=60)


def cost(cfg, model, tokens_in, tokens_out):
    price_in, price_out = cfg.llm.prices[model]
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


def _call(cfg, purpose, gig_id, model, system, user, max_tokens, output_config):
    """Returns the reply text, or None if it was cut off or empty."""
    with LOCK:
        tokens_in = (len(system) + len(user)) // 2 + 500
        worst = cost(cfg, model, tokens_in, max_tokens)
        if db.month_spend(cfg) + worst > cfg.llm.monthly_budget_usd:
            raise BudgetExceeded("monthly budget reached")
        client = make_client()
        try:
            reply = client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                           messages=[{"role": "user", "content": user}], output_config=output_config)
        except anthropic.APIConnectionError as e:  # includes timeouts
            if type(e.__cause__).__name__ in ("ConnectError", "ConnectTimeout"):  # never reached the API
                db.log_call(gig_id, purpose, model, 0, 0, 0, error="offline")
            else:
                db.log_call(gig_id, purpose, model, tokens_in, max_tokens, worst, True, type(e).__name__)
            raise Unavailable(type(e).__name__) from None
        except anthropic.APIStatusError as e:
            db.log_call(gig_id, purpose, model, 0, 0, 0, error=f"HTTP {e.status_code}")
            raise Unavailable(f"HTTP {e.status_code}: {str(e)[:200]}", e.status_code == 400,
                              e.status_code in (400, 401, 403, 404)) from None
        used, stop = reply.usage, reply.stop_reason
        db.log_call(gig_id, purpose, model, used.input_tokens, used.output_tokens,
                    cost(cfg, model, used.input_tokens, used.output_tokens),
                    error=stop if stop in ("refusal", "max_tokens") else None)
    if stop == "refusal":
        raise Refused(purpose)
    if stop == "max_tokens":
        return None
    return next((b.text for b in reply.content if b.type == "text"), None)


def post_block(gig, cfg, author=False):
    def clean(value):
        return str(value or "").replace("<", "(").replace(">", ")")

    parts = [f"<source>{clean(gig['label'])}</source>"]
    if author:
        parts.append(f"<author>{clean(gig['author'])}</author>")
    parts += [f"<title>{clean(gig['title'])}</title>",
              f"<listed_pay>{clean(gig['source_pay']) or 'not listed'}</listed_pay>",
              f"<body>\n{clean(gig['body'])[:cfg.llm.body_char_limit]}\n</body>"]
    return "<post>\n" + "\n".join(parts) + "\n</post>"


def parse_screen(raw):
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or type(data.get("fit")) is not bool or type(data.get("score")) is not int \
            or not isinstance(data.get("reason"), str) or not isinstance(data.get("pay"), str):
        return None
    return {"fit": data["fit"], "score": max(0, min(100, data["score"])),
            "reason": text.strip_dashes(data["reason"])[:200], "pay": data["pay"].strip()[:20]}


def screen(gig, cfg):
    """{fit, score, reason, pay}, or None if the answer was unusable."""
    result = parse_screen(_call(
        cfg, "screen", gig.get("id"), cfg.llm.screen_model, prompts.SCREEN, post_block(gig, cfg), SCREEN_TOKENS,
        {"effort": "low", "format": {"type": "json_schema", "schema": SCREEN_SCHEMA}}))
    if result:
        result["score"] = min(100, result["score"] + (gig.get("bonus") or 0))
    return result


def best_proof(gig, cfg):
    """The portfolio entry whose words match this job most, or None."""
    job = f"{gig['title']}\n{gig['body']}"
    hits = [(sum(bool(keyword_re([word]).search(job)) for word in p["fits"]), p) for p in cfg.portfolio if p["url"]]
    count, proof = max(hits, key=lambda hit: hit[0], default=(0, None))
    return proof if count else None


def draft(gig, cfg, previous=None):
    """The finished message for this gig's kind, or None if the draft was unusable."""
    kind = KINDS[gig["kind"]]
    user = post_block(gig, cfg, author=True)
    if previous:
        user += f"\n\nWrite a clearly different version from this one:\n<previous>\n{previous}\n</previous>"
    raw = _call(cfg, "draft", gig.get("id"), cfg.llm.draft_model, kind.prompt, user,
                DRAFT_TOKENS, {"effort": "medium"})
    if not raw:
        return None
    return text.assemble(raw, cfg.offer, best_proof(gig, cfg) if kind.proof else None, "\n" if kind.proof else " ")


def main():
    if len(sys.argv) != 3 or sys.argv[1] != "--try":
        sys.exit("Usage: python -m app.llm --try tests/fixtures/sample_dm.json")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = config.load()
    with open(sys.argv[2], encoding="utf-8") as f:
        gig = json.load(f)
    before = db.month_spend(cfg)
    try:
        result = screen(gig, cfg)
        print(json.dumps(result, indent=2))
        if result and result["fit"] and KINDS[gig["kind"]].prompt:
            print("\n" + str(draft(gig, cfg)))
    except BudgetExceeded:
        print("budget hit, no call made")
    except (Unavailable, Refused) as e:
        print(f"{type(e).__name__}: {e}")
    spent = db.month_spend(cfg)
    print(f"\ncost ${spent - before:.4f}, this month ${spent:.4f} of ${cfg.llm.monthly_budget_usd:.2f}")


if __name__ == "__main__":
    main()
