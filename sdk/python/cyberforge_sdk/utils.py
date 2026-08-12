# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Helpers for plugin authors."""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger as _get_logger
from fastapi import APIRouter


def router(**kwargs: Any) -> APIRouter:
    """Create an ``APIRouter`` for a plugin.

    A thin wrapper so plugins do not import FastAPI directly and the host can
    apply defaults (response class, error responses) centrally later.
    """
    return APIRouter(**kwargs)


def get_logger(name: str = "plugin") -> Any:
    """Return a structured logger. Log lines carry the request id automatically."""
    return _get_logger(name)


__all__ = ["get_logger", "router"]
