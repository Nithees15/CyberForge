# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab lifecycle state machine (ADR-0012).

The set of legal ``(status, action) -> status`` edges is declared once, here.
Every lifecycle endpoint consults it before doing any work, and every lab
response carries the currently-legal action set so the UI can disable buttons
rather than guess and produce a 409.

This module is pure: no I/O, no database, no Docker. That makes the rules
exhaustively unit-testable without any fixtures.
"""

from __future__ import annotations

from typing import Final

from app.core.errors import InvalidStateTransitionError
from app.models.enums import LabAction, LabStatus

#: (current status, action) -> resulting status.
LAB_TRANSITIONS: Final[dict[tuple[LabStatus, LabAction], LabStatus]] = {
    # -- from DRAFT: a lab that has never run can only be started or archived.
    (LabStatus.DRAFT, LabAction.START): LabStatus.PROVISIONING,
    (LabStatus.DRAFT, LabAction.ARCHIVE): LabStatus.ARCHIVED,
    # -- from PROVISIONING: only a stop (cancel) is accepted; success/failure
    #    transitions are driven internally, not by a user action.
    (LabStatus.PROVISIONING, LabAction.STOP): LabStatus.STOPPING,
    # -- from RUNNING
    (LabStatus.RUNNING, LabAction.STOP): LabStatus.STOPPING,
    (LabStatus.RUNNING, LabAction.SLEEP): LabStatus.SLEEPING,
    (LabStatus.RUNNING, LabAction.RESTART): LabStatus.PROVISIONING,
    (LabStatus.RUNNING, LabAction.SNAPSHOT): LabStatus.RUNNING,
    # -- from SLEEPING: resume restores it; stop releases RAM entirely.
    (LabStatus.SLEEPING, LabAction.RESUME): LabStatus.RUNNING,
    (LabStatus.SLEEPING, LabAction.STOP): LabStatus.STOPPING,
    (LabStatus.SLEEPING, LabAction.SNAPSHOT): LabStatus.SLEEPING,
    # -- from STOPPING (transient; a forced stop can be re-issued)
    (LabStatus.STOPPING, LabAction.STOP): LabStatus.STOPPED,
    # -- from STOPPED
    (LabStatus.STOPPED, LabAction.START): LabStatus.PROVISIONING,
    (LabStatus.STOPPED, LabAction.ARCHIVE): LabStatus.ARCHIVED,
    (LabStatus.STOPPED, LabAction.SNAPSHOT): LabStatus.STOPPED,
    (LabStatus.STOPPED, LabAction.RESTORE): LabStatus.STOPPED,
    # -- from ARCHIVED: read-only until unarchived.
    (LabStatus.ARCHIVED, LabAction.UNARCHIVE): LabStatus.STOPPED,
    # -- from ERROR: recoverable by stopping (cleanup) or restarting.
    (LabStatus.ERROR, LabAction.STOP): LabStatus.STOPPING,
    (LabStatus.ERROR, LabAction.START): LabStatus.PROVISIONING,
    (LabStatus.ERROR, LabAction.ARCHIVE): LabStatus.ARCHIVED,
}

#: Statuses from which a lab's *definition* may be edited. Editing a running
#: lab would desynchronise the declared state from the containers actually up.
EDITABLE_STATUSES: Final[frozenset[LabStatus]] = frozenset(
    {LabStatus.DRAFT, LabStatus.STOPPED, LabStatus.ERROR}
)

#: Statuses from which a lab may be deleted. A lab holding live containers must
#: be stopped first so no orphaned Docker resources are left behind.
DELETABLE_STATUSES: Final[frozenset[LabStatus]] = frozenset(
    {LabStatus.DRAFT, LabStatus.STOPPED, LabStatus.ARCHIVED, LabStatus.ERROR}
)

#: Statuses in which the lab holds allocated runtime resources.
RESOURCE_HOLDING_STATUSES: Final[frozenset[LabStatus]] = frozenset(
    {LabStatus.PROVISIONING, LabStatus.RUNNING, LabStatus.SLEEPING, LabStatus.STOPPING}
)

#: Transient states that a background reconcile is expected to move along.
TRANSIENT_STATUSES: Final[frozenset[LabStatus]] = frozenset(
    {LabStatus.PROVISIONING, LabStatus.STOPPING}
)

#: Human-readable explanation of each state, surfaced in the UI as tooltips.
STATUS_DESCRIPTIONS: Final[dict[LabStatus, str]] = {
    LabStatus.DRAFT: "Defined but never provisioned. No resources are allocated.",
    LabStatus.PROVISIONING: "Creating networks and containers.",
    LabStatus.RUNNING: "All services are up and reachable.",
    LabStatus.SLEEPING: "Containers are paused — CPU is free, memory is retained.",
    LabStatus.STOPPING: "Shutting containers down.",
    LabStatus.STOPPED: "Containers are stopped — memory is free, volumes are retained.",
    LabStatus.ARCHIVED: "Read-only. Runtime resources released; definition and snapshots kept.",
    LabStatus.ERROR: "The last lifecycle operation failed. See the status message.",
}


def allowed_actions(status: LabStatus) -> list[LabAction]:
    """Return every action legal from ``status``, in a stable display order."""
    actions = [action for (state, action) in LAB_TRANSITIONS if state is status]
    return sorted(set(actions), key=lambda a: list(LabAction).index(a))


def can_transition(status: LabStatus, action: LabAction) -> bool:
    return (status, action) in LAB_TRANSITIONS


def next_status(status: LabStatus, action: LabAction) -> LabStatus:
    """Resolve the resulting status, or raise a 409-mapped error.

    The error payload includes the legal action set so a client can recover
    without a second round-trip.
    """
    try:
        return LAB_TRANSITIONS[(status, action)]
    except KeyError:
        raise InvalidStateTransitionError(
            current=status.value,
            action=action.value,
            allowed=[a.value for a in allowed_actions(status)],
        ) from None


def ensure_editable(status: LabStatus) -> None:
    if status not in EDITABLE_STATUSES:
        raise InvalidStateTransitionError(
            current=status.value,
            action="edit",
            allowed=[a.value for a in allowed_actions(status)],
        )


def ensure_deletable(status: LabStatus) -> None:
    if status not in DELETABLE_STATUSES:
        raise InvalidStateTransitionError(
            current=status.value,
            action="delete",
            allowed=[a.value for a in allowed_actions(status)],
        )


def holds_resources(status: LabStatus) -> bool:
    return status in RESOURCE_HOLDING_STATUSES


def describe(status: LabStatus) -> str:
    return STATUS_DESCRIPTIONS.get(status, "Unknown state.")


def transition_graph() -> dict[str, dict[str, str]]:
    """Serialisable transition table, exposed at ``/labs/state-machine``.

    Publishing the machine lets the frontend (and plugin authors) reason about
    lifecycle rules without duplicating them.
    """
    graph: dict[str, dict[str, str]] = {status.value: {} for status in LabStatus}
    for (state, action), result in LAB_TRANSITIONS.items():
        graph[state.value][action.value] = result.value
    return graph
