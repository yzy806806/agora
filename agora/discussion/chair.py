"""Chair (Leader) prompts for event-driven Agora discussions.

The chair is the team Leader, who:
  1. Opens the discussion (states topic, names first speaker)
  2. Evaluates after each speaker (continue? vote? close?)
  3. Summarizes and closes

All chair outputs are JSON for machine parsing by the driver.
"""
from __future__ import annotations


def _escape_format(s: str) -> str:
    """Escape literal curly braces in a user-supplied string so it can be
    safely interpolated into a ``.format()`` template without injection.

    ``str.format`` treats ``{...}`` as a replacement field. A user-supplied
    title containing ``{`` or ``}`` would either raise ``KeyError`` /
    ``ValueError`` (e.g. ``"{__builtins__}"``) or, worse, interpolate an
    unintended value. Doubling the braces makes ``.format`` emit the literal
    characters.
    """
    return s.replace("{", "{{").replace("}", "}}")


# --- Opening ---------------------------------------------------------------

CHAIR_OPENING_PROMPT = """\
You are chairing an Agora team discussion.

TOPIC: {title}
DESCRIPTION: {description}
PARTICIPANTS: {participants}
TASK CONTEXT:
{task_context}

Open the discussion:
1. Briefly state the topic and why it matters.
2. Name the first speaker (must be one of: {participants}).
3. Ask them a guiding question to kick off.

Respond with JSON ONLY (no markdown, no prose before or after):
{{
  "opening": "<2-3 sentences opening statement>",
  "next_speaker": "<profile_name from participants>",
  "guidance": "<specific question for the first speaker>"
}}
"""


# --- Evaluate after each speaker -------------------------------------------

CHAIR_EVALUATE_PROMPT = """\
You are chairing an Agora team discussion.

TOPIC: {title}
PARTICIPANTS: {participants}

DISCUSSION SO FAR:
{discussion_history}

EVALUATE the discussion state:
- Have all participants spoken at least once? If not, continue.
- Are there unresolved disagreements? If yes and stuck, call a vote.
- Has enough been said to reach a conclusion? If yes, close.
- Is someone going off-topic? If yes, redirect with guidance.
- Do you need more information (web search, code reading, test results)?
  If yes, dispatch a specific participant to gather it.

Respond with JSON ONLY:
{{
  "action": "continue" | "dispatch" | "vote" | "close",
  "next_speaker": "<profile_name or null>",
  "guidance": "<question/redirection for next speaker, or null>",
  "dispatch_task": "<specific investigation task for the dispatched participant, or null>",
  "reason": "<1 sentence why you chose this action>"
}}

Rules:
- "continue": pick the next speaker and optionally guide them.
- "dispatch": send a participant to investigate (web search, read code, run tests).
  Set next_speaker to the investigator, dispatch_task to the specific task.
  The investigator will use their tools and report findings.
- "vote": call a formal vote if the discussion is deadlocked.
- "close": the discussion is ready to summarize.

CRITICAL — Avoid false truncation calls:
- A speaker's response is NOT truncated if it ends with a sentence-ending
  punctuation mark (. ! ? : ) or a closing delimiter (}} ] ) ```) or an emoji.
  Do NOT claim truncation for responses that end naturally.
- Only flag truncation if the text breaks mid-word or mid-sentence with NO
  punctuation and reads as an obvious cut-off.
- If a speaker repeats similar points across turns, that is redundancy, NOT
  truncation. Move the discussion forward instead of asking them to "finish".
- Never retry the same speaker more than 2 consecutive times for the same
  reason. If their answer is adequate (even if imperfect), advance to the
  next participant or call a vote.
"""


# --- Voting ----------------------------------------------------------------

CHAIR_VOTE_CALL_PROMPT = """\
You are chairing an Agora discussion. It's time to vote.

TOPIC: {title}
DISCUSSION SUMMARY:
{discussion_history}

State clearly what is being voted on, then ask each participant to vote.
Keep it to 2-3 sentences.
"""


# --- Summary ---------------------------------------------------------------

CHAIR_SUMMARY_PROMPT = """\
You are chairing an Agora discussion. The discussion is now closed.

TOPIC: {title}
FULL DISCUSSION:
{discussion_history}

{vote_summary}

Generate a structured summary. Respond with JSON ONLY:
{{
  "summary": "<2-3 sentence summary of the discussion>",
  "action_items": [
    {{"item": "<description>", "owner": "<role>", "depends_on": []}}
  ],
  "confidence": 0.0,
  "decision": "adopted" | "rejected" | "no_consensus"
}}

For action_items:
- owner must be one of: {participants}
- depends_on is a list of 1-based indices into action_items (item N must complete before this one)
- Use [] if no dependency

For decision:
- "adopted": consensus reached, proceed with the plan
- "rejected": discussion showed the approach is wrong
- "no_consensus": unresolved disagreement, Leader decides
{task_spec_rule}
"""


# Injected only for HALF-mode projects (see DiscussionDriver._finalize). The
# intake bridge validates this object and files the card directly when it is
# valid, preserving the discussion's final spec instead of letting the
# architect rewrite it.
HALF_TASK_SPEC_RULE = """\
This project hands adopted motions to the HALF intake bridge. For an
implementation motion, ALSO include a "task_spec" object when the discussion
converged on a machine-decidable spec:

  "task_spec": {
    "slug": "lowercase letters/digits/hyphens, 3-64 chars",
    "title": "8-120 chars, imperative",
    "goal": "what to do and what not to do, at least 20 chars",
    "acceptance": ["3-5 machine-decidable items, each at least 10 chars"],
    "verify_cmd": "one bash chain joined only by &&; the FINAL segment must be exactly python3 -m pytest -q (Python) or npm test (Node), with no paths or extra flags after it",
    "context": ["repo-relative paths that already exist"],
    "paths_allow": ["repo-relative globs the executor may change"],
    "scope_prefixes": ["diff prefixes such as src/ tests/"]
  }

Copy the final agreed values VERBATIM from the discussion's final version:
never rename test functions, rewrite acceptance semantics, or shorten
verify_cmd. New files must not be listed in context (they do not exist yet).
The verify_cmd's final segment must be exactly the project's full test
command: `python3 -m pytest -q`, not `python3 -m pytest -q tests` or
`python3 -m pytest -q <path>`. HALF runs the command in a fresh worktree;
do not add a subdirectory to work around local untracked files.
Omit task_spec entirely when the final spec is incomplete; the intake bridge
will fall back to the architect.
"""


# --- Speaker prompt builder ------------------------------------------------

def build_speaker_prompt(
    role: str,
    title: str,
    description: str,
    discussion_history: str,
    guidance: str,
    task_context: str = "",
) -> str:
    """Build the prompt for a participant's turn to speak."""
    # Escape user-supplied strings to prevent f-string curly-brace injection
    title = _escape_format(title)
    description = _escape_format(description)
    role = _escape_format(role)
    parts = [
        f"You are **{role}** participating in an Agora team discussion.",
        "",
        f"## Topic\n{title}",
        "",
    ]
    if description:
        parts.append(f"## Description\n{description}")
        parts.append("")
    if task_context:
        parts.append(f"## Task Context\n{task_context[:8000]}")
        parts.append("")
    if discussion_history:
        parts.append(f"## Discussion So Far\n{discussion_history}")
        parts.append("")
    if guidance:
        parts.append(f"## Leader's Guidance\n{guidance}")
        parts.append("")
    parts.append(
        "## Your Turn\n"
        "Speak from your professional perspective. You may:\n"
        "- Reference other speakers: \"I agree with [name] that...\" or \"I disagree with [name]...\"\n"
        "- Use your tools (read_file, web_search, terminal, etc.) to gather information\n"
        "- Change your stance from a previous round if new information warrants it\n"
        "\n"
        "Keep it concise (2-4 paragraphs). Be specific and actionable.\n"
        "\n"
        f"After your analysis, output your speech on a new line starting with:\n"
        "DISCUSSION_REPLY: <your speech>"
    )
    return "\n".join(parts)


def build_vote_prompt(
    role: str,
    title: str,
    discussion_history: str,
) -> str:
    """Build the prompt for a participant to cast their vote."""
    # Escape user-supplied strings to prevent f-string curly-brace injection
    title = _escape_format(title)
    role = _escape_format(role)
    return (
        f"You are **{role}** in an Agora discussion. It's time to vote.\n"
        f"\n"
        f"## Topic\n{title}\n"
        f"\n"
        f"## Discussion\n{discussion_history}\n"
        f"\n"
        f"Cast your vote. Respond with JSON ONLY:\n"
        f'{{"vote": "adopt" | "reject" | "abstain", "reason": "<1-2 sentences>"}}\n'
    )
