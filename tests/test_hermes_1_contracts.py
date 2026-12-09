"""Runtime and repeat-call contracts not covered by successful plugin registration."""
import json
import subprocess

import pytest

from hermes_plugins.agora import project_planner as pp
from hermes_plugins.agora.agora import worker_manager as workers
from hermes_plugins.agora.agora.discussion import agent_spawn as spawn


def test_worker_refuses_a_malformed_cloned_config(tmp_path, monkeypatch):
    home = tmp_path / 'hermes'
    monkeypatch.setenv('HERMES_KANBAN_DB', str(home / 'kanban.db'))
    profile = home / 'profiles' / 'isolated'
    def clone(cmd, **kwargs):
        profile.mkdir(parents=True)
        (profile / 'config.yaml').write_text('skills: false\n')
        return subprocess.CompletedProcess(cmd, 0, '', '')
    monkeypatch.setattr(workers.subprocess, 'run', clone)
    result = workers.create_worker('isolated', 'developer', model='requested')
    assert result.get('error') and not workers.get_worker('isolated')
    assert (profile / 'config.yaml').read_text() == 'skills: false\n'


@pytest.mark.parametrize('rc,out,err', [
    (1, 'partial text', "Error: Profile 'missing' does not exist."),
    (0, '', 'invalid_params (toolsets: not available on this surface)'),
    (0, 'invalid_params (toolsets: not available on this surface)', ''),
    (0, '', 'session_id: abc'),
])
def test_failed_cli_turn_is_never_a_reply(monkeypatch, rc, out, err):
    monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess([], rc, out, err))
    result = spawn._run_agent_subprocess('hermes', 'a', 'prompt', None, None, 1, {})
    assert result['error'] and not result['reply']


def test_marked_and_plain_success_are_not_diagnostics(monkeypatch):
    for text in ('DISCUSSION_REPLY: the rate limit design is sound', '{"opening":"ok"}'):
        monkeypatch.setattr(spawn.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess([], 0, text, 'session_id: good'))
        result = spawn._run_agent_subprocess('hermes', 'a', 'prompt', None, None, 1, {})
        assert result['reply'] and not result['error'] and result['session_id'] == 'good'


def test_unreadable_cron_store_does_not_create_or_forget_jobs(tmp_path, monkeypatch):
    home = tmp_path / 'hermes'
    monkeypatch.setenv('HERMES_KANBAN_DB', str(home / 'kanban.db'))
    registry = pp._project_file('sample')
    before = {'name':'sample','status':'active','heartbeat_member':'leader','heartbeat_cron_id':'existing','heartbeat_minutes':30}
    registry.write_text(json.dumps(before))
    (home / 'cron').mkdir()
    (home / 'cron/jobs.json').write_text('not valid JSON')
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: pytest.fail('must not call cron on an unknown store'))
    assert 'error' in pp.update_project('sample', reactivate=True)
    assert json.loads(registry.read_text()) == before
