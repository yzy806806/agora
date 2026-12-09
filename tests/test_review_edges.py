"""Preserve literal text at CLI/prompt protocol boundaries."""
import json
import subprocess

import pytest

from hermes_plugins.agora.agora.discussion import agent_spawn as spawn
from hermes_plugins.agora.agora.discussion.chair import build_speaker_prompt, build_vote_prompt
from hermes_plugins.agora.agora.utils import parse_json_response


def turn(monkeypatch, stdout, stderr=''):
    monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **kw: subprocess.CompletedProcess([], 0, stdout, stderr))
    return spawn._run_agent_subprocess('hermes', 'reviewer', 'unused', None, None, 1, {})


def test_protocol_word_inside_ballot_is_not_a_delimiter(monkeypatch):
    ballot = {'vote': 'adopt', 'reason': 'Keep the literal DISCUSSION_REPLY: in documentation.'}
    result = turn(monkeypatch, json.dumps(ballot), 'session_id: s1')
    assert not result['error'] and json.loads(result['reply']) == ballot


def test_marked_output_does_not_cancel_a_cli_rejection(monkeypatch):
    result = turn(monkeypatch, 'DISCUSSION_REPLY: partial output', 'invalid_params (toolsets not available)')
    assert not result['reply'] and result['error_kind'] == 'invalid_params'


def test_empty_marked_reply_is_not_raw_stdout(monkeypatch):
    assert turn(monkeypatch, 'preface\nDISCUSSION_REPLY:')['error']


def test_prompt_keeps_braces_and_literal_placeholders():
    title = 'Check {model} and {name:02}'
    detail = 'Return {"ok": true}'
    assert '## Topic\n' + title + '\n' in build_vote_prompt('dev', title, '')
    prompt = build_speaker_prompt('dev', title, detail, '', '')
    assert '## Topic\n' + title + '\n' in prompt and '## Description\n' + detail + '\n' in prompt


@pytest.mark.parametrize('reply', ['[{"vote":"adopt"}]', '```json\n[{"vote":"adopt"}]\n```'])
def test_array_enclosing_a_ballot_is_not_a_valid_ballot(reply):
    assert parse_json_response(reply) is None
