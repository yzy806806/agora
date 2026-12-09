"""Agora tools — registered with Hermes plugin system.

Tools:
  - agora_raise_motion    — agent/user initiates a discussion
  - agora_get_messages    — read discussion messages
  - agora_get_result      — read closed discussion result
  - agora_list_motions    — list active/closed discussions
  - agora_create_task     — create a kanban task (Python API, no CLI warning)
  - agora_start_project   — start a self-driving project
  - agora_stop_project    — stop a project
  - agora_project_status  — check project status
  - agora_create_worker   — create a worker profile
  - agora_list_workers    — list workers
  - agora_remove_worker   — remove a worker
  - agora_list_templates  — list role templates
  - agora_create_team     — create a team
  - agora_list_teams      — list teams
  - agora_remove_team     — remove a team
"""
from __future__ import annotations

import logging
import os
from pathlib import Path as _Path
from typing import Any


logger = logging.getLogger(__name__)

# Schema definitions for each tool — Hermes uses these to generate
# the tool descriptions visible to the LLM.

_RAISE_MOTION_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "description": "REQUIRED. Short title for the discussion topic. Example: 'Should we add user authentication before or after the search feature?'",
        },
        "description": {
            "type": "string",
            "description": "Detailed description of what's being discussed — context, options, constraints. Example: 'We have 3 features pending: auth, search filters, and collections. Auth adds security but no user-facing value. Search filters are high-value but depend on auth for per-user results. Collections are independent. Which should we prioritize?'",
        },
        "context": {
            "type": "string",
            "description": "Where this motion originated (e.g. task ID + what triggered it)",
        },
        "priority": {
            "type": "string",
            "enum": ["low", "normal", "high"],
            "default": "normal",
        },
        "blocking": {
            "type": "boolean",
            "default": False,
            "description": "If true, block the current kanban task until discussion completes",
        },
        "participants": {
            "type": "array",
            "items": { "type": "string" },
            "description": "Worker profile names to participate (auto-detected from team if empty)",
        },
        "chair": {
            "type": "string",
            "description": "Worker profile name to act as chair (leader). If omitted, the system will auto-resolve from the project team.",
            "default": "",
        },
        "max_steps": {
            "type": "integer",
            "default": 30,
            "description": "Maximum discussion steps before the chair forces consensus",
        },
        "rounds": {
            "type": "integer",
            "default": 3,
            "description": "Maximum discussion rounds",
        },
        "template": {
            "type": "string",
            "enum": ["tech_choice", "bug_analysis", "architecture_review", "security_audit"],
            "description": "Use a discussion template to pre-configure participants, rounds, and focus areas",
        },
    },
    "required": ["title"],
}

_GET_MESSAGES_SCHEMA = {
    "type": "object",
    "properties": {
        "motion_id": {"type": "string", "description": "The motion ID"},
        "round": {"type": "integer", "description": "Filter to specific round (optional)"},
    },
    "required": ["motion_id"],
}

_GET_RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "motion_id": {"type": "string", "description": "The motion ID"},
    },
    "required": ["motion_id"],
}

_LIST_MOTIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["active", "closed", "all"],
            "default": "active",
        },
        "limit": {"type": "integer", "default": 20},
    },
}

_CLOSE_MOTION_SCHEMA = {
    "type": "object",
    "properties": {
        "motion_id": {
            "type": "string",
            "description": "REQUIRED. The motion ID to close.",
        },
        "decision": {
            "type": "string",
            "enum": ["adopted", "rejected", "superseded", "error"],
            "description": "The decision outcome. Use 'adopted' if the team agreed, 'rejected' if not, 'superseded' if another motion replaced this one, 'error' for invalid/abandoned motions.",
        },
        "rationale": {
            "type": "string",
            "description": "Brief explanation of why the motion is being closed.",
        },
    },
    "required": ["motion_id"],
}

_CREATE_TASK_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "description": "Task title (concise, actionable)",
        },
        "assignee": {
            "type": "string",
            "description": "Worker name to assign the task to (e.g. 'developer', 'tester')",
        },
        "body": {
            "type": "string",
            "description": "Task body — context, acceptance criteria, links. Include enough detail for the worker to start immediately.",
        },
        "project": {
            "type": "string",
            "description": "Project name (used to determine the kanban board). If omitted, uses the default board.",
        },
        "status": {
            "type": "string",
            "enum": ["ready", "todo", "triage"],
            "default": "ready",
            "description": "Initial task status. Use 'ready' for tasks that should be picked up immediately, 'todo' for tasks with dependencies, 'triage' for tasks needing specification.",
        },
    },
    "required": ["title"],
}


def _wrap_handler(handler):
    """Wrap a tool handler to ensure it returns a JSON string.

    Hermes tool registry expects str or multimodal dict, not plain dict.
    This wrapper auto-serializes dict returns to JSON strings.
    """
    import functools
    import json as _json

    @functools.wraps(handler)
    def _wrapped(args, **kwargs):
        result = handler(args, **kwargs)
        if isinstance(result, str):
            return result
        if isinstance(result, dict) and result.get("_multimodal") is True:
            return result
        if isinstance(result, dict):
            return _json.dumps(result, ensure_ascii=False)
        return _json.dumps({"result": result}, ensure_ascii=False)

    return _wrapped


def _wrap_handler_async(handler):
    """Same as _wrap_handler but for async handlers."""
    import functools
    import json as _json

    @functools.wraps(handler)
    async def _wrapped(args, **kwargs):
        result = await handler(args, **kwargs)
        if isinstance(result, str):
            return result
        if isinstance(result, dict) and result.get("_multimodal") is True:
            return result
        if isinstance(result, dict):
            return _json.dumps(result, ensure_ascii=False)
        return _json.dumps({"result": result}, ensure_ascii=False)

    return _wrapped


def register_all_tools(ctx: Any) -> None:
    """Register all Agora tools and the /agora slash command."""
    from ..agora.storage import motions_kanban as db

    # --- Tool: agora_raise_motion ---
    async def _raise_motion_handler(args: dict, **kwargs) -> dict:
        return await _handle_raise_motion(ctx, args)

    ctx.register_tool(
        name="agora_raise_motion",
        toolset="agora",
        schema=_RAISE_MOTION_SCHEMA,
        handler=_wrap_handler_async(_raise_motion_handler),
        is_async=True,
        description="Start a team discussion (motion) on a topic. Use when the team needs to deliberate a decision, choose between options, or analyze a problem before acting. Key params: title (str, REQUIRED) — short discussion topic; description (str) — context and options; priority (str: low|normal|high); blocking (bool) — block the calling kanban task until discussion ends; participants (list[str]) — worker names (auto-detected from team if empty); chair (str) — leader worker; max_steps (int, default 30); rounds (int, default 3); template (str: tech_choice|bug_analysis|architecture_review|security_audit). Returns {motion_id, title, status, chair, participants, max_steps, message}. Example: agora_raise_motion({\"title\": \"SQLite or PostgreSQL?\", \"description\": \"Choosing a production DB.\", \"priority\": \"high\"}).",
        emoji="🏛️",
    )

    # --- Tool: agora_get_messages ---
    def _get_messages_handler(args: dict, **kwargs) -> dict:
        motion_id = args.get("motion_id", "")
        round_num = args.get("round")

        motion = db.get_motion(motion_id)
        if motion is None:
            return {"error": "Motion not found", "code": 404}

        messages = db.get_messages(motion_id, round_num=round_num)
        return {
            "motion_id": motion_id,
            "title": motion["title"],
            "status": motion["status"],
            "current_round": motion["current_round"],
            "max_rounds": motion["max_rounds"],
            "messages": [
                {
                    "id": m["id"],
                    "role": m["role"],
                    "round": m["round_num"],
                    "stance": m["stance"],
                    "content": m["content"],
                    "timestamp": m["timestamp"],
                }
                for m in messages
            ],
            "total": len(messages),
        }

    ctx.register_tool(
        name="agora_get_messages",
        toolset="agora",
        schema=_GET_MESSAGES_SCHEMA,
        handler=_wrap_handler(_get_messages_handler),
        description="Read discussion messages for a motion. Use to monitor an ongoing discussion's progress or inspect what participants said in each round. Key params: motion_id (str, REQUIRED) — the motion ID returned by agora_raise_motion; round (int, optional) — filter to a specific round number. Returns {motion_id, title, status, current_round, max_rounds, messages: [{id, role, round, stance, content, timestamp}], total}. Returns {error, code: 404} if motion not found. Example: agora_get_messages({\"motion_id\": \"motion-abc123\"}).",
        emoji="💬",
    )

    # --- Tool: agora_get_result ---
    def _get_result_handler(args: dict, **kwargs) -> dict:
        motion_id = args.get("motion_id", "")
        motion = db.get_motion(motion_id)
        if motion is None:
            return {"error": "Motion not found", "code": 404}

        if motion["status"] != "closed":
            return {
                "motion_id": motion_id,
                "status": motion["status"],
                "message": "Discussion is still in progress.",
            }

        return {
            "motion_id": motion_id,
            "title": motion["title"],
            "status": "closed",
            "decision": motion.get("decision"),
            "rationale": motion.get("rationale"),
            "action_items": motion.get("action_items", []),
            "action_specs": motion.get("action_specs", []),
            "created_tasks": motion.get("created_tasks", []),
            "source": motion.get("source"),
            "source_task_id": motion.get("source_task_id"),
            "closed_at": motion.get("closed_at"),
        }

    ctx.register_tool(
        name="agora_get_result",
        toolset="agora",
        schema=_GET_RESULT_SCHEMA,
        handler=_wrap_handler(_get_result_handler),
        description="Get the result of a closed discussion — decision, rationale, and action items. Use after a motion finishes to learn what the team decided. Key params: motion_id (str, REQUIRED). Returns {motion_id, title, status: \"closed\", decision (str: adopted|rejected|superseded|error), rationale (str), action_items (list[str]), source, source_task_id, closed_at}. If the discussion is still running, returns {motion_id, status, message: \"still in progress\"}. Returns {error, code: 404} if not found. Example: agora_get_result({\"motion_id\": \"motion-abc123\"}).",
        emoji="✅",
    )

    # --- Tool: agora_list_motions ---
    def _list_motions_handler(args: dict, **kwargs) -> dict:
        status_filter = args.get("status", "active")
        limit = args.get("limit", 20)
        motions = db.list_motions(status_filter=status_filter, limit=limit)
        return {
            "motions": [
                {
                    "motion_id": m["id"],
                    "title": m["title"],
                    "status": m["status"],
                    "current_round": m["current_round"],
                    "max_rounds": m["max_rounds"],
                    "decision": m.get("decision"),
                    "source": m.get("source"),
                    "source_task_id": m.get("source_task_id"),
                    "created_at": m.get("created_at"),
                }
                for m in motions
            ],
            "total": len(motions),
        }

    ctx.register_tool(
        name="agora_list_motions",
        toolset="agora",
        schema=_LIST_MOTIONS_SCHEMA,
        handler=_wrap_handler(_list_motions_handler),
        description="List active or closed discussions (motions). Use to see what discussions exist and their current state. Key params: status (str: active|closed|all, default \"active\"); limit (int, default 20). Returns {motions: [{motion_id, title, status, current_round, max_rounds, decision, source, source_task_id, created_at}], total}. Example: agora_list_motions({\"status\": \"all\", \"limit\": 10}).",
        emoji="📋",
    )

    # --- Tool: agora_close_motion ---
    def _close_motion_handler(args: dict, **kwargs) -> dict:
        motion_id = args.get("motion_id", "")
        decision = args.get("decision", "superseded")
        rationale = args.get("rationale", "")

        motion = db.get_motion(motion_id)
        if motion is None:
            return {"error": "Motion not found", "code": 404}

        if motion["status"] == "closed":
            return {
                "motion_id": motion_id,
                "status": "already_closed",
                "message": "Motion is already closed",
            }

        # Guard: "adopted" requires actual discussion to have occurred.
        # Prevents leader from bypassing the discussion engine.
        if decision == "adopted":
            step_count = motion.get("step_count", 0) or 0
            if step_count == 0:
                return {
                    "error": "Cannot adopt a motion with 0 discussion steps. "
                             "Run the discussion first, or use decision='error' "
                             "or decision='superseded' to close without discussion.",
                    "code": 400,
                }
            messages = db.get_messages(motion_id)
            if not messages:
                return {
                    "error": "Cannot adopt a motion with no discussion messages.",
                    "code": 400,
                }

        try:
            receipt = db.update_motion_status(
                motion_id,
                status="closed",
                decision=decision,
                rationale=rationale,
            )
        except ValueError as exc:
            # Raised by the storage layer's own ownership guard — report it the
            # way every other rejection from this tool is reported.
            return {"error": str(exc), "code": 400}
        decision = receipt["decision"]

        # Refresh AGENTS.md so the closed motion is removed from active list
        if motion.get("project"):
            try:
                from ..project_planner import update_project_agents_md
                update_project_agents_md(motion["project"])
            except Exception:
                logger.warning("Failed to refresh AGENTS.md for %s", motion.get("project"))

        return {
            "motion_id": motion_id,
            "status": "closed",
            "decision": decision,
            "message": f"Motion '{motion['title']}' closed with decision: {decision}",
        }

    ctx.register_tool(
        name="agora_close_motion",
        toolset="agora",
        schema=_CLOSE_MOTION_SCHEMA,
        handler=_wrap_handler(_close_motion_handler),
        description="Manually close a motion and record the outcome. Use to clean up stale, abandoned, or already-resolved discussions without waiting for the full discussion cycle. Key params: motion_id (str, REQUIRED); decision (str: adopted|rejected|superseded|error, default \"superseded\"); rationale (str). Note: decision=\"adopted\" is rejected if the motion has 0 discussion steps/messages — use \"error\" or \"superseded\" instead in that case. Returns {motion_id, status: \"closed\", decision, message} or {status: \"already_closed\"} if already closed. Example: agora_close_motion({\"motion_id\": \"motion-abc123\", \"decision\": \"superseded\", \"rationale\": \"Done in motion-xyz789\"}).",
        emoji="🔒",
    )

    # --- Tool: agora_create_task ---
    def _create_task_handler(args: dict, **kwargs) -> dict:
        return _handle_create_task(ctx, args)

    ctx.register_tool(
        name="agora_create_task",
        toolset="agora",
        schema=_CREATE_TASK_SCHEMA,
        handler=_wrap_handler(_create_task_handler),
        description="Create a kanban task and assign it to a worker. Uses the Python API directly (no CLI subprocess), so no 'No gateway running' false warning. The dispatcher picks up ready tasks automatically. Key params: title (str, REQUIRED) — concise actionable title; assignee (str) — worker name or role (e.g. 'developer'); body (str) — context, acceptance criteria, links; project (str) — project name for the kanban board (auto-detected if omitted); status (str: ready|todo|triage, default \"ready\"). Returns {task_id, title, assignee, status, project, message}. Example: agora_create_task({\"title\": \"Add login endpoint\", \"assignee\": \"developer\", \"project\": \"myapp\", \"status\": \"ready\"}).",
        emoji="📌",
    )

    # --- Slash command: /agora ---
    def _agora_command_handler(raw_args: str) -> str | None:
        return _handle_agora_command(ctx, raw_args)

    ctx.register_command(
        "agora",
        handler=_agora_command_handler,
        description="Agora deliberation: /agora discuss <topic>",
        args_hint="<subcommand> [args]",
    )

    logger.info("Registered 5 agora tools + /agora command")

    # --- Self-drive project management tools ---
    _register_project_tools(ctx)

    # --- Chat bus tools (2.0 unified team channel) ---
    _register_chat_tools(ctx)

    # --- Worker & team management tools ---
    _register_worker_tools(ctx)


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

async def _handle_raise_motion(ctx: Any, args: dict) -> dict:
    """Handle agora_raise_motion — create a motion for team discussion.

    In v2.0, this tool only CREATES the motion. The discussion driver is
    spawned separately (by the Leader heartbeat or the Dashboard API).
    The calling agent can continue working — it will see the discussion
    result in its MEMORY.md when the discussion completes.
    """
    from ..agora.storage import motions_kanban as db
    title = args.get("title", "")
    if not title or not title.strip():
        return {
            "error": "title is required (must be a non-empty string)",
            "hint": "Call agora_raise_motion with a title describing the discussion topic, e.g.: agora_raise_motion({\"title\": \"Should we use SQLite or PostgreSQL?\"})",
        }
    description = args.get("description", "")
    context = args.get("context", "")
    blocking = args.get("blocking", False)
    participants = args.get("participants")
    chair = args.get("chair", "")
    max_steps = args.get("max_steps")
    if max_steps is None:
        max_steps = 30
    rounds = args.get("rounds", 3)
    template_name = args.get("template")

    # Apply discussion template if specified
    if template_name:
        try:
            from ..agora.discussion.roles import DISCUSSION_TEMPLATES
            template = DISCUSSION_TEMPLATES.get(template_name)
            if template:
                if not participants:
                    participants = template.get("participants")
                suffix = template.get("prompt_suffix", "")
                if suffix:
                    description = f"{description}\n\n{suffix}".strip()
        except ImportError:
            pass

    # Detect source: if running inside a kanban task, attribute to agent
    source_task_id = os.environ.get("HERMES_KANBAN_TASK", "")
    source = "agent" if source_task_id else "user"

    # Always try to resolve the project name — needed for AGENTS.md refresh,
    # motion rescue, and task routing even when participants/chair are set.
    resolved_project = ""
    try:
        from ..project_planner import get_heartbeat_member, get_project
        from ..agora.team_manager import get_team_for_project, get_team
        from ..agora.kanban_compat import kanban_db

        # 1. Resolve project name from source task
        conn = kanban_db.connect()
        try:
            if source_task_id:
                task = kanban_db.get_task(conn, source_task_id)
                if task and task.tenant:
                    resolved_project = task.tenant.replace("agora-", "")
        finally:
            conn.close()

        # 2. If no project from task, try the active project
        if not resolved_project:
            try:
                from ..project_planner import list_projects
                for p in list_projects():
                    if p.get("status") == "active":
                        resolved_project = p["name"]
                        break
            except Exception:
                pass

        # 3. Get heartbeat_member as default chair (only if not provided)
        if resolved_project and not chair:
            chair = get_heartbeat_member(resolved_project) or ""

        # 4. Get team participants + default max_steps (only if not provided)
        if resolved_project and (not participants or max_steps == 30):
            proj = get_project(resolved_project)
            if proj and proj.get("team"):
                    team = get_team(proj["team"])
                    if team:
                        if not participants:
                            participants = [w["name"] for w in team.get("workers", [])]
                        if max_steps == 30 and team.get("default_max_steps"):
                            max_steps = team["default_max_steps"]
    except Exception:
        pass

    # Validate every name before it reaches `hermes -p <name>`: an unchecked
    # string would let a discussion select (or create) a profile the operator
    # never registered, and the speaker subprocess runs as that profile.
    try:
        from ..agora.worker_manager import get_worker, list_workers

        candidates = ([chair] if chair else []) + list(participants or [])
        unknown = sorted({n for n in candidates if n and not get_worker(n)})
        if unknown:
            known = [w.get("name") for w in list_workers() if w.get("name")]
            return {
                "error": "Unknown worker(s): " + ", ".join(unknown),
                "hint": "Only registered workers can participate in a discussion. "
                        "Create them with agora_create_worker, or omit chair/participants "
                        "to use the project team.",
                "available_workers": known,
            }
    except Exception as exc:
        logger.warning("Worker registry validation skipped: %s", exc)

    # Create the motion (2.0: motion is a Kanban sub-task of the project's
    # chat root — so it requires an active project).
    try:
        motion = db.create_motion(
            title=title,
            description=description + (f"\n\nContext: {context}" if context else ""),
            max_rounds=rounds,
            source=source,
            source_task_id=source_task_id or "",
            blocking=blocking,
            participants=participants,
            chair=chair,
            max_steps=max_steps,
            project=resolved_project,
        )
    except ValueError as exc:
        return {
            "error": str(exc),
            "hint": "agora_raise_motion requires an active project (the motion lives on the project's team channel). Start a project first with agora_start_project.",
        }

    # Refresh AGENTS.md so the new motion shows up in the active discussions list
    if resolved_project:
        try:
            from ..project_planner import update_project_agents_md
            update_project_agents_md(resolved_project)
        except Exception:
            pass

    motion_id = motion["id"]

    # If blocking, block the current kanban task
    if blocking and source_task_id:
        try:
            from ..agora.kanban_compat import kanban_db
            conn = kanban_db.connect()
            try:
                kanban_db.block_task(
                    conn, source_task_id,
                    reason=f"Waiting for Agora motion {motion_id}",
                    kind="dependency",
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:
            logger.warning("Failed to block source task: %s", exc)

    # Event-driven discussion trigger: spawn the discussion driver immediately
    # if we know both the chair and participants.  This avoids waiting up to
    # 15 minutes for the leader heartbeat to pick it up.
    spawn_status = None
    if chair and participants:
        try:
            from ..agora.discussion.agent_spawn import spawn_discussion_driver

            # Resolve workdir from the project registry if possible
            spawn_workdir = ""
            spawn_project = ""
            try:
                from ..agora.utils import get_registry_dir, safe_name
                if source_task_id:
                    from ..agora.kanban_compat import kanban_db
                    conn = kanban_db.connect()
                    try:
                        task = kanban_db.get_task(conn, source_task_id)
                        if task and task.tenant:
                            spawn_project = task.tenant
                    finally:
                        conn.close()
                # Fallback: use the resolved project name from the motion
                if not spawn_project and resolved_project:
                    spawn_project = resolved_project
                if spawn_project:
                    proj_file = get_registry_dir("projects") / f"{safe_name(spawn_project)}.json"
                    if proj_file.exists():
                        import json as _json
                        proj = _json.loads(proj_file.read_text())
                        spawn_workdir = proj.get("workdir", "")
            except Exception:
                pass

            spawn_status = spawn_discussion_driver(
                motion_id=motion_id,
                chair=chair,
                participants=participants,
                workdir=spawn_workdir,
                project_name=spawn_project,
                max_steps=max_steps,
            )
            logger.info(
                "Event-driven discussion spawned for motion %s: %s",
                motion_id, spawn_status.get("status"),
            )
        except Exception as exc:
            logger.warning(
                "Failed to spawn discussion driver for motion %s: %s "
                "(motion created, will be picked up by leader heartbeat)",
                motion_id, exc,
            )

    # Build the return message
    if spawn_status and spawn_status.get("status") == "spawned":
        msg = (
            "Motion created and discussion driver spawned immediately. "
            f"Chair: {chair}. Log: {spawn_status.get('log', '')}. "
            "Use agora_get_result to check the outcome."
        )
    elif chair and participants:
        msg = (
            "Motion created. Discussion driver spawn failed — will be "
            "triggered by the leader heartbeat. Use agora_get_result to check."
        )
    else:
        msg = (
            "Motion created. The discussion will be triggered by the leader "
            "heartbeat or the plugin API. Use agora_get_result to check the outcome."
        )

    return {
        "motion_id": motion_id,
        "title": title,
        "status": "discussing",
        "chair": chair or "(unassigned — will be resolved by leader heartbeat)",
        "participants": participants or ["architect", "developer", "reviewer"],
        "max_steps": max_steps,
        "message": msg,
    }


def _handle_create_task(ctx: Any, args: dict) -> dict:
    """Handle agora_create_task — create a kanban task via Python API.

    Uses kanban_db.create_task() directly instead of `hermes kanban add` CLI,
    avoiding the false "No gateway is running" warning that triggers when
    the calling profile differs from the default profile where the gateway
    actually runs.
    """
    title = args.get("title", "")
    if not title or not title.strip():
        return {"error": "title is required"}

    assignee = args.get("assignee") or None
    body = args.get("body", "")
    project = args.get("project", "")
    status = args.get("status", "ready")

    # Determine the kanban board/tenant for this project. Must go through the
    # same helper the project registry uses: assembling the prefix here would
    # not match the board for any name safe_name() rewrites (spaces, "/"), and
    # the task would then fall outside the project's scope — missing from status
    # counts, skipped by stop_project's cleanup, refused by agora_close_task.
    from ..project_planner import agora_board_for
    tenant = None
    if project:
        tenant = agora_board_for(project)
    else:
        # Try to detect the active project from the registry
        try:
            from ..project_planner import list_projects
            for p in list_projects():
                if p.get("status") == "active":
                    tenant = p.get("board") or agora_board_for(p.get("name", ""))
                    break
        except Exception:
            pass

    # Map assignee to a real worker profile if it's a role name
    if assignee and project:
        try:
            from ..agora.team_manager import get_team_for_project, get_team, get_assignee_for_role
            team = get_team_for_project(project)
            if not team:
                try:
                    from ..project_planner import get_project
                    proj = get_project(project)
                    if proj and proj.get("team"):
                        team = get_team(proj["team"])
                except Exception:
                    pass
            if team:
                picked = get_assignee_for_role(team["name"], assignee)
                if picked:
                    assignee = picked
                else:
                    # An unknown role used to be written to the task verbatim:
                    # the dispatcher then tried to spawn a worker profile that
                    # does not exist, and the task crash-looped as `running`
                    # forever (#4). Accept a concrete worker name, reject
                    # anything else with the roles the team actually has.
                    workers = team.get("workers") or []
                    worker_names = {w.get("name") for w in workers if w.get("name")}
                    valid_roles = sorted(
                        set(team.get("role_map") or {})
                        | {w.get("role") for w in workers if w.get("role")}
                    )
                    if assignee not in worker_names:
                        if assignee in valid_roles:
                            # The role exists but has no worker behind it: the
                            # task would crash-loop exactly like an unknown
                            # role, so say which case this is rather than
                            # claiming the role is invalid.
                            return {
                                "error": (
                                    f"Role '{assignee}' has no worker on team "
                                    f"'{team.get('name', '?')}'"
                                ),
                                "hint": f"Valid roles: {', '.join(valid_roles)}",
                            }
                        return {
                            "error": (
                                f"Invalid assignee '{assignee}' — not a role or "
                                f"worker on team '{team.get('name', '?')}'"
                            ),
                            "hint": f"Valid roles: {', '.join(valid_roles)}",
                        }
        except Exception:
            pass

    try:
        from ..agora.kanban_compat import kanban_db
        conn = kanban_db.connect()
        try:
            task_id = kanban_db.create_task(
                conn,
                title=title[:200],
                body=body,
                assignee=assignee,
                workspace_kind="scratch",
                tenant=tenant,
                triage=(status == "triage"),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        logger.error("agora_create_task failed: %s", exc)
        return {"error": f"Failed to create task: {exc}"}

    logger.info("Created kanban task %s: %s (assignee=%s, tenant=%s)",
                task_id, title[:80], assignee, tenant)

    return {
        "task_id": task_id,
        "title": title[:200],
        "assignee": assignee or "(unassigned)",
        "status": status,
        "project": project or "(auto-detected)",
        "message": f"Task {task_id} created. The dispatcher will pick it up automatically.",
    }


def _handle_agora_command(ctx: Any, raw_args: str) -> str | None:
    """Handle /agora slash command.

    Usage:
        /agora discuss <topic>       — start a discussion
        /agora list                   — list active discussions
        /agora show <motion_id>      — show discussion messages
        /agora result <motion_id>    — show discussion result
    """
    from ..agora.storage import motions_kanban as db
    parts = raw_args.strip().split(None, 1)
    if not parts:
        return (
            "🏛️ **Agora** — multi-role deliberation\n\n"
            "Usage:\n"
            "  `/agora discuss <topic>` — start a discussion\n"
            "  `/agora list` — list active discussions\n"
            "  `/agora show <motion_id>` — show discussion messages\n"
            "  `/agora result <motion_id>` — show discussion result"
        )

    sub = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ""

    if sub == "discuss":
        if not arg:
            return "Usage: `/agora discuss <topic>`"

        # Create motion — discussion will be triggered by leader heartbeat
        # or plugin API, not here.
        motion = db.create_motion(
            title=arg,
            description="",
            max_rounds=3,
            source="user",
        )
        motion_id = motion["id"]

        chair = motion.get("chair", "")
        participants = motion.get("participants", ["architect", "developer", "reviewer"])

        return (
            f"🏛️ Discussion created: **{arg}**\n"
            f"Motion ID: `{motion_id}`\n"
            f"Chair: {chair or '(unassigned)'}\n"
            f"Participants: {', '.join(participants)}\n\n"
            f"To start the discussion, ask the agent:\n"
            f"  \"Use agora_raise_motion to discuss: {arg}\"\n"
            f"Or trigger via the Dashboard API."
        )

    elif sub == "list":
        motions = db.list_motions(status_filter="all", limit=10)
        if not motions:
            return "No discussions yet. Use `/agora discuss <topic>` to start one."

        lines = ["📋 **Discussions**", ""]
        for m in motions:
            status_icon = "✅" if m["status"] == "closed" else "🔄"
            decision = f" → {m['decision']}" if m.get("decision") else ""
            source_tag = f" [{m['source']}]" if m.get("source") != "user" else ""
            lines.append(
                f"{status_icon} `{m['id']}` {m['title'][:60]}{decision}{source_tag}"
            )
        return "\n".join(lines)

    elif sub == "show":
        if not arg:
            return "Usage: `/agora show <motion_id>`"

        motion = db.get_motion(arg.strip())
        if motion is None:
            return f"Motion `{arg}` not found."

        messages = db.get_messages(arg.strip())
        if not messages:
            return f"Motion `{arg}` — no messages yet."

        lines = [
            f"🏛️ **{motion['title']}**",
            f"Status: {motion['status']} | Round: {motion['current_round']}/{motion['max_rounds']}",
            "",
        ]
        for m in messages:
            lines.append(f"**[{m['role']} R{m['round_num']}]** ({m['stance']})")
            lines.append(m["content"][:500])
            lines.append("")

        return "\n".join(lines)

    elif sub == "result":
        if not arg:
            return "Usage: `/agora result <motion_id>`"

        motion = db.get_motion(arg.strip())
        if motion is None:
            return f"Motion `{arg}` not found."

        if motion["status"] != "closed":
            return f"Motion `{arg}` is still {motion['status']}."

        lines = [
            f"✅ **{motion['title']}**",
            f"Decision: **{motion.get('decision', '?')}**",
            f"Summary: {motion.get('rationale', '')}",
            "",
            "**Action Items:**",
        ]
        for ai in motion.get("action_items", []):
            lines.append(f"  • {ai}")

        return "\n".join(lines)

    else:
        return f"Unknown subcommand: `{sub}`. Try: discuss, list, show, result"


# ---------------------------------------------------------------------------
# Self-drive project management tools
# ---------------------------------------------------------------------------

_START_PROJECT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Short project name (e.g. 'docmind')"},
        "workdir": {"type": "string", "description": "Absolute path to the project repository. Required for new projects; ignored if project already exists.", "default": ""},
        "goal": {"type": "string", "description": "High-level project goal. Preserved if project already exists; only overrides if non-empty.", "default": ""},
        "description": {"type": "string", "description": "Detailed project description", "default": ""},
        "stop_condition": {"type": "string", "description": "Natural-language stop condition. Preserved if project already exists; only overrides if non-empty.", "default": ""},
        "initial_topic": {"type": "string", "description": "First discussion topic. If empty, planner auto-generates.", "default": ""},
        "max_rounds": {"type": "integer", "description": "Maximum planning rounds before stopping", "default": 10},
        "team": {"type": "string", "description": "Team name for assignee routing. Preserved if project already exists.", "default": ""},
        "heartbeat_member": {"type": "string", "description": "Worker name to wake on heartbeat (usually a leader). Preserved if project already exists; only overrides if non-empty.", "default": ""},
        "heartbeat_minutes": {"type": "integer", "description": "Heartbeat interval in minutes", "default": 15},
        "allow_unattended": {"type": "boolean", "description": "Run this project's workers and leader with --yolo --accept-hooks (tool approvals bypassed). Off by default; without it flagged writes and shell commands fail closed.", "default": False},
    },
    "required": ["name"],
}

_STOP_PROJECT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Project name to stop"},
    },
    "required": ["name"],
}

_PROJECT_STATUS_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Project name (empty = list all)", "default": ""},
    },
}


def _register_chat_tools(ctx: Any) -> None:
    """Register the 2.0 chat-bus tools: agora_message + agora_read_chat.

    The chat root is a persistent Kanban task per project (see agora.chat).
    Workers post ``[agora:msg]`` comments and pull their unseen messages via
    notify cursors — no separate DB, no broadcast fan-out.
    """
    from ..agora import chat as _chat

    # --- Tool: agora_message ---
    _MESSAGE_SCHEMA = {
        "type": "object",
        "properties": {
            "project": {"type": "string", "description": "Project name whose team channel to post to."},
            "type": {
                "type": "string",
                "enum": ["progress", "blocking", "mention"],
                "description": "Message kind: progress (status update), blocking (hit a blocker), mention (@ a teammate).",
            },
            "content": {"type": "string", "description": "The message body you composed."},
            "target": {"type": "string", "description": "Teammate to @ (required when type='mention')."},
        },
        "required": ["project", "type", "content"],
    }

    def _message_handler(args: dict, **kwargs) -> dict:
        project = args.get("project", "")
        msg_type = args.get("type", "")
        content = args.get("content", "")
        target = args.get("target", "")
        if not project:
            return {"error": "project is required"}
        try:
            from ..project_planner import get_project
            from ..agora.kanban_compat import kanban_db as _kdb
            proj = get_project(project)
            if proj is None:
                return {"error": f"Project '{project}' not found"}
            root_id = proj.get("chat_root_id", "")
            if not root_id:
                return {"error": f"Project '{project}' has no chat channel yet"}
            # Author: the calling worker's profile, else the caller identity.
            author = os.environ.get("HERMES_PROFILE") or args.get("author") or "agent"
            conn = _kdb.connect()
            try:
                cid = _chat.post_message(
                    conn, root_id=root_id, author=author, msg_type=msg_type,
                    content=content, target=target or None,
                )
                return {"status": "posted", "comment_id": cid, "project": project}
            finally:
                conn.close()
        except Exception as exc:
            logger.error("agora_message failed: %s", exc)
            return {"error": str(exc)}

    ctx.register_tool(
        name="agora_message",
        toolset="agora",
        schema=_MESSAGE_SCHEMA,
        handler=_wrap_handler(_message_handler),
        description="Post a message to your team's shared channel. Use for progress updates ('done with X'), blockers ('stuck on Y, need input'), or @-mentioning a teammate to coordinate. Fire-and-forget like texting — it does not return a reply. Key params: project (str, REQUIRED) — project name; type (str, REQUIRED: progress|blocking|mention); content (str, REQUIRED) — the message; target (str) — teammate name for mention. Returns {status, comment_id}. Example: agora_message({\"project\": \"myapp\", \"type\": \"mention\", \"target\": \"architect\", \"content\": \"API signature changed, please update the schema\"}).",
        emoji="💬",
    )

    # --- Tool: agora_read_chat ---
    _READ_CHAT_SCHEMA = {
        "type": "object",
        "properties": {
            "project": {"type": "string", "description": "Project name whose channel to read."},
            "limit": {"type": "integer", "description": "Max recent messages to return (default 20).", "default": 20},
        },
        "required": ["project"],
    }

    def _read_chat_handler(args: dict, **kwargs) -> dict:
        project = args.get("project", "")
        limit = args.get("limit", 20)
        if not project:
            return {"error": "project is required"}
        try:
            from ..project_planner import get_project
            from ..agora.kanban_compat import kanban_db as _kdb
            proj = get_project(project)
            if proj is None:
                return {"error": f"Project '{project}' not found"}
            root_id = proj.get("chat_root_id", "")
            if not root_id:
                return {"messages": [], "total": 0}
            conn = _kdb.connect()
            try:
                msgs = _chat.read_recent(conn, root_id=root_id, worker="*", limit=limit)
                return {"messages": msgs, "total": len(msgs)}
            finally:
                conn.close()
        except Exception as exc:
            logger.error("agora_read_chat failed: %s", exc)
            return {"error": str(exc)}

    ctx.register_tool(
        name="agora_read_chat",
        toolset="agora",
        schema=_READ_CHAT_SCHEMA,
        handler=_wrap_handler(_read_chat_handler),
        description="Read recent messages from your team's shared channel. Use to catch up on what teammates reported — progress notes, blockers, @-mentions — before acting. Key params: project (str, REQUIRED) — project name; limit (int, default 20). Returns {messages: [{type, author, content, target, created_at}], total}. Example: agora_read_chat({\"project\": \"myapp\", \"limit\": 10}).",
        emoji="📖",
    )

    logger.info("Registered 2 chat bus tools")


def _register_project_tools(ctx: Any) -> None:
    """Register self-drive project management tools."""

    async def _start_project_handler(args: dict, **kwargs) -> dict:
        from ..project_planner import start_project
        name = args.get("name", "")
        workdir = args.get("workdir", "")
        goal = args.get("goal", "")
        description = args.get("description", "")
        stop_condition = args.get("stop_condition", "")
        initial_topic = args.get("initial_topic", "")
        max_rounds = args.get("max_rounds", 10)
        team = args.get("team", "") or None
        heartbeat_member = args.get("heartbeat_member", "") or None
        heartbeat_minutes = args.get("heartbeat_minutes", 15)
        allow_unattended = bool(args.get("allow_unattended", False))
        if not name:
            return {"error": "name is required"}
        return start_project(
            project_name=name, workdir=workdir, goal=goal,
            description=description, stop_condition=stop_condition,
            initial_topic=initial_topic, max_rounds=max_rounds,
            team=team, heartbeat_member=heartbeat_member,
            heartbeat_minutes=heartbeat_minutes,
            allow_unattended=allow_unattended,
        )

    ctx.register_tool(
        name="agora_start_project",
        toolset="agora",
        schema=_START_PROJECT_SCHEMA,
        handler=_wrap_handler_async(_start_project_handler),
        is_async=True,
        description="Start a self-driving development project that autonomously plans, discusses, and dispatches tasks until the goal is met. Use to kick off a new project or resume an existing one. Key params: name (str, REQUIRED) — short project name; workdir (str) — absolute path to the repo (required for new projects); goal (str) — high-level goal; description (str) — detailed description; stop_condition (str) — natural-language completion criteria; initial_topic (str) — first discussion topic; max_rounds (int, default 10); team (str) — team name for assignee routing; heartbeat_member (str) — worker to wake on heartbeat; heartbeat_minutes (int, default 15). Returns project state dict with status, rounds, and plan. Example: agora_start_project({\"name\": \"myapp\", \"workdir\": \"/home/me/myapp\", \"goal\": \"Ship v1.0\"}).",
        emoji="🚀",
    )

    async def _stop_project_handler(args: dict, **kwargs) -> dict:
        from ..project_planner import stop_project
        name = args.get("name", "")
        if not name:
            return {"error": "name is required"}
        return stop_project(name)

    ctx.register_tool(
        name="agora_stop_project",
        toolset="agora",
        schema=_STOP_PROJECT_SCHEMA,
        handler=_wrap_handler_async(_stop_project_handler),
        is_async=True,
        description="Stop a self-driving project, halting its heartbeat and task dispatch. Use when a project is done, off-track, or needs to be paused. Key params: name (str, REQUIRED) — the project name to stop. Returns the updated project state dict with status set to stopped. Example: agora_stop_project({\"name\": \"myapp\"}).",
        emoji="🛑",
    )

    def _project_status_handler(args: dict, **kwargs) -> dict:
        from ..project_planner import get_project, list_projects
        name = args.get("name", "")
        if name:
            data = get_project(name)
            if data is None:
                return {"error": f"Project '{name}' not found"}
            return data
        return {"projects": list_projects()}

    ctx.register_tool(
        name="agora_project_status",
        toolset="agora",
        schema=_PROJECT_STATUS_SCHEMA,
        handler=_wrap_handler(_project_status_handler),
        description="Check the status of self-driving projects — current round, plan, tasks, and heartbeat state. Use to monitor progress or verify a project is running. Key params: name (str, default \"\") — project name; if omitted, lists all projects. Returns a single project dict (with goal, status, rounds, plan, team, workdir) when name is given, or {projects: [...]} when name is empty. Returns {error} if the named project is not found. Example: agora_project_status({\"name\": \"myapp\"}).",
        emoji="📊",
    )

    # --- Tool: agora_update_project ---
    _UPDATE_PROJECT_SCHEMA = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Project name to update"},
            "goal": {"type": "string", "description": "New high-level goal (omit to keep current)", "default": ""},
            "description": {"type": "string", "description": "New project description (omit to keep current)", "default": ""},
            "stop_condition": {"type": "string", "description": "New stop condition (omit to keep current). Set to empty string to clear.", "default": ""},
            "reactivate": {"type": "boolean", "description": "Set to True to reactivate a completed/stopped project with the new goal.", "default": False},
        },
        "required": ["name"],
    }

    async def _update_project_handler(args: dict, **kwargs) -> dict:
        from ..project_planner import update_project
        name = args.get("name", "")
        if not name:
            return {"error": "name is required"}
        # Empty string = clear, None = not provided (keep current)
        goal = args.get("goal") if args.get("goal") else None
        description = args.get("description") if args.get("description") else None
        stop_condition = args.get("stop_condition") if args.get("stop_condition") else None
        reactivate = args.get("reactivate", False)
        return update_project(name, goal=goal, description=description,
                              stop_condition=stop_condition, reactivate=reactivate)

    ctx.register_tool(
        name="agora_update_project",
        toolset="agora",
        schema=_UPDATE_PROJECT_SCHEMA,
        handler=_wrap_handler_async(_update_project_handler),
        is_async=True,
        description="Update a project's goal, description, or stop condition mid-flight; automatically refreshes AGENTS.md so workers see the new direction. Use reactivate=true to restart a completed/stopped project with a new goal. Key params: name (str, REQUIRED) — project name; goal (str) — new high-level goal (omit to keep current); description (str) — new description (omit to keep); stop_condition (str) — new stop condition (empty string clears it); reactivate (bool, default false). Returns the updated project state dict. Example: agora_update_project({\"name\": \"myapp\", \"goal\": \"Ship v2.0 with auth\", \"reactivate\": true}).",
        emoji="🔄",
    )

    logger.info("Registered 4 project management tools")


# --------------------------------------------------------------------------- #
#  Worker & Team management tools                                             #
# --------------------------------------------------------------------------- #

_CREATE_WORKER_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Profile name (lowercase alphanumeric, e.g. alice)"},
        "role": {
            "type": "string",
            "enum": ["architect", "developer", "reviewer", "tester", "devops"],
            "description": "Role template to use",
        },
        "clone_from": {"type": "string", "description": "Source profile to clone config from (optional — defaults to copying global config.yaml)"},
        "model": {"type": "string", "description": "Override model for this worker (optional)", "default": ""},
    },
    "required": ["name", "role"],
}

_LIST_WORKERS_SCHEMA = {"type": "object", "properties": {}}
_REMOVE_WORKER_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Worker profile name to remove"},
        "delete_profile": {"type": "boolean", "description": "Also delete the Hermes profile directory", "default": True},
    },
    "required": ["name"],
}
_LIST_TEMPLATES_SCHEMA = {"type": "object", "properties": {}}
_CREATE_TEAM_SCHEMA = {
    "type": "object",
    "properties": {
        "team_name": {"type": "string", "description": "Unique team name"},
        "workers": {"type": "array", "items": {"type": "string"}, "description": "Worker profile names to include"},
        "project": {"type": "string", "description": "Project to bind this team to (optional)", "default": ""},
    },
    "required": ["team_name", "workers"],
}
_LIST_TEAMS_SCHEMA = {"type": "object", "properties": {}}
_REMOVE_TEAM_SCHEMA = {
    "type": "object",
    "properties": {
        "team_name": {"type": "string", "description": "Team name to remove"},
    },
    "required": ["team_name"],
}


def _register_worker_tools(ctx: Any) -> None:
    """Register worker and team management tools."""

    async def _create_worker_handler(args: dict, **kwargs) -> dict:
        from ..agora.worker_manager import create_worker
        return create_worker(
            name=args.get("name", ""),
            role=args.get("role", ""),
            clone_from=args.get("clone_from"),  # None by default — copy global config.yaml
            model=args.get("model", "") or None,
        )

    ctx.register_tool(
        name="agora_create_worker", toolset="agora", schema=_CREATE_WORKER_SCHEMA,
        handler=_wrap_handler_async(_create_worker_handler), is_async=True,
        description="Create a worker profile from a role template — generates config, SOUL.md (identity), memory, and skills directory. Use to add a new team member (architect, developer, reviewer, tester, or devops) to the Agora registry. A worker can participate in multiple projects. Key params: name (str, REQUIRED) — profile name (lowercase alphanumeric, e.g. 'alice'); role (str, REQUIRED: architect|developer|reviewer|tester|devops); clone_from (str, optional) — source profile to clone config from; model (str, optional) — override model for this worker. Returns the created worker's profile info. Example: agora_create_worker({\"name\": \"alice\", \"role\": \"developer\"}).",
        emoji="\U0001f464",
    )

    def _list_workers_handler(args: dict, **kwargs) -> dict:
        from ..agora.worker_manager import list_workers
        return {"workers": list_workers()}

    ctx.register_tool(
        name="agora_list_workers", toolset="agora", schema=_LIST_WORKERS_SCHEMA,
        handler=_wrap_handler(_list_workers_handler),
        description="List all registered Agora worker profiles. Use to see which workers exist, their roles, and which teams they belong to. Takes no parameters. Returns {workers: [{name, role, ...}]}. Example: agora_list_workers({}).",
        emoji="\U0001f465",
    )

    async def _remove_worker_handler(args: dict, **kwargs) -> dict:
        from ..agora.worker_manager import remove_worker
        return remove_worker(args.get("name", ""), delete_profile=args.get("delete_profile", True))

    ctx.register_tool(
        name="agora_remove_worker", toolset="agora", schema=_REMOVE_WORKER_SCHEMA,
        handler=_wrap_handler_async(_remove_worker_handler), is_async=True,
        description="Remove a worker from the Agora registry and optionally delete its Hermes profile directory. Use to retire or clean up a worker that is no longer needed. Key params: name (str, REQUIRED) — worker profile name to remove; delete_profile (bool, default true) — also delete the Hermes profile directory on disk. Returns a confirmation dict with the removed worker name. Example: agora_remove_worker({\"name\": \"alice\", \"delete_profile\": false}).",
        emoji="\U0001f5d1\ufe0f",
    )

    def _list_templates_handler(args: dict, **kwargs) -> dict:
        from ..agora.worker_templates import list_templates
        return {"templates": list_templates()}

    ctx.register_tool(
        name="agora_list_templates", toolset="agora", schema=_LIST_TEMPLATES_SCHEMA,
        handler=_wrap_handler(_list_templates_handler),
        description="List available role templates for creating workers (e.g. architect, developer, reviewer, tester, devops). Use to discover which roles are available before calling agora_create_worker. Takes no parameters. Returns {templates: [{name, role, description, ...}]}. Example: agora_list_templates({}).",
        emoji="\U0001f4cb",
    )

    async def _create_team_handler(args: dict, **kwargs) -> dict:
        from ..agora.team_manager import create_team
        return create_team(
            team_name=args.get("team_name", ""),
            worker_names=args.get("workers", []),
            project=args.get("project", "") or None,
        )

    ctx.register_tool(
        name="agora_create_team", toolset="agora", schema=_CREATE_TEAM_SCHEMA,
        handler=_wrap_handler_async(_create_team_handler), is_async=True,
        description="Create a team by selecting existing workers — a team is the assignee pool for a project. Use after creating workers, to group them so a project can route tasks to the right roles. The same worker can be on multiple teams. Key params: team_name (str, REQUIRED) — unique team name; workers (list[str], REQUIRED) — worker profile names to include; project (str, optional) — project to bind this team to. Returns the created team dict with name and worker list. Example: agora_create_team({\"team_name\": \"team-alpha\", \"workers\": [\"alice\", \"bob\"], \"project\": \"myapp\"}).",
        emoji="\U0001f91d",
    )

    def _list_teams_handler(args: dict, **kwargs) -> dict:
        from ..agora.team_manager import list_teams
        return {"teams": list_teams()}

    ctx.register_tool(
        name="agora_list_teams", toolset="agora", schema=_LIST_TEAMS_SCHEMA,
        handler=_wrap_handler(_list_teams_handler),
        description="List all registered teams and their member workers. Use to inspect which teams exist and who is on each. Takes no parameters. Returns {teams: [{name, workers: [...], project, ...}]}. Example: agora_list_teams({}).",
        emoji="\U0001f3c6",
    )

    async def _remove_team_handler(args: dict, **kwargs) -> dict:
        from ..agora.team_manager import remove_team
        return remove_team(args.get("team_name", ""))

    ctx.register_tool(
        name="agora_remove_team", toolset="agora", schema=_REMOVE_TEAM_SCHEMA,
        handler=_wrap_handler_async(_remove_team_handler), is_async=True,
        description="Remove a team from the Agora registry. Use to disband a team that is no longer needed; workers themselves are not deleted, only the team grouping. Key params: team_name (str, REQUIRED) — the team name to remove. Returns a confirmation dict with the removed team name. Example: agora_remove_team({\"team_name\": \"team-alpha\"}).",
        emoji="\U0001f4a5",
    )

    # --- Tool: agora_close_task ---
    _CLOSE_TASK_SCHEMA = {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "The kanban task ID to close (e.g. 't_abc123')"},
            "action": {"type": "string", "enum": ["complete", "cancel"],
                       "description": "complete = mark as done; cancel = archive the task"},
            "summary": {"type": "string", "description": "Optional summary of why this task is being closed"},
        },
        "required": ["task_id", "action"],
    }

    def _close_task_handler(args: dict, **kwargs) -> dict:
        """Close a stale or completed kanban task.

        This lets the leader clean up stale blocked/running tasks without
        needing the kanban CLI or HERMES_KANBAN_TASK env var. Uses the
        kanban_db Python API directly.

        NOTE: Code review submissions no longer go through this tool —
        developers use the native `kanban_request_review` tool instead,
        which has worker-ownership checks and full review provenance.
        """
        task_id = args.get("task_id", "")
        action = args.get("action", "complete")
        summary = args.get("summary", "")

        if not task_id:
            return {"error": "task_id is required"}

        try:
            from ..agora.kanban_compat import kanban_db as _kdb
            from ..project_planner import is_agora_owned_task
            conn = _kdb.connect()
            try:
                task = _kdb.get_task(conn, task_id)
                if task is None:
                    return {"error": f"Task '{task_id}' not found"}

                # Only tasks on an Agora project board may be closed here: an
                # unchecked id would let a caller complete or archive an
                # arbitrary kanban task outside the plugin's own board.
                if not is_agora_owned_task(task):
                    return {
                        "error": f"Task '{task_id}' is not on an Agora project board "
                                 f"(tenant={(getattr(task, 'tenant', '') or '(none)')!r})",
                        "hint": "agora_close_task only closes tasks belonging to this "
                                "plugin's projects. Use the native kanban tools for others.",
                    }

                if action == "complete":
                    _kdb.complete_task(conn, task_id, summary=summary or "Closed by leader via agora_close_task")
                    conn.commit()
                    return {"status": "completed", "task_id": task_id, "title": task.title}
                elif action == "cancel":
                    _kdb.archive_task(conn, task_id)
                    conn.commit()
                    return {"status": "archived", "task_id": task_id, "title": task.title}
                else:
                    return {"error": f"Unknown action: {action}"}
            finally:
                conn.close()
        except Exception as exc:
            logger.error("agora_close_task failed: %s", exc)
            return {"error": str(exc)}

    ctx.register_tool(
        name="agora_close_task",
        toolset="agora",
        schema=_CLOSE_TASK_SCHEMA,
        handler=_wrap_handler(_close_task_handler),
        description="Close or cancel a kanban task. action='complete' marks done; action='cancel' archives. For code review submission, use the native kanban_request_review tool instead. Key params: task_id (str, REQUIRED); action (str, REQUIRED: complete|cancel); summary (str, optional). Returns {status, task_id, title}. Example: agora_close_task({\"task_id\": \"t_abc123\", \"action\": \"complete\"}).",
        emoji="✅",
    )

    logger.info("Registered 7 worker & team management tools + 1 task management tool")
