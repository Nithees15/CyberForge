# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Role-based access control.

The permission model (ADR-0007) has two independent layers:

1. **Permissions** — ``resource:action`` grants attached to a role. These decide
   whether the caller may perform an action on that *class* of resource.
2. **Ownership** — whether the caller owns the specific instance. A permission
   such as ``lab:update`` allows editing *your own* labs; ``lab:manage_all``
   overrides ownership and allows editing anyone's.

Both layers are enforced in dependencies (``app.api.deps``), never ad hoc inside
endpoint bodies.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class Role(StrEnum):
    """Built-in roles. Custom roles may be added in the database at runtime."""

    ADMINISTRATOR = "administrator"
    INSTRUCTOR = "instructor"
    RESEARCHER = "researcher"
    STUDENT = "student"
    GUEST = "guest"


class Permission(StrEnum):
    """Every grant the platform understands, as ``resource:action``."""

    # -- labs
    LAB_READ = "lab:read"
    LAB_CREATE = "lab:create"
    LAB_UPDATE = "lab:update"
    LAB_DELETE = "lab:delete"
    LAB_CONTROL = "lab:control"  # start/stop/sleep/resume
    LAB_SNAPSHOT = "lab:snapshot"
    LAB_EXPORT = "lab:export"
    LAB_IMPORT = "lab:import"
    LAB_MANAGE_ALL = "lab:manage_all"  # act on labs owned by anyone

    # -- lab templates
    TEMPLATE_READ = "template:read"
    TEMPLATE_WRITE = "template:write"

    # -- containers
    CONTAINER_READ = "container:read"
    CONTAINER_CONTROL = "container:control"
    CONTAINER_LOGS = "container:logs"
    CONTAINER_EXEC = "container:exec"

    # -- images / volumes
    IMAGE_READ = "image:read"
    IMAGE_WRITE = "image:write"
    #: Deliberately separate from IMAGE_WRITE. Pulling an image runs nothing;
    #: building one executes `RUN` as root on the daemon's host, which is more
    #: privilege than any lab container is given (ADR-0054).
    IMAGE_BUILD = "image:build"
    VOLUME_READ = "volume:read"
    VOLUME_WRITE = "volume:write"

    # -- challenges / CTF
    #: See published challenges, submit answers, buy hints.
    CHALLENGE_PLAY = "challenge:play"
    #: Create challenges, set flags, publish, and read anyone's flag. Separate
    #: from play precisely because an author can see every answer.
    CHALLENGE_MANAGE = "challenge:manage"

    # -- exposure & workbench
    #: Publish a lab service to the host. Opens a hole in isolation, so
    #: instructor+ only.
    EXPOSURE_MANAGE = "exposure:manage"
    #: Use the HTTP payload workbench against a lab. Sends from inside the lab,
    #: so it is a researcher-and-up grant, not a privileged one.
    WORKBENCH_USE = "workbench:use"

    # -- networks
    NETWORK_READ = "network:read"
    NETWORK_WRITE = "network:write"
    NETWORK_DELETE = "network:delete"
    FIREWALL_READ = "firewall:read"
    FIREWALL_WRITE = "firewall:write"

    # -- storage
    STORAGE_READ = "storage:read"
    STORAGE_WRITE = "storage:write"
    STORAGE_DELETE = "storage:delete"

    # -- system / monitoring
    SYSTEM_READ = "system:read"
    SYSTEM_MANAGE = "system:manage"
    METRICS_READ = "metrics:read"

    # -- reports
    REPORT_READ = "report:read"
    REPORT_CREATE = "report:create"
    REPORT_DELETE = "report:delete"

    # -- plugins & marketplace
    PLUGIN_READ = "plugin:read"
    PLUGIN_MANAGE = "plugin:manage"

    # -- users & audit
    USER_READ = "user:read"
    USER_WRITE = "user:write"
    USER_DELETE = "user:delete"
    ROLE_MANAGE = "role:manage"
    AUDIT_READ = "audit:read"

    # -- notifications (self-scoped; no manage_all equivalent)
    NOTIFICATION_READ = "notification:read"

    # -- engagements & findings (the pen-testing domain)
    ENGAGEMENT_READ = "engagement:read"
    ENGAGEMENT_CREATE = "engagement:create"
    ENGAGEMENT_UPDATE = "engagement:update"
    ENGAGEMENT_DELETE = "engagement:delete"
    ENGAGEMENT_MANAGE_ALL = "engagement:manage_all"
    FINDING_READ = "finding:read"
    FINDING_WRITE = "finding:write"
    FINDING_DELETE = "finding:delete"

    # -- enterprise administration
    TEAM_READ = "team:read"
    TEAM_MANAGE = "team:manage"
    WEBHOOK_READ = "webhook:read"
    WEBHOOK_MANAGE = "webhook:manage"
    JOB_READ = "job:read"
    JOB_MANAGE = "job:manage"
    SCAN_READ = "scan:read"
    SCAN_RUN = "scan:run"
    IDP_MANAGE = "idp:manage"


#: Read-only grants shared by every authenticated role.
_BASE_READ: Final[frozenset[Permission]] = frozenset(
    {
        Permission.LAB_READ,
        Permission.TEMPLATE_READ,
        Permission.CONTAINER_READ,
        Permission.NETWORK_READ,
        Permission.STORAGE_READ,
        Permission.SYSTEM_READ,
        Permission.METRICS_READ,
        Permission.REPORT_READ,
        Permission.PLUGIN_READ,
        Permission.NOTIFICATION_READ,
        Permission.ENGAGEMENT_READ,
        Permission.FINDING_READ,
        Permission.TEAM_READ,
    }
)

_STUDENT: Final[frozenset[Permission]] = _BASE_READ | {
    Permission.LAB_CONTROL,
    Permission.CONTAINER_LOGS,
    Permission.REPORT_CREATE,
    # Solving challenges is the thing a student account exists to do.
    Permission.CHALLENGE_PLAY,
}

_RESEARCHER: Final[frozenset[Permission]] = _STUDENT | {
    Permission.LAB_CREATE,
    Permission.LAB_UPDATE,
    Permission.LAB_DELETE,
    Permission.LAB_SNAPSHOT,
    Permission.LAB_EXPORT,
    Permission.LAB_IMPORT,
    Permission.CONTAINER_CONTROL,
    Permission.IMAGE_READ,
    Permission.VOLUME_READ,
    Permission.VOLUME_WRITE,
    Permission.NETWORK_WRITE,
    Permission.NETWORK_DELETE,
    Permission.FIREWALL_READ,
    Permission.FIREWALL_WRITE,
    Permission.STORAGE_WRITE,
    Permission.STORAGE_DELETE,
    Permission.REPORT_DELETE,
    # A researcher runs their own assessments end to end.
    Permission.ENGAGEMENT_CREATE,
    Permission.ENGAGEMENT_UPDATE,
    Permission.ENGAGEMENT_DELETE,
    Permission.FINDING_WRITE,
    Permission.FINDING_DELETE,
    Permission.SCAN_READ,
    Permission.SCAN_RUN,
    # The workbench sends from inside the lab, opening nothing new, so a
    # researcher running their own assessment gets it.
    Permission.WORKBENCH_USE,
}

_INSTRUCTOR: Final[frozenset[Permission]] = _RESEARCHER | {
    # An author can read every flag, which is why it stops here rather than at
    # researcher — a researcher plays, an instructor sets the questions.
    Permission.CHALLENGE_MANAGE,
    # Exposing a service opens a hole in the isolation default, which is an
    # instructor's call rather than a researcher's.
    Permission.EXPOSURE_MANAGE,
    # Instructor, not researcher. A researcher can run whatever they like
    # *inside* a lab container, which is confined; a build runs as root on the
    # daemon's host, which is not.
    Permission.IMAGE_BUILD,
    Permission.LAB_MANAGE_ALL,
    Permission.TEMPLATE_WRITE,
    Permission.USER_READ,
    Permission.AUDIT_READ,
    Permission.ENGAGEMENT_MANAGE_ALL,
    Permission.TEAM_MANAGE,
    Permission.JOB_READ,
}

#: Administrators hold every permission, including ones added later.
_ADMINISTRATOR: Final[frozenset[Permission]] = frozenset(Permission)

_GUEST: Final[frozenset[Permission]] = frozenset(
    {
        Permission.LAB_READ,
        Permission.TEMPLATE_READ,
        Permission.SYSTEM_READ,
        Permission.NOTIFICATION_READ,
    }
)

ROLE_PERMISSIONS: Final[dict[Role, frozenset[Permission]]] = {
    Role.ADMINISTRATOR: _ADMINISTRATOR,
    Role.INSTRUCTOR: _INSTRUCTOR,
    Role.RESEARCHER: _RESEARCHER,
    Role.STUDENT: _STUDENT,
    Role.GUEST: _GUEST,
}

ROLE_DESCRIPTIONS: Final[dict[Role, str]] = {
    Role.ADMINISTRATOR: "Full control over the platform, users, plugins and system settings.",
    Role.INSTRUCTOR: "Manages labs for a cohort, including labs owned by other users, plus templates.",
    Role.RESEARCHER: "Creates and operates their own labs, networks, snapshots and reports.",
    Role.STUDENT: "Runs labs assigned to them and reads results; cannot create or destroy labs.",
    Role.GUEST: "Read-only visibility into published labs and system status.",
}

#: Display order for UIs, most privileged first.
ROLE_RANK: Final[dict[Role, int]] = {
    Role.ADMINISTRATOR: 100,
    Role.INSTRUCTOR: 80,
    Role.RESEARCHER: 60,
    Role.STUDENT: 40,
    Role.GUEST: 20,
}


def permissions_for(role: Role | str) -> frozenset[Permission]:
    """Resolve a role name to its permission set. Unknown roles get nothing."""
    try:
        resolved = Role(role)
    except ValueError:
        return frozenset()
    return ROLE_PERMISSIONS.get(resolved, frozenset())


def has_permission(role: Role | str, permission: Permission) -> bool:
    return permission in permissions_for(role)


def has_any_permission(role: Role | str, permissions: list[Permission]) -> bool:
    granted = permissions_for(role)
    return any(p in granted for p in permissions)


def has_all_permissions(role: Role | str, permissions: list[Permission]) -> bool:
    granted = permissions_for(role)
    return all(p in granted for p in permissions)


def can_manage_all(role: Role | str, resource: str) -> bool:
    """True when the role bypasses ownership checks for ``resource``."""
    try:
        manage_all = Permission(f"{resource}:manage_all")
    except ValueError:
        return Role(role) is Role.ADMINISTRATOR if role in set(Role) else False
    return has_permission(role, manage_all)


def permission_matrix() -> dict[str, list[str]]:
    """Serialisable role → permissions map, exposed at ``/auth/permissions``."""
    return {role.value: sorted(p.value for p in perms) for role, perms in ROLE_PERMISSIONS.items()}


def describe_roles() -> list[dict[str, object]]:
    """Role catalogue for admin UIs."""
    return [
        {
            "name": role.value,
            "description": ROLE_DESCRIPTIONS[role],
            "rank": ROLE_RANK[role],
            "permission_count": len(ROLE_PERMISSIONS[role]),
            "permissions": sorted(p.value for p in ROLE_PERMISSIONS[role]),
        }
        for role in sorted(Role, key=lambda r: -ROLE_RANK[r])
    ]
