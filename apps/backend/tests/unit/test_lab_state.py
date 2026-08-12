# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab lifecycle state machine (ADR-0012).

Pure logic, so these tests are exhaustive rather than illustrative: every
(status, action) pair is checked, which is what guarantees no invalid state is
reachable through the API.
"""

from __future__ import annotations

import pytest

from app.core.errors import InvalidStateTransitionError
from app.models.enums import LabAction, LabStatus
from app.services import lab_state

pytestmark = pytest.mark.unit


class TestTransitions:
    def test_draft_can_only_start_or_archive(self) -> None:
        assert set(lab_state.allowed_actions(LabStatus.DRAFT)) == {
            LabAction.START,
            LabAction.ARCHIVE,
        }

    def test_start_from_draft_goes_to_provisioning(self) -> None:
        assert lab_state.next_status(LabStatus.DRAFT, LabAction.START) is LabStatus.PROVISIONING

    def test_sleep_from_running_goes_to_sleeping(self) -> None:
        assert lab_state.next_status(LabStatus.RUNNING, LabAction.SLEEP) is LabStatus.SLEEPING

    def test_resume_from_sleeping_goes_to_running(self) -> None:
        assert lab_state.next_status(LabStatus.SLEEPING, LabAction.RESUME) is LabStatus.RUNNING

    def test_cannot_sleep_a_draft_lab(self) -> None:
        with pytest.raises(InvalidStateTransitionError) as exc_info:
            lab_state.next_status(LabStatus.DRAFT, LabAction.SLEEP)

        error = exc_info.value
        assert error.status_code == 409
        assert error.code == "invalid_state_transition"
        # The payload must tell the client what it *can* do, so recovery does
        # not need a second round-trip.
        assert error.extra["current_state"] == "draft"
        assert set(error.extra["allowed_actions"]) == {"start", "archive"}

    def test_cannot_resume_a_running_lab(self) -> None:
        with pytest.raises(InvalidStateTransitionError):
            lab_state.next_status(LabStatus.RUNNING, LabAction.RESUME)

    def test_archived_lab_can_only_be_unarchived(self) -> None:
        assert lab_state.allowed_actions(LabStatus.ARCHIVED) == [LabAction.UNARCHIVE]

    def test_error_state_is_recoverable(self) -> None:
        """An errored lab must never be a dead end."""
        actions = set(lab_state.allowed_actions(LabStatus.ERROR))
        assert {LabAction.START, LabAction.STOP, LabAction.ARCHIVE} <= actions

    @pytest.mark.parametrize("status", list(LabStatus))
    def test_every_status_has_a_description(self, status: LabStatus) -> None:
        description = lab_state.describe(status)
        assert description and description != "Unknown state."

    @pytest.mark.parametrize("status", list(LabStatus))
    @pytest.mark.parametrize("action", list(LabAction))
    def test_transition_table_is_total(self, status: LabStatus, action: LabAction) -> None:
        """Every pair either transitions or raises — never returns None."""
        if lab_state.can_transition(status, action):
            assert isinstance(lab_state.next_status(status, action), LabStatus)
        else:
            with pytest.raises(InvalidStateTransitionError):
                lab_state.next_status(status, action)

    def test_no_transition_leads_to_an_unknown_status(self) -> None:
        for result in lab_state.LAB_TRANSITIONS.values():
            assert isinstance(result, LabStatus)


class TestEditability:
    @pytest.mark.parametrize("status", [LabStatus.DRAFT, LabStatus.STOPPED, LabStatus.ERROR])
    def test_editable_statuses_pass(self, status: LabStatus) -> None:
        lab_state.ensure_editable(status)  # must not raise

    @pytest.mark.parametrize(
        "status", [LabStatus.RUNNING, LabStatus.SLEEPING, LabStatus.PROVISIONING]
    )
    def test_running_labs_cannot_be_edited(self, status: LabStatus) -> None:
        """Editing a running lab would desynchronise the definition from reality."""
        with pytest.raises(InvalidStateTransitionError):
            lab_state.ensure_editable(status)

    def test_archived_labs_are_read_only(self) -> None:
        with pytest.raises(InvalidStateTransitionError):
            lab_state.ensure_editable(LabStatus.ARCHIVED)


class TestDeletability:
    @pytest.mark.parametrize(
        "status", [LabStatus.DRAFT, LabStatus.STOPPED, LabStatus.ARCHIVED, LabStatus.ERROR]
    )
    def test_resource_free_labs_can_be_deleted(self, status: LabStatus) -> None:
        lab_state.ensure_deletable(status)

    @pytest.mark.parametrize(
        "status", [LabStatus.RUNNING, LabStatus.SLEEPING, LabStatus.PROVISIONING]
    )
    def test_running_labs_cannot_be_deleted(self, status: LabStatus) -> None:
        """Otherwise the containers would be orphaned with no record pointing at them."""
        with pytest.raises(InvalidStateTransitionError):
            lab_state.ensure_deletable(status)


class TestResourceAccounting:
    @pytest.mark.parametrize(
        "status",
        [LabStatus.PROVISIONING, LabStatus.RUNNING, LabStatus.SLEEPING, LabStatus.STOPPING],
    )
    def test_active_statuses_hold_resources(self, status: LabStatus) -> None:
        assert lab_state.holds_resources(status)

    @pytest.mark.parametrize("status", [LabStatus.DRAFT, LabStatus.STOPPED, LabStatus.ARCHIVED])
    def test_inactive_statuses_hold_nothing(self, status: LabStatus) -> None:
        assert not lab_state.holds_resources(status)

    def test_sleeping_still_holds_resources(self) -> None:
        """Sleep frees CPU but not memory (ADR-0011) — the lab is still allocated."""
        assert lab_state.holds_resources(LabStatus.SLEEPING)


class TestPublishedGraph:
    def test_graph_covers_every_status(self) -> None:
        graph = lab_state.transition_graph()
        assert set(graph) == {status.value for status in LabStatus}

    def test_graph_matches_the_transition_table(self) -> None:
        graph = lab_state.transition_graph()
        for (status, action), result in lab_state.LAB_TRANSITIONS.items():
            assert graph[status.value][action.value] == result.value

    def test_graph_is_json_serialisable(self) -> None:
        import json

        json.dumps(lab_state.transition_graph())
