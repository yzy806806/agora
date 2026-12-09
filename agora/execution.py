"""Agora 2.0 discussion↔execution converter.

The bridge that makes "discussion is execution" real:

    motion (adopted)  →  execution tasks (parents=[motion_id], so the
                         motion's conclusion is auto-injected as a parent
                         handoff into every worker's context)

    task (blocked)    →  motion (parents=[task_id], so the blocker's context
                         is auto-injected into the discussion)

Both directions lean on Hermes' parent handoff (``build_worker_context`` /
``_ctx_parent_results``) for context continuity — Agora writes no context-
shuttling code of its own.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from .kanban_compat import kanban_db as kb

logger = logging.getLogger(__name__)


def action_specs(items: list) -> list[dict]:
    """Normalise old string actions and structured actions before writing any cards."""
    if not isinstance(items, list):
        raise ValueError("action_items must be a list")
    specs = []
    for index, source in enumerate(items, 1):
        spec = {"item": source} if isinstance(source, str) else source
        if not isinstance(spec, dict) or not isinstance(spec.get("item"), str) or not spec["item"].strip():
            raise ValueError(f"Action {index} needs a non-empty item")
        deps = spec.get("depends_on", [])
        if not isinstance(deps, list) or any(type(n) is not int or not 1 <= n < index for n in deps):
            raise ValueError(f"Action {index} dependencies must refer to earlier items (1-based)")
        criteria = spec.get("acceptance_criteria", [])
        if isinstance(criteria, str):
            criteria = [criteria]
        if not isinstance(criteria, list) or any(not isinstance(x, str) for x in criteria):
            raise ValueError(f"Action {index} acceptance_criteria must be text or a list of text")
        owner = spec.get("owner") or ""
        if not isinstance(owner, str):
            raise ValueError(f"Action {index} owner must be text")
        specs.append({"item": spec["item"], "owner": owner.strip(), "depends_on": list(dict.fromkeys(deps)),
                      "acceptance_criteria": [x for x in criteria if x.strip()]})
    return specs


def motion_to_tasks(conn, *, motion_id: str, action_items: list[Any], title: str,
                    tenant: Optional[str] = None, assignee_map: Optional[dict[str, str]] = None) -> list[str]:
    """Create one dependency graph. Keep the motion as a direct parent of *every* card.

    The enclosing write transaction serialises core's lookup-before-insert across
    callers. Identity is the immutable motion + 1-based action index, not its title.
    Looking up archived cards too prevents a retry from resurrecting finished work.
    """
    specs = action_specs(action_items)
    made: list[str] = []
    with kb.write_txn(conn, allow_nested=True):
        parent = kb.get_task(conn, motion_id)
        if parent is None or (tenant is not None and parent.tenant != tenant):
            raise ValueError("Execution motion is missing or belongs to a different tenant")
        for index, spec in enumerate(specs, 1):
            key = f"agora:action:{motion_id}:{index}"
            existing = conn.execute("SELECT id, tenant FROM tasks WHERE idempotency_key = ?", (key,)).fetchone()
            if existing is not None:
                if existing["tenant"] != parent.tenant or motion_id not in kb.parent_ids(conn, existing["id"]):
                    raise ValueError("Conflicting action identity on this board")
                made.append(existing["id"])
                continue
            owner = spec["owner"]
            body = f"From Agora discussion: {title}\nMotion: {motion_id}\nAction {index}/{len(specs)}: {spec['item']}"
            if spec["acceptance_criteria"]:
                body += "\n\nAcceptance criteria:\n" + "\n".join("- " + x for x in spec["acceptance_criteria"])
            made.append(kb.create_task(conn, title=spec["item"][:200], body=body,
                                       assignee=(assignee_map or {}).get(owner, owner) or None,
                                       workspace_kind="scratch", tenant=parent.tenant,
                                       parents=[motion_id, *(made[i - 1] for i in spec["depends_on"])],
                                       idempotency_key=key))
    return made


def blocked_to_motion(
    conn,
    *,
    task_id: str,
    chat_root_id: str,
    title: str = "",
    participants: Optional[list[str]] = None,
    chair: str = "",
    tenant: Optional[str] = None,
) -> str:
    """Raise a motion from a blocked task.

    The motion's parent is the blocked task, so the blocker's context (body,
    result, comments) is auto-injected into the discussion. Participants
    default to [blocked task's assignee, "architect", "leader"].
    """
    from . import motion

    task = kb.get_task(conn, task_id)
    if task is None:
        raise ValueError(f"task {task_id} not found")
    if not title:
        title = f"Blocked: {task.title}"

    participants = participants or []
    if task.assignee and task.assignee not in participants:
        participants.insert(0, task.assignee)
    for default in ("architect", "leader"):
        if default not in participants:
            participants.append(default)

    motion_id = motion.create_motion(
        conn,
        chat_root_id=chat_root_id,
        title=title,
        description=task.body or task.title,
        participants=participants,
        chair=chair,
        source_task_id=task_id,
        project=(tenant or "").removeprefix("agora-"),
        tenant=tenant,
    )
    # Re-parent: motion depends on the blocked task for context handoff.
    kb.link_tasks(conn, parent_id=task_id, child_id=motion_id)
    logger.info("blocked→motion: task=%s motion=%s", task_id, motion_id)
    return motion_id
