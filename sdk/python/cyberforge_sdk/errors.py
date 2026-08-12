# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Errors a plugin may raise.

Raising one of these produces the same RFC 9457 ``application/problem+json``
response as a core endpoint, so plugin errors are indistinguishable from
first-party ones to a client.
"""

from __future__ import annotations

from app.core.errors import (
    AppError,
    PluginError,
    ValidationError,
)
from app.core.errors import (
    BadRequestError as BadRequest,
)
from app.core.errors import (
    ConflictError as Conflict,
)
from app.core.errors import (
    NotFoundError as NotFound,
)
from app.core.errors import (
    PermissionDeniedError as PermissionDenied,
)

__all__ = [
    "AppError",
    "BadRequest",
    "Conflict",
    "NotFound",
    "PermissionDenied",
    "PluginError",
    "ValidationError",
]
