"""Reconcile only this project's script-only, local Hermes cron jobs.

The scheduler owns writes. Its jobs.json is an atomic snapshot, including paused
jobs; the human-readable `cron list` is not a machine protocol. Never interpret
an unreadable or malformed snapshot as proof that a job is missing.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
import sqlite3
import subprocess
from pathlib import Path

from .utils import find_hermes_binary, get_global_root, safe_name


class HeartbeatError(RuntimeError):
    pass


LEGACY_SCRIPT = "leader_heartbeat.sh"


def script_name(project: str) -> str:
    return f"agora-heartbeat-{sha256(project.encode()).hexdigest()}.sh"


def matching_jobs(project: str) -> list[dict]:
    root = get_global_root()
    try:
        raw = json.loads((root / 'cron' / 'jobs.json').read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return []
    except (ValueError, OSError) as exc:
        raise HeartbeatError('Cannot read Hermes cron jobs; no new heartbeat was scheduled') from exc
    if not isinstance(raw, dict) or not isinstance(raw.get('jobs'), list):
        raise HeartbeatError('Unrecognized Hermes cron store')
    names = (LEGACY_SCRIPT, script_name(project))
    paths = {*names, *(str(root / 'scripts' / name) for name in names)}
    owned = []
    for job in raw['jobs']:
        if not isinstance(job, dict):
            raise HeartbeatError('Invalid job in Hermes cron store')
        if job.get('name') != f'heartbeat-{safe_name(project)}':
            continue
        if (job.get('no_agent') is not True or job.get('deliver') != 'local'
                or not isinstance(job.get('script'), str) or job['script'] not in paths):
            continue  # same name, but someone else's job
        job_id = job.get('id')
        if not isinstance(job_id, str) or not job_id.isalnum():
            raise HeartbeatError('Invalid heartbeat ID in Hermes cron store')
        owned.append(job)
    return owned


@contextmanager
def _schedule_lock():
    # Two plugin processes can race between reading the snapshot and asking
    # core to create a job. Do NOT hold the scheduler's own lock across CLI calls.
    path = get_global_root() / 'agora' / 'heartbeat-lock.sqlite3'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as conn:
            conn.execute('BEGIN IMMEDIATE')
            yield
    except (sqlite3.Error, OSError) as exc:
        raise HeartbeatError('Could not reconcile the project heartbeat') from exc


def _cron(*args: str) -> None:
    try:
        result = subprocess.run([find_hermes_binary(), 'cron', *args], capture_output=True,
                                timeout=30, env={**os.environ, 'HERMES_HOME': str(get_global_root())})
    except (OSError, subprocess.SubprocessError) as exc:
        raise HeartbeatError(f'Hermes cron {args[0]} did not complete; retry after checking cron') from exc
    if result.returncode:
        raise HeartbeatError(f'Hermes cron {args[0]} failed (exit {result.returncode})')


def _primary(jobs: list[dict], remembered: str | None) -> dict:
    return next((j for j in jobs if j['id'] == remembered), jobs[0])


def ensure(project: str, minutes: int, remembered: str | None, prepare: Callable[[str], None]) -> str:
    if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes < 1:
        raise HeartbeatError('Heartbeat interval must be a positive integer')
    with _schedule_lock():
        jobs = matching_jobs(project)
        prepare(project)  # refresh stale paths before scheduling or adopting a job
        script = script_name(project)
        schedule = f'every {minutes}m'
        if not jobs:
            _cron('create', schedule, '--name', f'heartbeat-{safe_name(project)}',
                  '--no-agent', '--script', script, '--deliver', 'local')
            jobs = matching_jobs(project)
            if not jobs:
                raise HeartbeatError('Heartbeat creation not confirmed in the Hermes cron store')
        keep = _primary(jobs, remembered)
        changes = []
        if Path(keep['script']).name != script:
            changes.extend(['--script', script])
        current = keep.get('schedule')
        if not isinstance(current, dict):
            raise HeartbeatError('Invalid heartbeat schedule in Hermes cron store')
        if current.get('kind') != 'interval' or current.get('minutes') != minutes:
            changes.extend(['--schedule', schedule])
        if changes:
            _cron('edit', keep['id'], *changes)
        for job in jobs:
            if job['id'] != keep['id']:
                _cron('remove', job['id'])
        confirmed = matching_jobs(project)
        if (len(confirmed) != 1 or confirmed[0]['id'] != keep['id']
                or Path(confirmed[0]['script']).name != script
                or confirmed[0].get('schedule', {}).get('minutes') != minutes):
            raise HeartbeatError('Hermes did not confirm the requested heartbeat')
        return keep['id']


def remove(project: str) -> None:
    with _schedule_lock():
        for job in matching_jobs(project):
            _cron('remove', job['id'])
        if matching_jobs(project):
            raise HeartbeatError('Hermes did not confirm heartbeat removal')
        (get_global_root() / 'scripts' / script_name(project)).unlink(missing_ok=True)


def control(project: str, remembered: str | None, action: str, *args: str) -> None:
    with _schedule_lock():
        jobs = matching_jobs(project)
        if not jobs:
            raise HeartbeatError('Project has no heartbeat job')
        _cron(action, _primary(jobs, remembered)['id'], *args)
