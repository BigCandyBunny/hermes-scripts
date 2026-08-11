"""Tests for the Topic news digest's pure logic.

Everything network- or model-facing is deliberately excluded: what is worth
testing here is the part that decided 27 API calls were necessary — parsing,
deduping, and the rule that decides between speaking and staying silent.
"""

from __future__ import annotations

import hermes_news_digest as nd

# --- parse_hits ------------------------------------------------------------


def test_parse_hits_maps_the_fields_we_use():
    payload = {
        "hits": [
            {
                "objectID": "1",
                "title": "A model ships",
                "url": "https://example.com/a",
                "points": 91,
                "created_at_i": 1000,
            }
        ]
    }
    items = nd.parse_hits(payload)
    assert items == [
        nd.Item(
            id="1",
            title="A model ships",
            url="https://example.com/a",
            points=91,
            ts=1000,
        )
    ]


def test_parse_hits_falls_back_to_the_hn_permalink_when_url_is_null():
    """Ask HN and text posts carry url: null. Dropping them would lose the
    discussion threads, which are often the actual news."""
    payload = {
        "hits": [
            {
                "objectID": "42",
                "title": "Ask HN: ...",
                "url": None,
                "points": 30,
                "created_at_i": 1000,
            }
        ]
    }
    assert nd.parse_hits(payload)[0].url == "https://news.ycombinator.com/item?id=42"


def test_parse_hits_skips_hits_with_no_title():
    payload = {
        "hits": [
            {
                "objectID": "1",
                "title": None,
                "url": "u",
                "points": 5,
                "created_at_i": 1,
            },
            {
                "objectID": "2",
                "title": "Real",
                "url": "u2",
                "points": 5,
                "created_at_i": 1,
            },
        ]
    }
    assert [i.id for i in nd.parse_hits(payload)] == ["2"]


def test_parse_hits_tolerates_a_response_with_no_hits_key():
    assert nd.parse_hits({}) == []


# --- dedupe ----------------------------------------------------------------


def test_dedupe_drops_ids_seen_in_a_previous_run():
    items = [
        nd.Item("1", "old", "https://a", 10, 1),
        nd.Item("2", "new", "https://b", 10, 1),
    ]
    assert [i.id for i in nd.dedupe(items, {"1": 0})] == ["2"]


def test_dedupe_drops_the_same_url_twice_within_one_batch():
    """The 2026-08-10 run fetched the AIUC-1 page twice in consecutive calls.
    Two queries returning one story is the normal case, not an edge case."""
    items = [
        nd.Item("1", "AIUC-1 launches", "https://x.com/aiuc", 50, 1),
        nd.Item("2", "AIUC-1 launches (dup)", "https://x.com/aiuc", 50, 1),
    ]
    assert [i.id for i in nd.dedupe(items, {})] == ["1"]


def test_dedupe_keeps_order_and_returns_everything_when_nothing_is_seen():
    items = [nd.Item("1", "a", "https://a", 1, 1), nd.Item("2", "b", "https://b", 1, 1)]
    assert nd.dedupe(items, {}) == items


# --- prune_seen ------------------------------------------------------------


def test_prune_seen_drops_entries_older_than_the_window():
    seen = {"old": 0, "fresh": 100_000}
    assert nd.prune_seen(seen, now=100_000, days=1) == {"fresh": 100_000}


def test_prune_seen_keeps_an_entry_exactly_at_the_boundary():
    seen = {"edge": 100_000 - 86_400}
    assert nd.prune_seen(seen, now=100_000, days=1) == seen


# --- select ----------------------------------------------------------------


def test_select_ranks_by_points_and_caps_the_candidate_list():
    items = [nd.Item(str(n), f"t{n}", f"https://{n}", n, 1) for n in range(10)]
    picked = nd.select(items, limit=3)
    assert [i.points for i in picked] == [9, 8, 7]


# --- render ----------------------------------------------------------------


def test_render_keeps_at_most_five_bullets():
    text = "\n".join(f"- item {n}" for n in range(8))
    assert nd.render(text).count("\n- ") + 1 == 5


def test_render_strips_blank_lines_and_model_preamble():
    text = "Here is your digest:\n\n- one\n\n- two\n"
    assert nd.render(text) == "- one\n- two"


def test_render_returns_empty_for_the_silence_sentinel():
    """Empty stdout is how --no-agent means silence. Anything else speaks."""
    assert nd.render("NOTHING") == ""
    assert nd.render("  nothing  ") == ""


def test_render_returns_empty_for_empty_model_output():
    assert nd.render("") == ""


def test_render_passes_through_a_line_that_merely_contains_the_word_nothing():
    text = "- Nothing new from OpenAI, says report https://x/y"
    assert nd.render(text) == text
