"""Tests for the lesson-history collector's pure logic.

The interesting part is title extraction: cron output files are the agent's own
prose, so the format is a convention the model follows, not a contract it is
bound by. Every fallback here exists so an off-format lesson still appears in
the history rather than silently vanishing from the curriculum.
"""

from __future__ import annotations

import hermes_lesson_history as lh

FULL = """# Cron Job: Daily learning drip

**Job ID:** d77296b45c30

## Prompt

Teach the user one bite-sized lesson about: Agentic AI.

## Response

**Lesson 8: Multi-Agent Orchestration — When Agents Team Up**

So far we've built a mental model of a single agent.
"""


def test_extract_title_reads_the_bold_heading_under_response():
    assert (
        lh.extract_title(FULL)
        == "Lesson 8: Multi-Agent Orchestration — When Agents Team Up"
    )


def test_extract_title_ignores_headings_above_the_response_section():
    """The Prompt section quotes the job's own instruction; a title lifted from
    there would record the prompt as a lesson on every single run."""
    doc = FULL.replace("Teach the user", "**Lesson 1: A Decoy**\n\nTeach the user")
    assert (
        lh.extract_title(doc)
        == "Lesson 8: Multi-Agent Orchestration — When Agents Team Up"
    )


def test_extract_title_reads_the_LAST_response_section():
    """Since context_from was enabled, each stored output quotes the previous
    run's entire file — including its '## Response' — inside its own Prompt
    section. Splitting on the first occurrence reads the previous lesson and
    reports the curriculum one step behind, indefinitely and plausibly."""
    doc = (
        "## Prompt\n\n```\n# Cron Job: Daily learning drip\n\n"
        "## Response\n\n**Lesson 8: Yesterday's Topic**\n```\n\n"
        "Teach the user one bite-sized lesson.\n\n"
        "## Response\n\n**Lesson 9: Today's Topic**\n\nbody\n"
    )
    assert lh.extract_title(doc) == "Lesson 9: Today's Topic"


def test_extract_title_skips_a_reasoning_preamble_to_find_the_heading():
    """Some runs open with the model thinking out loud before the lesson. The
    first prose line is not the title in that case — four of the 39 stored
    lessons looked like this."""
    doc = (
        "## Response\n\n"
        "The most recent lesson was Lesson 11 (Tool Design, July 7). "
        "So Lesson 12 is next. Let me pick a topic.\n\n"
        "**Lesson 12: System Prompts — The Operating System of Your Agent**\n\nbody\n"
    )
    assert (
        lh.extract_title(doc)
        == "Lesson 12: System Prompts — The Operating System of Your Agent"
    )


def test_extract_title_does_not_mistake_an_inline_bold_lead_for_a_heading():
    """'**Check:** …' and '**Example:** …' open many lesson paragraphs. Only a
    line that is entirely bold is a heading."""
    doc = "## Response\n\n**Example:** an agent deploys straight to prod.\n"
    assert lh.extract_title(doc) == "**Example:** an agent deploys straight to prod."


def test_extract_title_accepts_a_markdown_heading_instead_of_bold():
    doc = "## Response\n\n### Lesson 3: Tool Use\n\nbody\n"
    assert lh.extract_title(doc) == "Lesson 3: Tool Use"


def test_extract_title_falls_back_to_the_first_prose_line():
    doc = "## Response\n\nToday we look at planning loops. They matter because…\n"
    assert (
        lh.extract_title(doc) == "Today we look at planning loops. They matter because…"
    )


def test_extract_title_truncates_a_long_fallback_line():
    doc = "## Response\n\n" + "x" * 400
    title = lh.extract_title(doc)
    assert len(title) <= lh.MAX_TITLE and title.endswith("…")


def test_extract_title_returns_none_for_a_silenced_run():
    assert lh.extract_title("## Response\n\n[SILENT]\n") is None


def test_extract_title_returns_none_when_there_is_no_response_section():
    assert lh.extract_title("# Cron Job\n\n## Prompt\n\nsomething\n") is None


def test_extract_title_returns_none_for_an_empty_response():
    assert lh.extract_title("## Response\n\n\n") is None


# --- format_history --------------------------------------------------------


def test_format_history_numbers_oldest_first_and_keeps_dates():
    out = lh.format_history(
        [("2026-08-09", "Lesson 1: A"), ("2026-08-10", "Lesson 2: B")], limit=10
    )
    assert "1. 2026-08-09 — Lesson 1: A" in out
    assert "2. 2026-08-10 — Lesson 2: B" in out
    assert out.index("Lesson 1") < out.index("Lesson 2")


def test_format_history_keeps_the_most_recent_when_over_the_limit():
    entries = [(f"2026-08-{n:02d}", f"Lesson {n}") for n in range(1, 11)]
    out = lh.format_history(entries, limit=3)
    kept = [ln.split("— ")[1] for ln in out.splitlines() if "— Lesson" in ln]
    assert kept == ["Lesson 8", "Lesson 9", "Lesson 10"]
    # The count makes the truncation visible to the model rather than silent.
    assert "3 of 10 on record" in out


def test_format_history_says_so_when_there_is_no_history():
    """MUST NOT be empty: the scheduler skips the whole AI call when a job's
    script prints nothing, so an empty history would silence the drip forever
    instead of starting a fresh curriculum."""
    out = lh.format_history([], limit=10)
    assert out.strip()
    assert "no previous lessons" in out.lower()
