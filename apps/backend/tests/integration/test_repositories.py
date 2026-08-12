# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Repository layer against a real (SQLite) database."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import PageParams
from app.core.permissions import Role
from app.db.base import utcnow
from app.models import Lab, LabTemplate, Snapshot, Tag, User
from app.models.enums import LabStatus, LabVisibility
from app.repositories.lab import (
    LabRepository,
    LabTemplateRepository,
    SnapshotRepository,
    TagRepository,
)
from app.repositories.user import UserRepository

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


class TestUserRepository:
    async def test_lookup_by_email_is_case_insensitive(
        self, session: AsyncSession, admin_user: User
    ) -> None:
        repo = UserRepository(session)
        assert (await repo.get_by_email("ADMIN@TEST.LOCAL")) is not None
        assert (await repo.get_by_email("  admin@test.local  ")) is not None

    async def test_identifier_lookup_accepts_username_or_email(
        self, session: AsyncSession, admin_user: User
    ) -> None:
        repo = UserRepository(session)
        assert (await repo.get_by_identifier("admin")).id == admin_user.id
        assert (await repo.get_by_identifier("admin@test.local")).id == admin_user.id
        assert await repo.get_by_identifier("nobody") is None

    async def test_soft_deleted_users_are_excluded_by_default(
        self, session: AsyncSession, admin_user: User
    ) -> None:
        repo = UserRepository(session)
        await repo.delete(admin_user)
        await session.commit()

        assert await repo.get(admin_user.id) is None
        assert await repo.get(admin_user.id, include_deleted=True) is not None

    async def test_failed_logins_lock_the_account_at_the_threshold(
        self, session: AsyncSession, admin_user: User
    ) -> None:
        repo = UserRepository(session)
        for _ in range(2):
            await repo.register_failed_login(admin_user, threshold=3, lock_minutes=15)
        assert not admin_user.is_locked

        await repo.register_failed_login(admin_user, threshold=3, lock_minutes=15)
        assert admin_user.is_locked
        assert admin_user.failed_login_count == 3

    async def test_successful_login_clears_the_lock(
        self, session: AsyncSession, admin_user: User
    ) -> None:
        repo = UserRepository(session)
        for _ in range(5):
            await repo.register_failed_login(admin_user, threshold=3, lock_minutes=15)
        assert admin_user.is_locked

        admin_user.record_successful_login()
        assert not admin_user.is_locked
        assert admin_user.failed_login_count == 0

    async def test_count_by_role(
        self, session: AsyncSession, admin_user: User, student_user: User
    ) -> None:
        counts = await UserRepository(session).count_by_role()
        assert counts[Role.ADMINISTRATOR.value] == 1
        assert counts[Role.STUDENT.value] == 1


class TestLabRepository:
    async def test_slug_uniqueness_includes_deleted_rows(
        self, session: AsyncSession, sample_lab: Lab
    ) -> None:
        """Otherwise restoring a deleted lab could collide with a newer one."""
        repo = LabRepository(session)
        await repo.delete(sample_lab)
        await session.commit()

        assert await repo.slug_exists("sample-lab")

    async def test_get_full_eager_loads_relations(
        self, session: AsyncSession, sample_lab: Lab
    ) -> None:
        lab = await LabRepository(session).get_full(sample_lab.id)
        assert lab is not None
        # Accessing these must not trigger lazy IO — that would raise under asyncio.
        assert len(lab.services) == 1
        assert lab.services[0].name == "web"
        assert lab.tags == []

    async def test_count_by_status_reports_every_status(
        self, session: AsyncSession, sample_lab: Lab
    ) -> None:
        counts = await LabRepository(session).count_by_status()
        assert set(counts) == {status.value for status in LabStatus}
        assert counts["draft"] == 1
        assert counts["running"] == 0

    async def test_visibility_hides_other_users_private_labs(
        self, session: AsyncSession, sample_lab: Lab, student_user: User
    ) -> None:
        repo = LabRepository(session)
        page = await repo.search(PageParams(), viewer_id=student_user.id, can_see_all=False)
        assert page.total == 0

    async def test_shared_labs_are_visible_to_everyone(
        self, session: AsyncSession, sample_lab: Lab, student_user: User
    ) -> None:
        sample_lab.visibility = LabVisibility.SHARED.value
        await session.commit()

        page = await LabRepository(session).search(
            PageParams(), viewer_id=student_user.id, can_see_all=False
        )
        assert page.total == 1

    async def test_manage_all_sees_everything(
        self, session: AsyncSession, sample_lab: Lab, student_user: User
    ) -> None:
        page = await LabRepository(session).search(
            PageParams(), viewer_id=student_user.id, can_see_all=True
        )
        assert page.total == 1

    async def test_anonymous_callers_see_only_public_labs(
        self, session: AsyncSession, sample_lab: Lab
    ) -> None:
        repo = LabRepository(session)
        assert (await repo.search(PageParams(), viewer_id=None, can_see_all=False)).total == 0

        sample_lab.visibility = LabVisibility.PUBLIC.value
        await session.commit()
        assert (await repo.search(PageParams(), viewer_id=None, can_see_all=False)).total == 1

    async def test_search_matches_name_and_description(
        self, session: AsyncSession, sample_lab: Lab, admin_user: User
    ) -> None:
        repo = LabRepository(session)
        found = await repo.search(PageParams(q="sample"), viewer_id=admin_user.id, can_see_all=True)
        assert found.total == 1

        missing = await repo.search(
            PageParams(q="nonexistent"), viewer_id=admin_user.id, can_see_all=True
        )
        assert missing.total == 0

    async def test_favorites_round_trip(
        self, session: AsyncSession, sample_lab: Lab, admin_user: User
    ) -> None:
        repo = LabRepository(session)
        assert not await repo.is_favorited(sample_lab.id, admin_user.id)

        await repo.set_favorite(sample_lab.id, admin_user.id, favorite=True)
        await session.commit()
        assert await repo.is_favorited(sample_lab.id, admin_user.id)

        # Idempotent — favouriting twice must not create a duplicate row.
        await repo.set_favorite(sample_lab.id, admin_user.id, favorite=True)
        await session.commit()
        assert await repo.favorite_ids_for(admin_user.id, [sample_lab.id]) == {sample_lab.id}

        await repo.set_favorite(sample_lab.id, admin_user.id, favorite=False)
        await session.commit()
        assert not await repo.is_favorited(sample_lab.id, admin_user.id)

    async def test_pagination_metadata(self, session: AsyncSession, admin_user: User) -> None:
        repo = LabRepository(session)
        for index in range(7):
            session.add(
                Lab(
                    slug=f"lab-{index}",
                    name=f"Lab {index}",
                    status=LabStatus.DRAFT.value,
                    owner_id=admin_user.id,
                )
            )
        await session.commit()

        page = await repo.paginate(PageParams(page=2, page_size=3))
        assert page.total == 7
        assert len(page.items) == 3
        assert page.pages == 3
        assert page.has_next and page.has_previous

    async def test_invalid_sort_field_is_rejected(self, session: AsyncSession) -> None:
        """Prevents arbitrary column names reaching the ORDER BY clause."""
        from app.core.errors import BadRequestError

        with pytest.raises(BadRequestError):
            await LabRepository(session).paginate(PageParams(sort="password"))


class TestTagRepository:
    async def test_get_or_create_normalises_and_deduplicates(self, session: AsyncSession) -> None:
        repo = TagRepository(session)
        tags = await repo.get_or_create_many(["  Web ", "WEB", "network", ""])
        await session.commit()

        assert [tag.name for tag in tags] == ["web", "network"]

    async def test_existing_tags_are_reused(self, session: AsyncSession) -> None:
        repo = TagRepository(session)
        session.add(Tag(name="web", color="#ff0000"))
        await session.commit()

        tags = await repo.get_or_create_many(["web"])
        assert tags[0].color == "#ff0000"

    async def test_with_counts_returns_usage(self, session: AsyncSession, sample_lab: Lab) -> None:
        repo = TagRepository(session)
        tags = await repo.get_or_create_many(["web"])
        sample_lab.tags = tags
        await session.commit()

        counts = {tag.name: count for tag, count in await repo.with_counts()}
        assert counts["web"] == 1


class TestSnapshotRepository:
    async def test_name_uniqueness_is_scoped_to_the_lab(
        self, session: AsyncSession, sample_lab: Lab, admin_user: User
    ) -> None:
        repo = SnapshotRepository(session)
        session.add(Snapshot(lab_id=sample_lab.id, name="snap-1", created_by_id=admin_user.id))
        await session.commit()

        assert await repo.name_exists(sample_lab.id, "snap-1")
        assert not await repo.name_exists(uuid.uuid4(), "snap-1")

    async def test_total_size_sums_only_live_snapshots(
        self, session: AsyncSession, sample_lab: Lab
    ) -> None:
        repo = SnapshotRepository(session)
        first = Snapshot(lab_id=sample_lab.id, name="a", size_bytes=1000)
        second = Snapshot(lab_id=sample_lab.id, name="b", size_bytes=500)
        session.add_all([first, second])
        await session.commit()
        assert await repo.total_size(lab_id=sample_lab.id) == 1500

        await repo.delete(second)
        await session.commit()
        assert await repo.total_size(lab_id=sample_lab.id) == 1000


class TestLabTemplateRepository:
    async def test_usage_counter_increments(self, session: AsyncSession) -> None:
        repo = LabTemplateRepository(session)
        template = LabTemplate(slug="t", name="T", spec={})
        session.add(template)
        await session.commit()

        await repo.increment_usage(template.id)
        await session.commit()
        await session.refresh(template)
        assert template.usage_count == 1

    async def test_plugin_templates_can_be_removed_wholesale(self, session: AsyncSession) -> None:
        """A plugin update must not leave stale templates behind."""
        repo = LabTemplateRepository(session)
        session.add_all(
            [
                LabTemplate(slug="p1", name="P1", spec={}, source_plugin="demo"),
                LabTemplate(slug="p2", name="P2", spec={}, source_plugin="demo"),
                LabTemplate(slug="core", name="Core", spec={}, is_builtin=True),
            ]
        )
        await session.commit()

        removed = await repo.delete_for_plugin("demo")
        await session.commit()

        assert removed == 2
        assert len(await repo.list_all()) == 1


class TestSoftDeleteSemantics:
    async def test_restore_brings_a_record_back(
        self, session: AsyncSession, sample_lab: Lab
    ) -> None:
        repo = LabRepository(session)
        await repo.delete(sample_lab)
        await session.commit()
        assert await repo.get(sample_lab.id) is None

        deleted = await repo.get(sample_lab.id, include_deleted=True)
        assert deleted is not None
        await repo.restore(deleted)
        await session.commit()
        assert await repo.get(sample_lab.id) is not None

    async def test_hard_delete_is_permanent(self, session: AsyncSession, sample_lab: Lab) -> None:
        repo = LabRepository(session)
        await repo.delete(sample_lab, hard=True)
        await session.commit()
        assert await repo.get(sample_lab.id, include_deleted=True) is None


class TestTimestamps:
    async def test_created_and_updated_are_populated(
        self, session: AsyncSession, admin_user: User
    ) -> None:
        assert admin_user.created_at is not None
        assert admin_user.updated_at is not None
        assert admin_user.created_at <= utcnow()
