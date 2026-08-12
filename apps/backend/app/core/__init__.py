# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Cross-cutting concerns: configuration, security, logging, caching, metrics.

Nothing in this package may import from ``app.models``, ``app.services`` or
``app.api`` — dependencies point inward only.
"""
