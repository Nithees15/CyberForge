# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""A lab CyberForge exports must be a lab CyberForge can import.

`LabExportResponse` emits `exported_at`, `exported_by` and `checksum`;
`LabImportRequest` forbids extra keys and declared none of them. So
`GET /labs/{id}/export` produced a document that `POST /labs/import` rejected
with three `extra_forbidden` errors — CyberForge could not read its own export.

Nothing caught it because the two schemas were only ever tested apart. The round
trip is the contract, so this test is the round trip.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def _lab_with_a_service(client: AsyncClient) -> str:
    created = await client.post(
        "/api/v1/labs",
        json={
            "name": "Portable lab",
            "description": "round trip",
            "services": [{"name": "web", "image": "busybox:1.37", "memory_limit_mb": 64}],
        },
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def test_an_export_can_be_imported_unmodified(auth_client: AsyncClient) -> None:
    """The whole document, exactly as the export endpoint returned it."""
    lab_id = await _lab_with_a_service(auth_client)

    exported = await auth_client.get(f"/api/v1/labs/{lab_id}/export")
    assert exported.status_code == 200, exported.text
    document = exported.json()
    # The provenance fields must really be present, or this test would pass
    # against the very schema mismatch it exists to catch.
    assert {"exported_at", "exported_by", "checksum"} <= set(document)

    imported = await auth_client.post("/api/v1/labs/import", json=document)

    assert imported.status_code in (200, 201), imported.text
    body = imported.json()
    assert body["id"] != lab_id, "an import creates a new lab"
    assert len(body["services"]) == 1
    assert body["services"][0]["image"] == "busybox:1.37"


async def test_the_imported_lab_keeps_the_definition(auth_client: AsyncClient) -> None:
    lab_id = await _lab_with_a_service(auth_client)
    document = (await auth_client.get(f"/api/v1/labs/{lab_id}/export")).json()

    imported = (await auth_client.post("/api/v1/labs/import", json=document)).json()

    assert imported["description"] == "round trip"
    assert imported["services"][0]["memory_limit_mb"] == 64


async def test_a_renamed_import_avoids_the_slug_collision(auth_client: AsyncClient) -> None:
    """Re-importing into the same deployment is the common case."""
    lab_id = await _lab_with_a_service(auth_client)
    document = (await auth_client.get(f"/api/v1/labs/{lab_id}/export")).json()
    document["new_name"] = "Portable lab (copy)"

    imported = await auth_client.post("/api/v1/labs/import", json=document)

    assert imported.status_code in (200, 201), imported.text
    assert imported.json()["name"] == "Portable lab (copy)"


async def test_an_unknown_key_is_still_rejected(auth_client: AsyncClient) -> None:
    """Accepting the export envelope must not become accepting anything.

    The point of `extra="forbid"` is that a typo or a hand-edited document
    fails loudly instead of being silently half-applied.
    """
    lab_id = await _lab_with_a_service(auth_client)
    document = (await auth_client.get(f"/api/v1/labs/{lab_id}/export")).json()
    document["totally_unknown_field"] = "x"

    imported = await auth_client.post("/api/v1/labs/import", json=document)

    assert imported.status_code == 422
    assert "totally_unknown_field" in imported.text


async def test_an_unsupported_format_version_is_refused(auth_client: AsyncClient) -> None:
    lab_id = await _lab_with_a_service(auth_client)
    document = (await auth_client.get(f"/api/v1/labs/{lab_id}/export")).json()
    document["format_version"] = "2.0"

    imported = await auth_client.post("/api/v1/labs/import", json=document)

    assert imported.status_code == 422
