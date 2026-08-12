# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The HTTP payload workbench.

Craft a request against a lab service — method, path, headers, body — fire it,
read status/headers/body, tweak and replay. This is what "how do I access the
player service" actually meant: a way to poke the target, not a shell into it
(ADR-0064).

**The request runs from inside the lab, not from the backend.** The same
decision as verification (ADR-0050): a lab service on an internal network is
unreachable from the API by design, and `net_guard` would refuse the address
anyway. Executing the request from a container already on the lab's network
means an isolated lab is fully testable and nothing about the isolation model
has to bend.
"""

from __future__ import annotations

import shlex
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.models.lab import Lab
from app.models.lab import LabService as LabServiceModel
from app.models.user import User
from app.models.workbench import PayloadLibraryEntry, SavedRequest
from app.services.docker import DockerAdapter, get_docker

logger = get_logger(__name__)

#: Methods the workbench will send. Deliberately closed: this is a testing tool
#: for HTTP services, not a general-purpose request forge.
ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}

#: Cap on captured response size, so a target streaming megabytes cannot
#: exhaust the exec output buffer.
MAX_RESPONSE_BYTES = 512 * 1024


class WorkbenchService:
    """Runs crafted requests, and manages saved requests and the payload library."""

    def __init__(
        self,
        session: AsyncSession,
        docker: DockerAdapter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.docker = docker or get_docker()
        self.settings = settings or get_settings()

    # ---------------------------------------------------------------- send
    async def send(
        self,
        lab: Lab,
        *,
        service_name: str,
        method: str,
        port: int,
        path: str,
        headers: dict[str, str] | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        """Run one request from inside the lab and return the response."""
        method = method.upper()
        if method not in ALLOWED_METHODS:
            raise ConflictError(
                f"{method} is not a method the workbench sends.", code="method_not_allowed"
            )

        target = next((s for s in lab.services if s.name == service_name), None)
        if target is None:
            raise NotFoundError("Service", service_name)

        prober = self._prober(lab)
        if prober is None or not prober.container_id:
            raise ConflictError(
                "This lab has no running container to send the request from. Start the lab first.",
                code="no_prober",
            )

        script = self._curl_script(method, service_name, port, path, headers or {}, body)
        command = ["sh", "-c", script]
        result = await self.docker.exec_command(prober.container_id, command, timeout=20)
        return self._parse(result, method, service_name, port, path)

    def _prober(self, lab: Lab) -> LabServiceModel | None:
        """Any running service on the lab's network can send the request.

        The target itself is a fine prober — `curl localhost` — but preferring
        a different container keeps a request against a wedged target from being
        blocked by the target.
        """
        running = [s for s in lab.services if s.state == "running" and s.container_id]
        if not running:
            return None
        # A dedicated attacker box (`player`, `kali`, `attacker`) first if one
        # exists, else anything running.
        preferred = next(
            (
                s
                for s in running
                if any(tag in s.name.lower() for tag in ("player", "kali", "attack"))
            ),
            None,
        )
        return preferred or running[0]

    def _curl_script(
        self,
        method: str,
        host: str,
        port: int,
        path: str,
        headers: dict[str, str],
        body: str | None,
    ) -> str:
        """A curl invocation, with a wget fallback for images without curl.

        Everything variable is passed as an argument or a quoted token, never
        spliced — a header value or path is attacker-crafted by nature here, and
        this runs in a shell.
        """
        url = f"http://{host}:{port}{path if path.startswith('/') else '/' + path}"
        parts = [
            "curl -sS -m 15 -o - -D -",
            f"-X {shlex.quote(method)}",
            # Write the HTTP status on its own final line, after a marker the
            # parser splits on, so one exec yields headers, body and status.
            "-w '\\nCYBERFORGE_STATUS:%{http_code}'",
        ]
        for name, value in headers.items():
            parts.append(f"-H {shlex.quote(f'{name}: {value}')}")
        if body is not None:
            parts.append(f"--data-raw {shlex.quote(body)}")
        parts.append(shlex.quote(url))
        curl = " ".join(parts)

        # wget cannot replay arbitrary methods or bodies, so the fallback is
        # best-effort: it at least confirms reachability and returns a body.
        wget = f"wget -q -O - -T 15 {shlex.quote(url)} && echo && echo 'CYBERFORGE_STATUS:200'"
        return f"if command -v curl >/dev/null 2>&1; then {curl}; else {wget}; fi"

    def _parse(
        self, result: Any, method: str, service: str, port: int, path: str
    ) -> dict[str, Any]:
        """Split the exec output into headers, body and status."""
        raw = (result.stdout or "")[:MAX_RESPONSE_BYTES]
        status_code = 0
        marker = "CYBERFORGE_STATUS:"
        if marker in raw:
            raw, _, tail = raw.rpartition(marker)
            status_code = int("".join(c for c in tail if c.isdigit()) or 0)

        # curl -D - writes the header block first, then the body, separated by a
        # blank line. A response with no headers (wget fallback) is all body.
        headers: dict[str, str] = {}
        body = raw
        if "\r\n\r\n" in raw or "\n\n" in raw:
            head, _, body = (
                raw.partition("\r\n\r\n") if "\r\n\r\n" in raw else raw.partition("\n\n")
            )
            for line in head.splitlines()[1:]:  # skip the HTTP/1.1 status line
                if ":" in line:
                    key, _, value = line.partition(":")
                    headers[key.strip()] = value.strip()

        return {
            "request": {"method": method, "service": service, "port": port, "path": path},
            "status_code": status_code,
            "reachable": status_code > 0 or bool(body),
            "headers": headers,
            "body": body,
            "body_bytes": len(body.encode("utf-8", errors="replace")),
            "truncated": len(result.stdout or "") > MAX_RESPONSE_BYTES,
            "stderr": (result.stderr or "")[:2000],
        }

    # -------------------------------------------------------- saved requests
    async def save(self, actor: User, data: dict[str, Any]) -> SavedRequest:
        row = SavedRequest(owner_id=actor.id, **data)
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_saved(
        self, actor: User, *, lab_id: uuid.UUID | None = None
    ) -> list[SavedRequest]:
        statement = sa.select(SavedRequest).where(SavedRequest.owner_id == actor.id)
        if lab_id is not None:
            statement = statement.where(SavedRequest.lab_id == lab_id)
        result = await self.session.execute(statement.order_by(SavedRequest.created_at.desc()))
        return list(result.scalars().all())

    async def delete_saved(self, request_id: uuid.UUID, *, actor: User) -> None:
        row = await self.session.get(SavedRequest, request_id)
        # Ownership check, not just existence: one user must not delete another's.
        if row is None or row.owner_id != actor.id:
            raise NotFoundError("Saved request", request_id)
        await self.session.delete(row)
        await self.session.flush()

    # ------------------------------------------------------- payload library
    async def library(self, *, category: str | None = None) -> list[PayloadLibraryEntry]:
        statement = sa.select(PayloadLibraryEntry)
        if category:
            statement = statement.where(PayloadLibraryEntry.category == category)
        result = await self.session.execute(
            statement.order_by(PayloadLibraryEntry.category, PayloadLibraryEntry.name)
        )
        return list(result.scalars().all())


#: The seeded payload set. Small on purpose — enough to make the workbench
#: immediately useful, not a substitute for a real wordlist. Each is inert as
#: stored; it only does anything against a vulnerable target the user aimed it
#: at deliberately.
BUILTIN_PAYLOADS: list[dict[str, str]] = [
    {
        "category": "sqli",
        "name": "Auth bypass",
        "payload": "' OR '1'='1",
        "description": "Classic tautology for a naive login query.",
    },
    {
        "category": "sqli",
        "name": "UNION probe",
        "payload": "' UNION SELECT NULL-- -",
        "description": "Column-count discovery; add NULLs until it stops erroring.",
    },
    {
        "category": "xss",
        "name": "Reflected alert",
        "payload": "<script>alert(1)</script>",
        "description": "The canonical reflected-XSS marker.",
    },
    {
        "category": "xss",
        "name": "Img onerror",
        "payload": "<img src=x onerror=alert(1)>",
        "description": "Fires where <script> is filtered but attributes are not.",
    },
    {
        "category": "traversal",
        "name": "etc/passwd",
        "payload": "../../../../etc/passwd",
        "description": "Path traversal to a file every Linux host has.",
    },
    {
        "category": "command",
        "name": "Chained id",
        "payload": "; id",
        "description": "Command injection via an unsanitised shell argument.",
    },
    {
        "category": "command",
        "name": "Subshell",
        "payload": "$(id)",
        "description": "Injection where the argument is evaluated in a shell.",
    },
    {
        "category": "ssti",
        "name": "Jinja probe",
        "payload": "{{7*7}}",
        "description": "Returns 49 where a template engine evaluates user input.",
    },
    {
        "category": "ssti",
        "name": "ERB probe",
        "payload": "<%= 7*7 %>",
        "description": "The Ruby/ERB equivalent of the Jinja probe.",
    },
]


async def seed_payload_library(session: AsyncSession) -> int:
    """Install the built-in payloads, refreshing existing built-ins in place.

    Idempotent, like the template seeder: a built-in matched by (category, name)
    is updated, a user's own entries are never touched, and a fresh install
    arrives with the common cases present.
    """
    existing = {
        (row.category, row.name): row
        for row in (
            await session.execute(
                sa.select(PayloadLibraryEntry).where(PayloadLibraryEntry.is_builtin.is_(True))
            )
        )
        .scalars()
        .all()
    }
    added = 0
    for entry in BUILTIN_PAYLOADS:
        key = (entry["category"], entry["name"])
        if row := existing.get(key):
            row.payload = entry["payload"]
            row.description = entry.get("description")
        else:
            session.add(PayloadLibraryEntry(is_builtin=True, **entry))
            added += 1
    await session.flush()
    return added
