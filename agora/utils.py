"""Shared utilities for Agora modules.

Centralizes path resolution, binary discovery, and common helpers
used across worker_manager, leader_manager, team_manager, leader_loop,
and project_planner.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path


def get_global_root() -> Path:
    """Return the global Hermes home directory (not profile-scoped).

    All Agora registries (workers, leaders, teams, projects) live under
    this path so they're shared across all profiles.
    """
    kanban_db = os.environ.get("HERMES_KANBAN_DB", "")
    if kanban_db:
        return Path(kanban_db).parent
    try:
        from hermes_constants import get_hermes_home
        home = Path(get_hermes_home())
        if "/profiles/" in str(home):
            return home.parent.parent
        return home
    except Exception:
        return Path.home() / ".hermes"


def get_hermes_root() -> Path:
    """Return the resolved Hermes home (context override → HERMES_HOME → default).

    Unlike :func:`get_global_root`, this is never unwound out of a profile
    directory, so it names the active home exactly.
    """
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except Exception:
        return Path.home() / ".hermes"


#: Public alias — the active Hermes home.
hermes_home_path = get_hermes_root


def get_registry_dir(name: str) -> Path:
    """Return (and create) a registry subdirectory under agora/."""
    d = get_global_root() / "agora" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_profiles_root() -> Path:
    """Return the path to ~/.hermes/profiles/."""
    kanban_db = os.environ.get("HERMES_KANBAN_DB", "")
    if kanban_db:
        return Path(kanban_db).parent / "profiles"
    try:
        from hermes_constants import get_hermes_home
        home = Path(get_hermes_home())
        if "/profiles/" in str(home):
            return home.parent
        return home / "profiles"
    except Exception:
        return Path.home() / ".hermes" / "profiles"


def capture_hermes_import_env() -> tuple[list[str], list[str]]:
    """Paths a spawned process needs before it can import Hermes core.

    Returns ``(core_roots, deps_dirs)``.

    Hermes does not run on a correctly-configured interpreter alone: its
    launcher puts the core tree on ``sys.path``, and ``hermes_bootstrap`` ->
    ``pm.environments.activate_dependencies`` puts the *selected* environment's
    ``site-packages`` there too. Neither reaches a process we spawn, so a bare
    interpreter cannot import ``hermes_cli`` — and even with the core tree the
    third-party dependencies (``ruamel``, ``fastapi``, ``pydantic``, ...) are
    missing. ``sys.executable`` is Hermes' bundled tool Python, which holds
    neither.

    Both are *discovered* from the live ``sys.path`` at generation time, where
    the working configuration is visible — never guessed. An install layout
    that keeps core somewhere other than ``<hermes_home>/hermes-agent`` still
    resolves, and a still-valid path list simply has no effect when the child
    already inherits a good environment.

    Returns empty lists outside a Hermes process; callers keep their previous
    behaviour in that case.
    """
    core_roots: list[str] = []
    deps_dirs: list[str] = []
    for entry in sys.path:
        if not entry:
            continue
        candidate = Path(entry)
        if (candidate / "hermes_cli" / "__init__.py").is_file():
            core_roots.append(str(candidate))
        elif candidate.name in ("site-packages", "dist-packages") and candidate.is_dir():
            deps_dirs.append(str(candidate))
    return core_roots, deps_dirs


def find_hermes_binary() -> str:
    """Locate the ``hermes`` executable without hardcoding install layouts.

    Order: ``HERMES_BIN`` override → sibling of the running interpreter (a venv
    ``bin/hermes`` next to ``bin/python3``) → ``<hermes_home>/hermes-agent/`` →
    ``PATH``. Falls back to the bare name so a mis-resolved path degrades to a
    normal lookup failure rather than running an unrelated binary.
    """
    candidates: list[str] = [os.environ.get("HERMES_BIN", "")]

    # A venv install puts `hermes` next to the interpreter shelling us out.
    candidates.append(str(Path(sys.executable).parent / "hermes"))
    # Dev/managed installs keep the checkout under the Hermes home.
    candidates.append(str(get_hermes_root() / "hermes-agent" / "venv" / "bin" / "hermes"))

    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return shutil.which("hermes") or "hermes"


def now_iso() -> str:
    """Return current UTC time as ISO string."""
    return datetime.now(timezone.utc).isoformat()


def patch_config_model(config_path: Path, model: str) -> None:
    """Set the model without disturbing the cloned provider or other keys."""
    from .profile_config import configure_worker
    configure_worker(config_path, model=model, in_place=False)


def ensure_in_place_compression(config_path: Path) -> None:
    """Set and verify a profile's compression mode."""
    from .profile_config import configure_worker
    configure_worker(config_path)


def safe_name(name: str) -> str:
    """Sanitize a name for use as a filename."""
    import re
    # Replace path separators and whitespace first
    name = name.replace("/", "-").replace(" ", "_")
    # Strip any remaining characters that are unsafe in filenames
    name = re.sub(r'[<>:"|?*\\;{}()\[\]$~`!@#%^&=+]', "", name)
    return name


def parse_json_response(text: str) -> dict | None:
    """Extract and parse a JSON object from an LLM response string.

    Handles common LLM output quirks:
      - Strips markdown code fences (```json ... ```)
      - Finds the first ``{...}`` block via regex (DOTALL)
      - Returns ``None`` if the text is not valid JSON

    Extracted from ``agora/discussion/driver.py::_parse_json`` so all
    callers share one robust implementation.
    """
    import re

    text = text.strip()

    # Strip markdown code blocks
    if text.startswith("```"):
        lines = text.split("\n")
        lines = [l for l in lines[1:] if not l.strip().startswith("```")]
        text = "\n".join(lines)

    # A complete JSON value has a definite type. Do not silently unwrap a
    # ballot in an array (or a string); only salvage prose around an object
    # when the whole response is not itself valid JSON.
    try:
        data = json.loads(text)
    except ValueError:
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return None
    return data if isinstance(data, dict) else None


#: Kanban statuses that represent unfinished *work* — anything here means the
#: project is not done. Derived from Hermes' ``VALID_STATUSES`` minus:
#:
#: * ``scheduled`` — Agora parks its own chat-root anchor task here permanently
#:   (see ``agora/chat.py``), so counting it would block completion forever;
#: * ``done`` / ``archived`` — terminal.
#:
#: Do not hardcode a subset at the call sites: an earlier partial list
#: (``running``/``ready``/``blocked``) missed ``todo``, and Hermes'
#: ``initial_task_state`` resolves a motion to ``todo`` whenever its parent chat
#: root is not ``done`` — so in-progress motions were invisible to the
#: completion gate and a leader could declare the project complete mid-discussion.
PENDING_TASK_STATUSES: tuple[str, ...] = (
    "triage",
    "todo",
    "ready",
    "running",
    "blocked",
    "review",
)

#: Human labels for the statuses above (heartbeat summaries render these).
STATUS_LABELS: dict[str, str] = {
    "triage": "Triage",
    "todo": "Todo",
    "ready": "Ready (queued)",
    "running": "Running",
    "blocked": "Blocked",
    "review": "In review",
    "done": "Done",
}
