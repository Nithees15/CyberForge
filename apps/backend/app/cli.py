# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""CyberForge administrative CLI.

    python -m app.cli --help
    cyberforge seed --demo
    cyberforge create-admin --username alice --email alice@example.com
    cyberforge health
    cyberforge purge-tokens

Deliberately built on argparse rather than Typer/Click: the CLI is a handful of
maintenance commands, and avoiding a dependency keeps the container image and
the idle import cost smaller.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import sys
from typing import Any

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.permissions import Role
from app.core.security import hash_password
from app.db.base import utcnow
from app.db.session import dispose_engine, session_scope
from app.schemas.auth import validate_password_strength

logger = get_logger(__name__)


async def _cmd_bootstrap(_: argparse.Namespace) -> int:
    from app.db.seed import bootstrap  # noqa: PLC0415

    async with session_scope() as session:
        result = await bootstrap(session)
    print(json.dumps(result, indent=2))
    return 0


async def _cmd_seed(args: argparse.Namespace) -> int:
    from app.db.seed import bootstrap, seed_demo  # noqa: PLC0415

    async with session_scope() as session:
        result: dict[str, Any] = await bootstrap(session)
        if args.demo:
            result.update(await seed_demo(session))
    print(json.dumps(result, indent=2, default=str))
    return 0


async def _cmd_create_admin(args: argparse.Namespace) -> int:
    from app.models.user import User  # noqa: PLC0415
    from app.repositories.user import UserRepository  # noqa: PLC0415

    password = args.password or getpass.getpass("Password: ")
    try:
        validate_password_strength(password)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    async with session_scope() as session:
        repo = UserRepository(session)
        if await repo.get_by_username(args.username, include_deleted=True):
            print(f"error: username '{args.username}' is already taken", file=sys.stderr)
            return 1
        if await repo.get_by_email(args.email, include_deleted=True):
            print(f"error: email '{args.email}' is already registered", file=sys.stderr)
            return 1

        user = User(
            email=args.email.strip().lower(),
            username=args.username.strip().lower(),
            full_name=args.full_name,
            hashed_password=hash_password(password),
            role=Role.ADMINISTRATOR.value,
            is_active=True,
            is_superuser=True,
            is_verified=True,
            password_changed_at=utcnow(),
        )
        session.add(user)
        await session.flush()
        print(f"Created administrator '{user.username}' ({user.id})")
    return 0


async def _cmd_reset_password(args: argparse.Namespace) -> int:
    from app.repositories.user import RefreshTokenRepository, UserRepository  # noqa: PLC0415

    password = args.password or getpass.getpass("New password: ")
    try:
        validate_password_strength(password)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    async with session_scope() as session:
        user = await UserRepository(session).get_by_identifier(args.identifier)
        if user is None:
            print(f"error: no user matching '{args.identifier}'", file=sys.stderr)
            return 1
        user.hashed_password = hash_password(password)
        user.password_changed_at = utcnow()
        user.failed_login_count = 0
        user.locked_until = None
        revoked = await RefreshTokenRepository(session).revoke_all_for_user(
            user.id, reason="cli_password_reset"
        )
        print(f"Password reset for '{user.username}'. {revoked} session(s) revoked.")
    return 0


async def _cmd_health(_: argparse.Namespace) -> int:
    from app.services.dashboard_service import DashboardService  # noqa: PLC0415
    from app.services.docker import initialize_docker  # noqa: PLC0415

    settings = get_settings()
    docker = await initialize_docker(settings)
    async with session_scope() as session:
        payload = await DashboardService(session, docker, settings=settings).health()
    print(json.dumps(payload, indent=2, default=str))
    return 0 if payload["status"] in {"healthy", "degraded"} else 1


async def _cmd_purge_tokens(_: argparse.Namespace) -> int:
    from app.repositories.user import RefreshTokenRepository  # noqa: PLC0415

    async with session_scope() as session:
        removed = await RefreshTokenRepository(session).purge_expired()
    print(f"Purged {removed} expired refresh token(s).")
    return 0


async def _cmd_purge_storage(_: argparse.Namespace) -> int:
    from app.services.storage.service import StorageService, initialize_storage  # noqa: PLC0415

    await initialize_storage()
    async with session_scope() as session:
        removed = await StorageService(session).purge_expired()
    print(f"Purged {removed} expired storage object(s).")
    return 0


async def _cmd_plugins(args: argparse.Namespace) -> int:
    from app.plugins.loader import get_plugin_loader  # noqa: PLC0415

    loader = get_plugin_loader()
    entries = loader.discover()
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "directory": e.directory,
                        "slug": e.manifest.slug if e.manifest else None,
                        "version": e.manifest.version if e.manifest else None,
                        "valid": e.valid,
                        "error": e.error,
                    }
                    for e in entries
                ],
                indent=2,
            )
        )
        return 0

    print(f"Plugins directory: {loader.plugins_dir}")
    if not entries:
        print("  (no plugins found)")
        return 0
    for entry in entries:
        if entry.valid and entry.manifest:
            print(
                f"  [ok]   {entry.manifest.slug:<24} v{entry.manifest.version:<10} {entry.manifest.name}"
            )
        else:
            print(f"  [FAIL] {entry.directory:<24} {entry.error}")
    return 0


async def _cmd_routes(_: argparse.Namespace) -> int:
    from app.main import create_app  # noqa: PLC0415

    app = create_app()
    rows: list[tuple[str, str, str]] = []
    for route in app.routes:
        methods = ",".join(sorted(getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}))
        if not methods:
            continue
        rows.append((methods, getattr(route, "path", ""), getattr(route, "name", "")))
    for methods, path, name in sorted(rows, key=lambda r: r[1]):
        print(f"{methods:<20} {path:<58} {name}")
    print(f"\n{len(rows)} routes")
    return 0


async def _cmd_openapi(args: argparse.Namespace) -> int:
    from app.main import create_app  # noqa: PLC0415

    schema = create_app().openapi()
    payload = json.dumps(schema, indent=2)
    if args.output:
        from pathlib import Path  # noqa: PLC0415

        # Off the event loop: this command runs inside asyncio.run, and a large
        # schema write to a slow filesystem would block it.
        await asyncio.to_thread(Path(args.output).write_text, payload, encoding="utf-8")
        print(f"Wrote {args.output} ({len(payload):,} bytes, {len(schema.get('paths', {}))} paths)")
    else:
        print(payload)
    return 0


async def _cmd_worker(args: argparse.Namespace) -> int:
    """Run the background job worker in the foreground.

    Used when the worker runs as its own container rather than inside the API
    process (``CYBERFORGE_JOBS_RUN_IN_API=false``). Separating them means a
    long-running job cannot compete with request handling for the event loop,
    and the worker can be scaled independently.
    """
    import app.services.job_handlers as job_handlers  # noqa: PLC0415
    from app.services.jobs import JobWorker  # noqa: PLC0415

    settings = get_settings()
    if not settings.jobs_enabled:
        print("error: jobs are disabled (CYBERFORGE_JOBS_ENABLED=false)", file=sys.stderr)
        return 1

    async with session_scope() as session:
        scheduled = await job_handlers.schedule_recurring(session)

    worker = JobWorker(settings, name=args.name)
    logger.info(
        "worker_starting",
        worker=worker.name,
        recurring_scheduled=scheduled,
        poll_interval=settings.jobs_poll_interval_seconds,
    )

    if args.once:
        processed = await worker.run_once()
        print(json.dumps({"processed": processed}))
        return 0

    worker.start()
    try:
        # Block until cancelled; the worker owns its own task. SIGTERM from a
        # container runtime surfaces here as CancelledError, and the `finally`
        # lets an in-flight job finish rather than being killed mid-lease.
        await asyncio.Event().wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await worker.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cyberforge", description="CyberForge administrative commands."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("bootstrap", help="Apply idempotent structural seed data.").set_defaults(
        func=_cmd_bootstrap
    )

    seed = sub.add_parser("seed", help="Seed the database.")
    seed.add_argument("--demo", action="store_true", help="Also create example labs and tags.")
    seed.set_defaults(func=_cmd_seed)

    admin = sub.add_parser("create-admin", help="Create an administrator account.")
    admin.add_argument("--username", required=True)
    admin.add_argument("--email", required=True)
    admin.add_argument("--full-name", default=None)
    admin.add_argument("--password", default=None, help="Prompted for if omitted.")
    admin.set_defaults(func=_cmd_create_admin)

    reset = sub.add_parser("reset-password", help="Reset a user's password and revoke sessions.")
    reset.add_argument("identifier", help="Username or email.")
    reset.add_argument("--password", default=None, help="Prompted for if omitted.")
    reset.set_defaults(func=_cmd_reset_password)

    sub.add_parser("health", help="Print dependency health as JSON.").set_defaults(func=_cmd_health)
    sub.add_parser("purge-tokens", help="Delete expired refresh tokens.").set_defaults(
        func=_cmd_purge_tokens
    )
    sub.add_parser("purge-storage", help="Delete expired storage objects.").set_defaults(
        func=_cmd_purge_storage
    )

    plugins = sub.add_parser("plugins", help="List plugins discovered on disk.")
    plugins.add_argument("--json", action="store_true")
    plugins.set_defaults(func=_cmd_plugins)

    sub.add_parser("routes", help="List every registered API route.").set_defaults(func=_cmd_routes)

    worker = sub.add_parser("worker", help="Run the background job worker.")
    worker.add_argument("--name", default=None, help="Worker identity recorded on claimed jobs.")
    worker.add_argument(
        "--once", action="store_true", help="Process one batch and exit — useful from cron."
    )
    worker.set_defaults(func=_cmd_worker)

    openapi = sub.add_parser("openapi", help="Print or write the OpenAPI schema.")
    openapi.add_argument(
        "-o", "--output", default=None, help="Write to this path instead of stdout."
    )
    openapi.set_defaults(func=_cmd_openapi)

    return parser


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = build_parser().parse_args(argv)

    async def runner() -> int:
        try:
            return int(await args.func(args))
        finally:
            await dispose_engine()

    try:
        return asyncio.run(runner())
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 — a CLI should print, not traceback
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
