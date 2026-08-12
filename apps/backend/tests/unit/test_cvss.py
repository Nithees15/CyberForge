# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""CVSS v3.1 base-score computation.

Scored locally so the platform works air-gapped. The expected values below come
from the FIRST specification's own worked examples and published CVEs, so this
is a check against the standard rather than against our own implementation.
"""

from __future__ import annotations

import pytest

from app.core.errors import BadRequestError
from app.services.engagement_service import parse_cvss, severity_for_score


@pytest.mark.parametrize(
    ("vector", "expected_score", "expected_severity"),
    [
        # Worst case: remote, trivial, unauthenticated, total compromise.
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8, "critical"),
        # Scope change pushes an already-severe issue to the maximum.
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0, "critical"),
        # Authenticated remote read-only disclosure.
        ("CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:N/A:N", 6.5, "medium"),
        # Local, high complexity, high privilege — the low end that still scores.
        ("CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N", 1.8, "low"),
        # Stored XSS shape: user interaction, scope change, partial impact.
        ("CVSS:3.1/AV:N/AC:L/PR:L/UI:R/S:C/C:L/I:L/A:N", 5.4, "medium"),
        # Physical access, everything hardest — impact still dominates the score.
        ("CVSS:3.1/AV:P/AC:H/PR:H/UI:R/S:U/C:L/I:L/A:L", 3.5, "low"),
        # No impact at all must score zero, not a floor value.
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N", 0.0, "info"),
    ],
)
def test_known_vectors(vector: str, expected_score: float, expected_severity: str) -> None:
    score, severity = parse_cvss(vector)
    assert score == pytest.approx(expected_score, abs=0.05)
    assert severity == expected_severity


def test_cvss_30_prefix_is_accepted() -> None:
    """3.0 and 3.1 share the base-score formula; rejecting 3.0 would be noise."""
    score, _ = parse_cvss("CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H")
    assert score == pytest.approx(9.8, abs=0.05)


def test_vector_is_case_insensitive() -> None:
    lower = parse_cvss("cvss:3.1/av:n/ac:l/pr:n/ui:n/s:u/c:h/i:h/a:h")
    upper = parse_cvss("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H")
    assert lower == upper


@pytest.mark.parametrize(
    "vector",
    [
        "",
        "not-a-vector",
        "CVSS:2.0/AV:N/AC:L/Au:N/C:P/I:P/A:P",
        # Missing the availability metric.
        "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H",
        # Unknown metric value.
        "CVSS:3.1/AV:X/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
    ],
)
def test_invalid_vectors_are_rejected(vector: str) -> None:
    with pytest.raises(BadRequestError):
        parse_cvss(vector)


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.0, "info"),
        (0.1, "low"),
        (3.9, "low"),
        (4.0, "medium"),
        (6.9, "medium"),
        (7.0, "high"),
        (8.9, "high"),
        (9.0, "critical"),
        (10.0, "critical"),
    ],
)
def test_severity_bands_match_the_specification(score: float, expected: str) -> None:
    assert severity_for_score(score) == expected
