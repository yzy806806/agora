"""Tests for agora.discussion.chair prompt formatting."""
from __future__ import annotations

from hermes_plugins.agora.agora.discussion.chair import (
    CHAIR_OPENING_PROMPT,
    CHAIR_SUMMARY_PROMPT,
    HALF_TASK_SPEC_RULE,
    build_speaker_prompt,
    build_vote_prompt,
)


def _summary_prompt(task_spec_rule: str) -> str:
    return CHAIR_SUMMARY_PROMPT.format(
        title="Test Topic",
        discussion_history="(none)",
        vote_summary="",
        participants="alice, bob",
        task_spec_rule=task_spec_rule,
    )


def test_summary_prompt_includes_task_spec_rule():
    """HALF projects get the optional 8-key task_spec schema."""
    output = _summary_prompt(HALF_TASK_SPEC_RULE)
    for key in ("task_spec", "slug", "title", "goal", "acceptance",
                "verify_cmd", "context", "paths_allow", "scope_prefixes"):
        assert key in output
    assert "VERBATIM" in output


def test_summary_prompt_omits_task_spec_rule_when_empty():
    """Non-HALF projects keep the original summary schema."""
    output = _summary_prompt("")
    assert "task_spec" not in output


def test_chair_opening_prompt():
    """CHAIR_OPENING_PROMPT.format() contains expected substrings."""
    output = CHAIR_OPENING_PROMPT.format(
        title="Test Topic",
        description="A test",
        participants="alice, bob",
        task_context="none",
    )
    assert "Test Topic" in output
    assert "A test" in output
    assert "alice, bob" in output
    assert "next_speaker" in output


def test_build_speaker_prompt():
    """build_speaker_prompt output contains role, title, and DISCUSSION_REPLY."""
    output = build_speaker_prompt(
        role="alice",
        title="Test",
        description="Desc",
        discussion_history="(none)",
        guidance="What do you think?",
        task_context="",
    )
    assert "alice" in output
    assert "Test" in output
    assert "DISCUSSION_REPLY" in output


def test_build_vote_prompt():
    """build_vote_prompt output contains role, title, JSON, and vote."""
    output = build_vote_prompt(
        role="alice",
        title="Test",
        discussion_history="some history",
    )
    assert "alice" in output
    assert "Test" in output
    assert "JSON" in output
    assert "vote" in output
