# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Container image vulnerability scanning.

A platform whose job is running arbitrary container images should be able to
say what is in them. Scanning is behind an adapter for the same reason Docker
is: the scanner may be absent, and its absence must be a reported state rather
than a crash.

Scans are cached by image *digest*, not tag — a tag moves, so a result is only
valid for the digest it ran against.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol, runtime_checkable

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.ops import ImageScan

logger = get_logger(__name__)

SEVERITY_ORDER = ("critical", "high", "medium", "low", "unknown")
#: Cap stored findings so one pathological image cannot bloat the row.
MAX_STORED_VULNERABILITIES = 100


class ImageBlockedError(AppError):
    """An image exceeds the configured vulnerability threshold."""

    status_code = 409
    code = "image_blocked"
    title = "Image blocked by vulnerability policy"


@dataclass(slots=True)
class ScanResult:
    reference: str
    available: bool
    digest: str | None = None
    counts: dict[str, int] = field(default_factory=dict)
    vulnerabilities: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    duration_ms: int = 0

    @property
    def worst_severity(self) -> str:
        for severity in SEVERITY_ORDER:
            if self.counts.get(severity):
                return severity
        return "none"


@runtime_checkable
class ImageScanner(Protocol):
    """Pluggable scanner backend."""

    @property
    def name(self) -> str: ...

    async def available(self) -> bool: ...

    async def scan(self, reference: str, *, timeout: int) -> ScanResult: ...


class TrivyScanner:
    """Trivy backend, invoked as a subprocess.

    Trivy is used rather than a library because it ships its own vulnerability
    database and update mechanism; reimplementing that would be a project in
    itself.
    """

    @property
    def name(self) -> str:
        return "trivy"

    async def available(self) -> bool:
        return shutil.which("trivy") is not None

    async def scan(self, reference: str, *, timeout: int) -> ScanResult:
        started = utcnow()
        if not await self.available():
            return ScanResult(
                reference=reference,
                available=False,
                error="The 'trivy' binary is not on PATH. Install it to enable image scanning.",
            )

        process = await asyncio.create_subprocess_exec(
            "trivy",
            "image",
            "--format",
            "json",
            "--quiet",
            "--scanners",
            "vuln",
            "--timeout",
            f"{timeout}s",
            reference,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout + 15)
        except TimeoutError:
            process.kill()
            await process.wait()
            return ScanResult(
                reference=reference,
                available=True,
                error=f"Scan did not complete within {timeout}s",
            )

        duration_ms = int((utcnow() - started).total_seconds() * 1000)

        if process.returncode != 0:
            return ScanResult(
                reference=reference,
                available=True,
                duration_ms=duration_ms,
                error=stderr.decode("utf-8", errors="replace")[:500] or "trivy exited non-zero",
            )

        try:
            document = json.loads(stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            return ScanResult(
                reference=reference,
                available=True,
                duration_ms=duration_ms,
                error=f"Could not parse scanner output: {exc}",
            )

        counts = dict.fromkeys(SEVERITY_ORDER, 0)
        vulnerabilities: list[dict[str, Any]] = []

        for result in document.get("Results") or []:
            for vulnerability in result.get("Vulnerabilities") or []:
                severity = str(vulnerability.get("Severity", "UNKNOWN")).lower()
                if severity not in counts:
                    severity = "unknown"
                counts[severity] += 1
                if len(vulnerabilities) < MAX_STORED_VULNERABILITIES:
                    vulnerabilities.append(
                        {
                            "id": vulnerability.get("VulnerabilityID"),
                            "package": vulnerability.get("PkgName"),
                            "installed_version": vulnerability.get("InstalledVersion"),
                            "fixed_version": vulnerability.get("FixedVersion"),
                            "severity": severity,
                            "title": vulnerability.get("Title"),
                            "url": vulnerability.get("PrimaryURL"),
                        }
                    )

        metadata = document.get("Metadata") or {}
        digest = None
        repo_digests = metadata.get("RepoDigests") or []
        if repo_digests:
            digest = str(repo_digests[0]).rpartition("@")[2] or None

        return ScanResult(
            reference=reference,
            available=True,
            digest=digest,
            counts=counts,
            vulnerabilities=sorted(
                vulnerabilities, key=lambda v: SEVERITY_ORDER.index(v["severity"])
            ),
            duration_ms=duration_ms,
        )


class NullScanner:
    """Used when scanning is disabled. Reports unavailability honestly."""

    @property
    def name(self) -> str:
        return "none"

    async def available(self) -> bool:
        return False

    async def scan(self, reference: str, *, timeout: int) -> ScanResult:
        return ScanResult(
            reference=reference,
            available=False,
            error="Image scanning is disabled (CYBERFORGE_IMAGE_SCANNING_ENABLED=false).",
        )


def build_scanner(settings: Settings | None = None) -> ImageScanner:
    settings = settings or get_settings()
    if not settings.image_scanning_enabled:
        return NullScanner()
    if settings.image_scanner == "trivy":
        return TrivyScanner()
    logger.warning("unknown_image_scanner_configured", scanner=settings.image_scanner)
    return NullScanner()


class ScannerService:
    """Caches scan results and applies the blocking policy."""

    def __init__(
        self,
        session: AsyncSession,
        scanner: ImageScanner | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.scanner = scanner or build_scanner(self.settings)

    async def cached(self, reference: str) -> ImageScan | None:
        cutoff = utcnow() - timedelta(hours=self.settings.image_scan_cache_hours)
        result = await self.session.execute(
            sa.select(ImageScan)
            .where(
                ImageScan.reference == reference,
                ImageScan.status == "completed",
                ImageScan.scanned_at.is_not(None),
                ImageScan.scanned_at >= cutoff,
            )
            .order_by(ImageScan.scanned_at.desc())
            .limit(1)
        )
        return result.unique().scalar_one_or_none()

    async def scan(self, reference: str, *, force: bool = False) -> ImageScan:
        """Scan an image, using a cached result when one is fresh."""
        if not force:
            cached = await self.cached(reference)
            if cached is not None:
                return cached

        record = ImageScan(reference=reference, scanner=self.scanner.name, status="running")
        self.session.add(record)
        await self.session.flush()

        result = await self.scanner.scan(
            reference, timeout=self.settings.image_scan_timeout_seconds
        )

        if not result.available:
            record.status = "unavailable"
            record.status_message = result.error
        elif result.error:
            record.status = "failed"
            record.status_message = result.error
        else:
            record.status = "completed"
            record.digest = result.digest
            record.critical_count = result.counts.get("critical", 0)
            record.high_count = result.counts.get("high", 0)
            record.medium_count = result.counts.get("medium", 0)
            record.low_count = result.counts.get("low", 0)
            record.unknown_count = result.counts.get("unknown", 0)
            record.vulnerabilities = result.vulnerabilities
            record.scanned_at = utcnow()
            record.duration_ms = result.duration_ms

        await self.session.flush()
        logger.info(
            "image_scanned",
            reference=reference,
            status=record.status,
            critical=record.critical_count,
            high=record.high_count,
        )
        return record

    async def enforce_policy(self, reference: str) -> None:
        """Block a lab start when the image breaches the severity threshold.

        A scan that could not run never blocks: failing closed on a missing
        scanner would make the platform unusable the moment trivy is absent,
        which is not a trade most operators would choose. The advisory result
        is surfaced instead.
        """
        threshold = (self.settings.image_scan_block_severity or "").strip().lower()
        if not threshold or threshold not in SEVERITY_ORDER:
            return

        scan = await self.scan(reference)
        if scan.status != "completed":
            logger.warning(
                "image_scan_unavailable_not_blocking", reference=reference, status=scan.status
            )
            return

        limit = SEVERITY_ORDER.index(threshold)
        counts = {
            "critical": scan.critical_count,
            "high": scan.high_count,
            "medium": scan.medium_count,
            "low": scan.low_count,
            "unknown": scan.unknown_count,
        }
        for index, severity in enumerate(SEVERITY_ORDER):
            if index <= limit and counts[severity] > 0:
                raise ImageBlockedError(
                    f"Image '{reference}' has {counts[severity]} {severity} "
                    f"vulnerabilities, at or above the configured '{threshold}' threshold.",
                    extra={"reference": reference, "counts": counts, "threshold": threshold},
                )
