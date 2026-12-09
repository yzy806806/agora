"""Opt-in integration: point AGORA_TEST_HERMES_BIN at the Hermes version under test.

No provider, system gateway or operator state is used. Run from a Hermes Python
with the matching Hermes sources on PYTHONPATH. Never inherit credentials.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys


def test_real_profile_cron_and_asgi(tmp_path):
    if not os.getenv('AGORA_TEST_HERMES_BIN'):
        import pytest
        pytest.skip('opt in with an explicit Hermes CLI')
    binary = Path(os.environ['AGORA_TEST_HERMES_BIN']).resolve(strict=True)
    # Run the probe itself in a fresh process: home and cron store are bound at
    # import time in some supported hosts. There is deliberately no real .env.
    root = tmp_path / 'home'
    home = root / '.hermes'
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    plugin = home / 'plugins/agora'
    shutil.copytree(Path(__file__).resolve().parents[1], plugin,
                    ignore=shutil.ignore_patterns('.git', '__pycache__', '.pytest_cache', 'node_modules', 'AGENTS.md', '.env*'))
    (home / 'config.yaml').write_text('plugins:\n  enabled: [agora]\nmodel:\n  default: fixture-parent\ncompression:\n  in_place: false\nplatform_toolsets:\n  cli: [file]\nskills:\n  external_dirs: []\n', encoding='utf-8')
    env = {k: os.environ[k] for k in ('PATH', 'SystemRoot', 'SYSTEMROOT', 'PATHEXT', 'WINDIR', 'HERMES_INSTALL_ROOT') if k in os.environ}
    paths = [p for p in sys.path if p and (Path(p, 'hermes_cli/__init__.py').is_file() or Path(p).name in ('dist-packages', 'site-packages'))]
    env.update(HOME=str(root), USERPROFILE=str(root), HERMES_HOME=str(home), HERMES_KANBAN_HOME=str(home),
               HERMES_KANBAN_DB=str(home/'kanban.db'), TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
               HERMES_BIN=str(binary), PYTHONPATH=os.pathsep.join(paths), PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1', NO_COLOR='1', CI='1', LANG='C.UTF-8')
    # Dependency paths are explicit. Do not run operator .pth/editable hooks:
    # they can mix newer Hermes modules into an older version under test.
    result = subprocess.run([sys.executable, '-S', '-P', str(Path(__file__).resolve()), '--probe', str(home)], env=env,
                            cwd=tmp_path, capture_output=True, text=True, timeout=160)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PROFILE_OK CRON_1_1_0 ASGI_OK' in result.stdout


def _probe(home):
    from hermes_constants import get_hermes_home, get_default_hermes_root
    from hermes_cli.profiles import get_profile_dir
    assert Path(get_hermes_home()).resolve() == home == Path(get_default_hermes_root()).resolve()
    assert get_profile_dir('fixture-reviewer').parent == home/'profiles'
    assert home.parent == Path.home() and not (home/'.env').exists()
    # Same namespace a directory plugin receives from Hermes. Exercise its actual
    # FastAPI router without starting a listening server or any messaging adapter.
    import importlib.util
    import types
    import asyncio
    import httpx
    from fastapi import FastAPI
    path = home/'plugins/agora'
    ns = types.ModuleType('hermes_plugins')
    ns.__path__ = []
    sys.modules['hermes_plugins'] = ns
    spec = importlib.util.spec_from_file_location('hermes_plugins.agora', path/'__init__.py', submodule_search_locations=[str(path)])
    assert spec is not None and spec.loader is not None
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = pkg
    spec.loader.exec_module(pkg)
    from hermes_plugins.agora.agora import worker_manager as wm, heartbeat_jobs as jobs
    from hermes_plugins.agora.agora.discussion.agent_spawn import spawn_agent_speak
    from hermes_plugins.agora.agora.profile_config import read_config
    from hermes_plugins.agora.agora.worker_templates import get_template
    from hermes_plugins.agora import project_planner as pp
    from hermes_plugins.agora.dashboard.plugin_api import router
    cli = os.environ['HERMES_BIN']
    listed = subprocess.run([cli, 'agora', 'list'], capture_output=True, text=True, timeout=30)
    assert listed.returncode == 0 and 'No discussions found' in listed.stdout, listed.stderr
    name = 'fixture-reviewer'
    worker = wm.create_worker(name, 'reviewer', model='fixture-selected')
    assert worker.get('status') == 'created', worker
    cfg = read_config(get_profile_dir(name)/'config.yaml')
    assert cfg['model']['default'] == 'fixture-selected' and cfg['compression']['in_place'] is True
    assert cfg['platform_toolsets']['cli'] == get_template('reviewer')['toolsets']
    assert str(home/'skills') in cfg['skills']['external_dirs'] and (get_profile_dir(name)/'.no-bundled-skills').is_file()
    missing = spawn_agent_speak('agora-nonexistent-profile', 'Unused; rejected before inference', timeout=15)
    assert missing['error'] and not missing['reply']
    project = 'handoff-demo'
    def start():
        return pp.start_project(project, str(home.parent/'fixture-workdir'), heartbeat_member=name, heartbeat_minutes=120)
    first = start()
    assert first.get('status') == 'started' and first['project'].get('chat_root_id'), first
    from cron.jobs import list_jobs
    def ids():
        # Independent observer: do not count jobs through the plugin matcher under test.
        return [j['id'] for j in list_jobs(include_disabled=True) if j.get('name') == 'heartbeat-' + project]
    assert ids() == [first['project']['heartbeat_cron_id']]
    assert start()['project']['heartbeat_cron_id'] == ids()[0]
    assert len(ids()) == 1
    assert pp.update_project(project, reactivate=True)['project']['heartbeat_cron_id'] == first['project']['heartbeat_cron_id']
    assert len(ids()) == 1
    script = home/'scripts'/jobs.script_name(project)
    assert script.is_file()
    if shutil.which('bash'):
        subprocess.run(['bash','-n',str(script)], check=True)
    app = FastAPI()
    app.include_router(router, prefix='/api/plugins/agora')
    async def routes():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local.test/api/plugins/agora/') as client:
            for route in ('teams', 'profiles/'+name+'/skills', 'motions?status=active&limit=30', 'motions?status=closed&limit=30'):
                r = await client.get(route)
                assert r.status_code == 200, (route, r.text)
            r = await client.get('profiles/'+name+'/config')
            assert r.status_code == 200 and r.json()['model'] == 'fixture-selected'
    asyncio.run(routes())
    assert pp.stop_project(project)['status'] == 'stopped' and ids() == []
    assert not script.exists()
    # Simulate an upgrade from two legacy jobs. A third job deliberately has
    # the same display name but a different purpose: it must survive both calls.
    from cron.jobs import create_job
    pp._ensure_heartbeat_script()  # legacy filename, inside the fixture only
    job_name = 'heartbeat-' + project
    def legacy_job():
        return create_job(prompt='', schedule='every 90m', name=job_name, script=jobs.LEGACY_SCRIPT,
                          no_agent=True, deliver='local')['id']
    legacy_ids = {legacy_job(), legacy_job()}
    unrelated = create_job(prompt='User-owned test job', schedule='every 180m', name=job_name, deliver='local')['id']
    assert set(ids()) == legacy_ids | {unrelated}
    restored = start()
    assert 'error' not in restored, restored
    adopted = restored['project']['heartbeat_cron_id']
    assert adopted in legacy_ids and set(ids()) == {adopted, unrelated}
    stored = next(j for j in list_jobs(include_disabled=True) if j['id'] == adopted)
    assert Path(stored['script']).name == script.name and stored['schedule']['minutes'] == 120
    assert pp.stop_project(project)['status'] == 'stopped' and ids() == [unrelated]
    assert get_profile_dir(name).is_dir()  # stopping a project does not delete its worker
    print('PROFILE_OK CRON_1_1_0 ASGI_OK')


if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == '--probe':
    _probe(Path(sys.argv[2]).resolve())
