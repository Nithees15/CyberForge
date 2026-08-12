# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Pydantic request/response schemas — the public API contract.

Convention:

* ``*Create`` / ``*Update`` / ``*Request``  — inputs, extend ``StrictSchemaBase``
  so unknown fields are rejected.
* ``*Response`` / ``*Summary`` / ``*Detail`` — outputs, built from ORM objects
  via ``from_attributes``.
"""

from app.schemas.common import (
    CountResponse,
    HealthComponent,
    HealthResponse,
    IdResponse,
    MessageResponse,
    PageMeta,
    PageResponse,
    ProblemDetail,
    SchemaBase,
    StrictSchemaBase,
    slugify,
)

__all__ = [
    "CountResponse",
    "HealthComponent",
    "HealthResponse",
    "IdResponse",
    "MessageResponse",
    "PageMeta",
    "PageResponse",
    "ProblemDetail",
    "SchemaBase",
    "StrictSchemaBase",
    "slugify",
]
