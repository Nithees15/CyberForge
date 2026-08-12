# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Pagination, sorting and filtering primitives shared by every list endpoint.

A single :class:`PageParams` dependency gives every collection endpoint the same
query-string contract:

    ?page=1&page_size=25&sort=-created_at&q=nmap

Sorting is validated against an explicit allow-list per endpoint, which is what
prevents a caller from ordering by an arbitrary (or non-existent) column.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil
from typing import Any, Generic, TypeVar

from fastapi import Query

from app.core.errors import BadRequestError

T = TypeVar("T")

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 200


@dataclass(frozen=True, slots=True)
class SortField:
    column: str
    descending: bool

    @property
    def direction(self) -> str:
        return "desc" if self.descending else "asc"


@dataclass(frozen=True, slots=True)
class PageParams:
    """Validated pagination + sorting + search parameters."""

    page: int = 1
    page_size: int = DEFAULT_PAGE_SIZE
    sort: str | None = None
    q: str | None = None

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    @property
    def limit(self) -> int:
        return self.page_size

    def parse_sort(self, allowed: Sequence[str], default: str | None = None) -> list[SortField]:
        """Parse the ``sort`` expression against an allow-list.

        ``-created_at,name`` → descending created_at, then ascending name.
        Raises :class:`BadRequestError` on any field outside ``allowed``, which
        keeps arbitrary column names out of the ORDER BY clause.
        """
        raw = self.sort or default
        if not raw:
            return []

        allowed_set = set(allowed)
        fields: list[SortField] = []
        for token in raw.split(","):
            token = token.strip()
            if not token:
                continue
            descending = token.startswith("-")
            column = token.lstrip("-+").strip()
            if column not in allowed_set:
                raise BadRequestError(
                    f"Cannot sort by '{column}'. Allowed fields: {', '.join(sorted(allowed_set))}",
                    code="invalid_sort_field",
                )
            fields.append(SortField(column=column, descending=descending))
        return fields


def page_params(
    page: int = Query(1, ge=1, description="1-based page number."),
    page_size: int = Query(
        DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE, description="Items per page."
    ),
    sort: str | None = Query(
        None,
        description="Comma-separated sort fields; prefix with '-' for descending (e.g. '-created_at').",
    ),
    q: str | None = Query(None, max_length=200, description="Free-text search term."),
) -> PageParams:
    """FastAPI dependency producing :class:`PageParams`."""
    return PageParams(page=page, page_size=page_size, sort=sort, q=q.strip() if q else None)


@dataclass(slots=True)
class Page(Generic[T]):
    """A materialised page of results plus navigation metadata."""

    items: list[T]
    total: int
    page: int
    page_size: int

    @property
    def pages(self) -> int:
        return max(ceil(self.total / self.page_size), 1) if self.page_size else 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def has_previous(self) -> bool:
        return self.page > 1

    def to_dict(self, serializer: Any = None) -> dict[str, Any]:
        items = [serializer(item) for item in self.items] if serializer else self.items
        return {
            "items": items,
            "meta": {
                "total": self.total,
                "page": self.page,
                "page_size": self.page_size,
                "pages": self.pages,
                "has_next": self.has_next,
                "has_previous": self.has_previous,
            },
        }

    def map(self, fn: Any) -> Page[Any]:
        """Return a new page with ``fn`` applied to every item."""
        return Page(
            items=[fn(item) for item in self.items],
            total=self.total,
            page=self.page,
            page_size=self.page_size,
        )

    @classmethod
    def empty(cls, params: PageParams) -> Page[T]:
        return cls(items=[], total=0, page=params.page, page_size=params.page_size)
