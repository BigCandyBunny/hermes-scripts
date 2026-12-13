#!/home/leif/projects/hermes/hermes-agent-next/venv/bin/python
"""Topic news digest — fetch with a script, curate with ONE model call.

The shebang is pinned to the gateway's venv, not `env python3`: system python
on vm-225 has no `anthropic`. Same interpreter the systemd unit runs. If it
ever moves, the import fails inside curate() and the run degrades to raw
headlines naming the error — it does not fall silent.

Installed on vm-225 at $HERMES_HOME/scripts/, run weekdays by:

    export HERMES_HOME=/home/leif/projects/hermes   # NOT the CLI default
    hermes cron create '0 18 * * 1-5' --no-agent \
      --script hermes_news_digest.py --deliver telegram:<chat_id>

Replaces the agent-loop job of the same name, which cost ~27 API calls and
~410k cache reads per run — roughly $13/month, ~70% of Hermes' model spend.
Ten of those calls did no work at all: `approvals.cron_mode: deny` with an
empty `command_allowlist` refused every `curl … | python` and `curl … >file`
the agent tried, each refusal a full round trip, after which the agent routed
around the denial by writing scratch files and reading them back. The fetching
never needed a model. Only the curation does, and that is one call.

Dedupe is done here, against a state file, because the agent's memory tool
returns "Memory is not available" (`memory.provider` is unset in config.yaml),
so the old prompt's "dedupe against previous runs" instruction was inert.

Silence discipline, same as hermes-watchdog-digest.sh: --no-agent treats EMPTY
stdout as "say nothing". That is used for exactly one case — a successful run
with no new items. Every failure speaks, because a broken digest and a quiet
news day must never look the same on the phone.

Author: Leif Naess
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import NamedTuple

HERMES_HOME = Path(os.environ.get("HERMES_HOME", "/home/leif/projects/hermes"))
STATE = Path(os.environ.get("NEWS_DIGEST_STATE",
                            Path.home() / ".hermes" / "news-digest-seen.json"))

QUERIES = ["AI", "GPT", "Anthropic", "OpenAI", "Google AI"]
WINDOW_HOURS = int(os.environ.get("NEWS_DIGEST_WINDOW_HOURS", "26"))
MIN_POINTS = int(os.environ.get("NEWS_DIGEST_MIN_POINTS", "20"))
CANDIDATES = 25          # what the model sees; ~1.5k tokens
SEEN_DAYS = 21           # long enough that a story cannot resurface as "new"
MAX_BULLETS = 5
# Curation moved off Anthropic on 2026-08-14. The ANTHROPIC_API_KEY hit its
# configured spend cap -- "You have reached your specified API usage limits. You
# will regain access on 2026-09-01" -- and every run since 2026-08-12 fell back
# to raw headlines. OpenRouter is where the rest of the estate already routes
# (aios SUMMARIZE/CONTEXT_SCAN, and Hermes' own fallback chain), so this follows
# it rather than inventing a third answer. Set NEWS_DIGEST_PROVIDER=anthropic to
# go back once the cap resets; MODEL follows the provider unless overridden.
PROVIDER = os.environ.get("NEWS_DIGEST_PROVIDER", "openrouter")
DEFAULT_MODELS = {"anthropic": "claude-sonnet-5", "openrouter": "anthropic/claude-haiku-5.5"}
# .get, not [PROVIDER]: a KeyError here fires at IMPORT, before main() exists to
# catch it, and a traceback on stderr with empty stdout is read by --no-agent as
# "say nothing". A typo in the provider name would silence the digest instead of
# reporting it. curate() raises for an unknown provider, where main() turns it
# into a spoken failure.
MODEL = os.environ.get("NEWS_DIGEST_MODEL") or DEFAULT_MODELS.get(PROVIDER, "")
TIMEOUT = 20
# Reasoning models spend part of the output budget before writing any text:
# glm-5.2 used 590 of 800 on 2026-12-10, and on some evenings all of it. 4000
# leaves room for both; a run still costs well under a cent.
MAX_TOKENS = 4000
TRUNCATED = {"length", "max_tokens"}


class Item(NamedTuple):
    id: str
    title: str
    url: str
    points: int
    ts: int


# --- pure logic ------------------------------------------------------------

def parse_hits(payload: dict) -> list[Item]:
    """Algolia hits -> Items. Text posts carry url: null; they get the HN
    permalink rather than being dropped, because the thread is often the news."""
    items: list[Item] = []
    for h in payload.get("hits") or []:
        title = (h.get("title") or "").strip()
        if not title:
            continue
        oid = str(h.get("objectID", ""))
        items.append(Item(
            id=oid,
            title=title,
            url=h.get("url") or f"https://news.ycombinator.com/item?id={oid}",
            points=int(h.get("points") or 0),
            ts=int(h.get("created_at_i") or 0),
        ))
    return items


def dedupe(items: list[Item], seen: dict[str, int]) -> list[Item]:
    """Drop anything sent before, and the same story arriving from two queries."""
    out: list[Item] = []
    urls: set[str] = set()
    for i in items:
        if i.id in seen or i.url in urls:
            continue
        urls.add(i.url)
        out.append(i)
    return out


def prune_seen(seen: dict[str, int], now: int, days: int) -> dict[str, int]:
    cutoff = now - days * 86_400
    return {k: v for k, v in seen.items() if v >= cutoff}


def select(items: list[Item], limit: int) -> list[Item]:
    return sorted(items, key=lambda i: (-i.points, -i.ts))[:limit]


def completion_text(text: str | None, finish_reason: str | None) -> str:
    """Model reply -> its text, or raise if the reply cannot be trusted.

    A reply cut off at the token limit ("length" on OpenRouter, "max_tokens" on
    Anthropic) or an empty one is a failed curation, never a quiet news day.
    Raising sends main() down the raw-headlines path, which speaks. Only an
    explicit NOTHING may become silence, and that is render()'s decision.

    Author: Leif Naess
    """
    if finish_reason in TRUNCATED:
        raise RuntimeError(f"curator reply cut off (finish_reason={finish_reason})")
    if not (text or "").strip():
        raise RuntimeError(f"curator reply was empty (finish_reason={finish_reason})")
    return text or ""


def render(text: str) -> str:
    """Model output -> what goes to Telegram, or '' to stay silent.

    Only a whole response of NOTHING is silence; a bullet that happens to
    contain the word must survive, or a real headline gets swallowed."""
    body = (text or "").strip()
    if not body or body.strip().lower() == "nothing":
        return ""
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    bullets = [ln for ln in lines if ln.startswith(("-", "•", "*"))]
    return "\n".join((bullets or lines)[:MAX_BULLETS])


# --- io --------------------------------------------------------------------

def load_seen() -> dict[str, int]:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save_seen(seen: dict[str, int]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(seen))
    tmp.replace(STATE)


def fetch(query: str, cutoff: int) -> list[Item]:
    url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode({
        "query": query,
        "tags": "story",
        "hitsPerPage": 30,
        "numericFilters": f"created_at_i>{cutoff},points>{MIN_POINTS}",
    })
    req = urllib.request.Request(url, headers={"User-Agent": "hermes-news-digest/1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return parse_hits(json.load(r))


def api_key(name: str = "ANTHROPIC_API_KEY") -> str:
    """Read HERMES_HOME/.env line-wise. Do NOT shell-source it: one line has a
    space before '=' and `.` dies on it."""
    if os.environ.get(name):
        return os.environ[name]
    for line in (HERMES_HOME / ".env").read_text().splitlines():
        k, _, v = line.partition("=")
        if k.strip() == name:
            return v.strip().strip("'\"")
    raise RuntimeError(f"{name} not found in {HERMES_HOME}/.env")


PROMPT = """You are curating a short evening news digest on AI and technology.

Below are today's candidate stories, already deduplicated against everything
sent in previous runs. Pick at most {n} that a technically sophisticated reader
would actually want to know about, and drop funding-round noise, opinion pieces
and rehashes.

Reply with ONLY the bullets, one line each, in the form:
- <one clause saying what happened> <url>

If none of the candidates are worth sending, reply with exactly: NOTHING

Candidates:
{candidates}"""


def curate(items: list[Item]) -> str:
    """One model call. Raises on any failure -- main() turns that into raw
    headlines naming the error, so a broken curator never falls silent."""
    listing = "\n".join(f"- {i.title} ({i.points} pts) {i.url}" for i in items)
    prompt = PROMPT.format(n=MAX_BULLETS, candidates=listing)

    if PROVIDER == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key=api_key("ANTHROPIC_API_KEY"))
        msg = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
        text = "".join(b.text for b in msg.content if b.type == "text")
        return completion_text(text, msg.stop_reason)

    if PROVIDER == "openrouter":
        import openai

        client = openai.OpenAI(
            api_key=api_key("OPENROUTER_API_KEY"),
            base_url="https://openrouter.ai/api/v1",
        )
        msg = client.chat.completions.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
        choice = msg.choices[0]
        return completion_text(choice.message.content, choice.finish_reason)

    raise RuntimeError(f"NEWS_DIGEST_PROVIDER={PROVIDER!r} is not one of "
                       f"{sorted(DEFAULT_MODELS)}")


# --- main ------------------------------------------------------------------

def main() -> int:
    now = int(time.time())
    cutoff = now - WINDOW_HOURS * 3600

    raw: list[Item] = []
    errors: list[str] = []
    for q in QUERIES:
        try:
            raw.extend(fetch(q, cutoff))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            errors.append(f"{q}: {exc}")

    # Every source failing is an outage, not a quiet news day. Say so.
    if errors and not raw:
        print("*News digest: NO SOURCE REACHABLE*\n")
        for e in errors:
            print(f"• {e}")
        return 0

    seen = prune_seen(load_seen(), now, SEEN_DAYS)
    fresh = select(dedupe(raw, seen), CANDIDATES)
    if not fresh:
        save_seen(seen)
        return 0                      # the one legitimate silence

    try:
        body = render(curate(fresh))
    except Exception as exc:          # noqa: BLE001 — any failure must speak
        top = select(fresh, MAX_BULLETS)
        print(f"*News digest: curation failed, raw top {len(top)}*")
        print(f"({type(exc).__name__}: {exc})\n")
        for i in top:
            print(f"- {i.title} {i.url}")
        # Save on this path too. The reader HAS seen these -- they are in the
        # message above -- so not recording them repeats the same stories every
        # evening for as long as curation stays broken, which is exactly when the
        # digest is least able to tell you it is repeating itself.
        #
        # It also disabled the estate watchdog's only proof that this script
        # still runs: that check reads this state file's mtime, and this branch
        # left it frozen. Observed 2026-08-14 -- stale 69h while the scheduler
        # reported last_status: ok for every run in between.
        save_seen(seen | {i.id: now for i in fresh})
        return 0

    # Mark every candidate the model saw, not just the ones it picked: an item
    # rejected today is stale tomorrow, and resurfacing it is the repetition
    # this dedupe exists to stop.
    save_seen(seen | {i.id: now for i in fresh})

    if body:
        print(body)
        if errors:
            print(f"\n_({len(errors)} of {len(QUERIES)} queries failed)_")
    return 0


if __name__ == "__main__":
    sys.exit(main())
