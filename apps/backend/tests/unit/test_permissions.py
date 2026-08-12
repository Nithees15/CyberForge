# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""RBAC matrix (ADR-0007)."""

from __future__ import annotations

import itertools

import pytest

from app.core.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    Role,
    describe_roles,
    has_all_permissions,
    has_any_permission,
    has_permission,
    permission_matrix,
    permissions_for,
)

pytestmark = pytest.mark.unit


class TestRoleGrants:
    def test_administrator_holds_every_permission(self) -> None:
        assert permissions_for(Role.ADMINISTRATOR) == frozenset(Permission)

    def test_guest_cannot_mutate_anything(self) -> None:
        write_permissions = {
            Permission.LAB_CREATE,
            Permission.LAB_UPDATE,
            Permission.LAB_DELETE,
            Permission.LAB_CONTROL,
            Permission.USER_WRITE,
            Permission.PLUGIN_MANAGE,
            Permission.SYSTEM_MANAGE,
        }
        granted = permissions_for(Role.GUEST)
        assert not (granted & write_permissions)

    def test_student_can_run_but_not_create_labs(self) -> None:
        """The distinction that makes 'student' a useful role at all."""
        assert has_permission(Role.STUDENT, Permission.LAB_CONTROL)
        assert has_permission(Role.STUDENT, Permission.LAB_READ)
        assert not has_permission(Role.STUDENT, Permission.LAB_CREATE)
        assert not has_permission(Role.STUDENT, Permission.LAB_DELETE)

    def test_researcher_owns_the_full_lab_lifecycle(self) -> None:
        for permission in (
            Permission.LAB_CREATE,
            Permission.LAB_UPDATE,
            Permission.LAB_DELETE,
            Permission.LAB_SNAPSHOT,
            Permission.LAB_EXPORT,
        ):
            assert has_permission(Role.RESEARCHER, permission)

    def test_researcher_cannot_touch_other_peoples_labs(self) -> None:
        assert not has_permission(Role.RESEARCHER, Permission.LAB_MANAGE_ALL)

    def test_instructor_can_manage_all_labs(self) -> None:
        assert has_permission(Role.INSTRUCTOR, Permission.LAB_MANAGE_ALL)
        assert has_permission(Role.INSTRUCTOR, Permission.AUDIT_READ)

    def test_only_administrators_manage_users_and_plugins(self) -> None:
        for role in (Role.RESEARCHER, Role.STUDENT, Role.GUEST, Role.INSTRUCTOR):
            assert not has_permission(role, Permission.USER_DELETE)
            assert not has_permission(role, Permission.PLUGIN_MANAGE)
            assert not has_permission(role, Permission.SYSTEM_MANAGE)

    def test_container_exec_is_administrator_only(self) -> None:
        """Command execution inside a container is remote code execution."""
        for role in (Role.INSTRUCTOR, Role.RESEARCHER, Role.STUDENT, Role.GUEST):
            assert not has_permission(role, Permission.CONTAINER_EXEC)
        assert has_permission(Role.ADMINISTRATOR, Permission.CONTAINER_EXEC)


class TestHierarchy:
    def test_privileges_are_monotonic(self) -> None:
        """Each role must be a superset of the one below it.

        A gap here would mean a promotion could *remove* a capability, which
        would be deeply surprising.
        """
        ladder = [Role.GUEST, Role.STUDENT, Role.RESEARCHER, Role.INSTRUCTOR, Role.ADMINISTRATOR]
        for lower, higher in itertools.pairwise(ladder):
            assert permissions_for(lower) <= permissions_for(higher), (
                f"{higher.value} does not include everything {lower.value} has"
            )


class TestHelpers:
    def test_unknown_role_gets_nothing(self) -> None:
        """A stale role string must fail closed, not open."""
        assert permissions_for("not-a-real-role") == frozenset()
        assert not has_permission("not-a-real-role", Permission.LAB_READ)

    def test_has_any_and_has_all(self) -> None:
        wanted = [Permission.LAB_READ, Permission.USER_DELETE]
        assert has_any_permission(Role.STUDENT, wanted)
        assert not has_all_permissions(Role.STUDENT, wanted)
        assert has_all_permissions(Role.ADMINISTRATOR, wanted)


class TestPublishedMatrix:
    def test_matrix_covers_every_role(self) -> None:
        matrix = permission_matrix()
        assert set(matrix) == {role.value for role in Role}

    def test_matrix_values_are_sorted_strings(self) -> None:
        for permissions in permission_matrix().values():
            assert permissions == sorted(permissions)
            assert all(isinstance(item, str) for item in permissions)

    def test_matrix_is_json_serialisable(self) -> None:
        import json

        json.dumps(permission_matrix())

    def test_role_catalogue_is_ordered_by_privilege(self) -> None:
        ranks = [entry["rank"] for entry in describe_roles()]
        assert ranks == sorted(ranks, reverse=True)

    def test_every_role_has_a_description(self) -> None:
        for entry in describe_roles():
            assert entry["description"]
            assert entry["permission_count"] == len(ROLE_PERMISSIONS[Role(entry["name"])])


class TestPermissionNaming:
    def test_all_permissions_follow_resource_action_format(self) -> None:
        for permission in Permission:
            resource, separator, action = permission.value.partition(":")
            assert separator == ":", f"{permission.value} is not 'resource:action'"
            assert resource and action
            assert permission.value.islower()
