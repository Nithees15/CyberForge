# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""HTTP API layer: routers and dependencies.

Endpoints are thin: validate input, call a service, serialise the result.
Business logic lives in ``app.services``; queries live in ``app.repositories``.
"""
