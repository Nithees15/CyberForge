# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Business logic.

Services own domain rules and transactions-worth of work. They depend on
repositories and adapters, never on FastAPI types — which is what lets them be
unit-tested without an HTTP layer.
"""
