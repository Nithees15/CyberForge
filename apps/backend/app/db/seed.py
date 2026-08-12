# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Database bootstrap and optional demo seeding.

Two distinct operations (ADR-0026):

* :func:`bootstrap` — runs on **every** startup and is idempotent. Creates only
  structural data: the initial administrator, built-in lab templates and default
  system settings. Safe to run against a populated database.
* :func:`seed_demo` — opt-in via ``python -m app.cli seed --demo``. Creates
  example labs, tags and activity so a fresh install has something to look at.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.permissions import Role
from app.core.security import hash_password
from app.db.base import utcnow
from app.db.catalog import CATALOG_TEMPLATES
from app.db.templates import BUILTIN_TEMPLATES
from app.models.enums import LabCategory, LabDifficulty, LabStatus, LabVisibility
from app.models.lab import Lab, LabService, LabTemplate, Tag
from app.models.system import SystemSetting
from app.models.user import User
from app.repositories.infrastructure import SystemSettingRepository
from app.repositories.lab import LabRepository, LabTemplateRepository, TagRepository
from app.repositories.user import UserRepository

logger = get_logger(__name__)


DEFAULT_SETTINGS: list[dict[str, Any]] = [
    {
        "key": "platform.banner",
        "value": {"enabled": False, "message": "", "level": "info"},
        "description": "Optional banner shown at the top of every page.",
        "category": "appearance",
        "is_public": True,
    },
    {
        "key": "labs.default_auto_sleep_minutes",
        "value": {"minutes": 60},
        "description": "Default idle timeout applied to new labs. Null disables auto-sleep.",
        "category": "labs",
        "is_public": True,
    },
    {
        "key": "labs.max_per_user",
        "value": {"limit": 0},
        "description": "Maximum labs a non-administrator may own. 0 means unlimited.",
        "category": "labs",
        "is_public": False,
    },
    {
        "key": "retention.activity_days",
        "value": {"days": 90},
        "description": "How long the activity feed is retained before pruning.",
        "category": "retention",
        "is_public": False,
    },
    {
        "key": "retention.notification_days",
        "value": {"days": 30},
        "description": "How long read notifications are retained.",
        "category": "retention",
        "is_public": False,
    },
    {
        "key": "security.session_idle_warning_minutes",
        "value": {"minutes": 10},
        "description": "When the UI warns that the session is about to expire.",
        "category": "security",
        "is_public": True,
    },
]


async def _ensure_payloads(session: AsyncSession) -> int:
    """Install the built-in workbench payloads. Idempotent (ADR-0064)."""
    from app.services.workbench_service import seed_payload_library  # noqa: PLC0415

    return await seed_payload_library(session)


async def bootstrap(session: AsyncSession, settings: Settings | None = None) -> dict[str, Any]:
    """Ensure structural data exists. Idempotent; safe on every boot."""
    settings = settings or get_settings()
    result = {"admin_created": False, "templates_created": 0, "settings_created": 0}

    result["admin_created"] = await _ensure_admin(session, settings)
    result["templates_created"] = await _ensure_templates(session)
    result["payloads_created"] = await _ensure_payloads(session)
    result["settings_created"] = await _ensure_settings(session)

    await session.flush()
    if any(result.values()):
        logger.info("bootstrap_applied", **result)
    return result


async def _ensure_admin(session: AsyncSession, settings: Settings) -> bool:
    """Create the bootstrap administrator on a database with no users.

    Only ever runs when the table is empty, so it can never resurrect a deleted
    admin or silently reset a real one's password.
    """
    if not settings.bootstrap_enabled:
        return False

    users = UserRepository(session)
    if await users.has_any_user():
        return False

    admin = User(
        email=settings.bootstrap_admin_email.strip().lower(),
        username=settings.bootstrap_admin_username.strip().lower(),
        full_name="CyberForge Administrator",
        hashed_password=hash_password(settings.bootstrap_admin_password),
        role=Role.ADMINISTRATOR.value,
        is_active=True,
        is_superuser=True,
        is_verified=True,
        password_changed_at=utcnow(),
    )
    session.add(admin)
    await session.flush()

    logger.warning(
        "bootstrap_admin_created",
        username=admin.username,
        email=admin.email,
        hint=(
            "Sign in and change this password immediately — the default is published "
            "in .env.example."
        ),
    )
    return True


async def _ensure_templates(session: AsyncSession) -> int:
    """Install built-in lab templates, refreshing ones that already exist.

    Refreshing matters: these were previously seed-once, so a defect in a
    built-in template was permanent for every existing install. The CTF starter
    shipped a challenge image that could not run under the platform's own
    ``cap_drop: ALL`` and crash-looped on first use — fixing the source would
    have changed nothing for anyone who had already started the app.

    Only ``is_builtin`` rows are touched. A user's own templates, and any clone
    they made of a built-in, are theirs and are never overwritten.
    """
    repo = LabTemplateRepository(session)
    created = 0

    for entry in [*BUILTIN_TEMPLATES, *CATALOG_TEMPLATES]:
        fields: dict[str, Any] = {
            "name": entry["name"],
            "summary": entry.get("summary"),
            "description": entry.get("description"),
            "category": entry.get("category", LabCategory.GENERAL.value),
            "difficulty": entry.get("difficulty", LabDifficulty.BEGINNER.value),
            "icon": entry.get("icon"),
            "spec": entry["spec"],
            "estimated_memory_mb": entry.get("estimated_memory_mb"),
            "estimated_duration_minutes": entry.get("estimated_duration_minutes"),
            "tags": entry.get("tags", []),
            "attack": entry.get("attack", []),
        }

        existing = await repo.get_by_slug(entry["slug"])
        if existing is not None:
            if not existing.is_builtin:
                continue
            for field, value in fields.items():
                setattr(existing, field, value)
            continue

        session.add(
            LabTemplate(
                slug=entry["slug"],
                version="1.0.0",
                author="CyberForge",
                is_builtin=True,
                **fields,
            )
        )
        created += 1

    await session.flush()
    return created


async def _ensure_settings(session: AsyncSession) -> int:
    repo = SystemSettingRepository(session)
    created = 0
    for entry in DEFAULT_SETTINGS:
        # `repo.model` is already the mapped class — `SystemSetting`, keyed by `key`.
        existing = await session.get(SystemSetting, entry["key"])
        if existing is not None:
            continue
        await repo.set_value(
            entry["key"],
            entry["value"],
            description=entry["description"],
            category=entry["category"],
            is_public=entry["is_public"],
        )
        created += 1
    return created


# ------------------------------------------------------------------- demo


DEMO_TAGS = [
    ("web", "#38bdf8"),
    ("network", "#a78bfa"),
    ("blue-team", "#34d399"),
    ("beginner", "#facc15"),
    ("ctf", "#fb7185"),
]


async def seed_demo(session: AsyncSession) -> dict[str, Any]:
    """Create example content. Opt-in — never runs automatically."""
    users = UserRepository(session)
    labs = LabRepository(session)
    tags_repo = TagRepository(session)
    templates = LabTemplateRepository(session)

    owner = await users.get_by_username(get_settings().bootstrap_admin_username)
    if owner is None:
        all_users = await users.list_all(limit=1)
        owner = all_users[0] if all_users else None
    if owner is None:
        raise RuntimeError("Cannot seed demo content: no user exists. Run bootstrap first.")

    # Tags with distinctive colours so the demo UI looks intentional.
    for name, color in DEMO_TAGS:
        existing = await tags_repo.get_by(name=name)
        if existing is None:
            session.add(Tag(name=name, color=color))
    await session.flush()

    created_labs = 0
    for template in await templates.list_builtin():
        if template.slug == "blank-lab":
            continue
        slug = f"demo-{template.slug}"
        if await labs.slug_exists(slug):
            continue

        spec = template.spec or {}
        # Resolved before construction so no lazy collection load is triggered
        # on a freshly-flushed row (see LabService.create).
        lab_tags = await tags_repo.get_or_create_many(spec.get("tags", []))
        lab = Lab(
            slug=slug,
            name=f"{template.name} (demo)",
            description=spec.get("description") or template.summary,
            objective=spec.get("objective"),
            status=LabStatus.DRAFT.value,
            category=template.category,
            difficulty=template.difficulty,
            visibility=LabVisibility.SHARED.value,
            owner_id=owner.id,
            template_id=template.id,
            memory_limit_mb=spec.get("memory_limit_mb"),
            cpu_limit=spec.get("cpu_limit"),
            auto_sleep_minutes=spec.get("auto_sleep_minutes"),
            config={},
            last_activity_at=utcnow(),
            tags=lab_tags,
        )
        session.add(lab)
        await session.flush()

        for index, service in enumerate(spec.get("services", [])):
            session.add(
                LabService(
                    lab_id=lab.id,
                    name=service["name"],
                    description=service.get("description"),
                    image=service["image"],
                    command=service.get("command"),
                    environment=service.get("environment", {}),
                    ports=service.get("ports", []),
                    volumes=service.get("volumes", []),
                    networks=service.get("networks", []),
                    capabilities=service.get("capabilities", {}),
                    healthcheck=service.get("healthcheck", {}),
                    cpu_limit=service.get("cpu_limit"),
                    memory_limit_mb=service.get("memory_limit_mb"),
                    restart_policy=service.get("restart_policy", "unless-stopped"),
                    position=service.get("position", index),
                    is_entrypoint=service.get("is_entrypoint", False),
                )
            )

        created_labs += 1

    await session.flush()
    logger.info("demo_seed_applied", labs=created_labs)
    return {"labs_created": created_labs, "owner": owner.username}
