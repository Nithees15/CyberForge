# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Retry backoff for the job queue.

Pure arithmetic, so it lives in the unit suite. The properties that matter are
that the delay grows (a permanently broken handler must not hot-loop) and that
it is bounded (a transient failure must not be parked for a day).
"""

from __future__ import annotations

import pytest

from app.services.jobs import _backoff_seconds


@pytest.mark.parametrize(
    ("attempt", "minimum", "maximum"),
    [(1, 1, 60), (2, 2, 120), (3, 4, 300), (10, 60, 3600)],
)
def test_backoff_grows_and_is_bounded(attempt: int, minimum: int, maximum: int) -> None:
    delay = _backoff_seconds(attempt)
    assert minimum <= delay <= maximum


def test_backoff_is_monotonic() -> None:
    delays = [_backoff_seconds(n) for n in range(1, 8)]
    assert delays == sorted(delays)
