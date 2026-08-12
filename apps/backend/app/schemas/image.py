# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Image build request and response schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, field_validator

from app.schemas.common import SchemaBase, StrictSchemaBase


class BuildContextFile(StrictSchemaBase):
    """A file placed beside the Dockerfile in the synthesised build context."""

    path: str = Field(min_length=1, max_length=200, examples=["app/server.py"])
    content: str = Field(default="", max_length=1_000_000)

    @field_validator("path")
    @classmethod
    def _safe_relative_path(cls, value: str) -> str:
        """Reject anything that is not a plain relative path.

        The path becomes a tar member name. `../` in a tar entry is the classic
        path-traversal write, and while the daemon unpacks the context into its
        own scratch directory rather than anywhere sensitive, a build context
        containing `../../etc/passwd` is not something to hand over and hope.
        """
        cleaned = value.strip().replace("\\", "/")
        if cleaned.startswith("/"):
            raise ValueError("Build context paths are relative to the Dockerfile, not absolute")
        if not cleaned or any(part in {"..", ""} for part in cleaned.split("/")):
            raise ValueError(f"'{value}' is not a valid relative path")
        if cleaned.lower() == "dockerfile":
            raise ValueError(
                "The Dockerfile comes from the `dockerfile` field; naming a context "
                "file 'Dockerfile' would silently overwrite it"
            )
        return cleaned


class ImageBuildRequest(StrictSchemaBase):
    """Everything needed to build an image, with no filesystem involved."""

    reference: str = Field(
        min_length=3,
        max_length=200,
        description="The tag to apply, `name:tag`. No registry host — builds are local.",
        examples=["hello-flag:1"],
    )
    dockerfile: str = Field(min_length=1, max_length=200_000)
    files: list[BuildContextFile] = Field(
        default_factory=list,
        max_length=50,
        description="Files placed beside the Dockerfile. There is no directory upload.",
    )
    build_args: dict[str, str] = Field(default_factory=dict, max_length=25)

    @field_validator("reference")
    @classmethod
    def _normalise(cls, value: str) -> str:
        """Trim only.

        Deliberately *not* lowercased. Docker repository names must be
        lowercase but tags are case-sensitive, so folding the whole reference
        would turn `myimage:V1` into `myimage:v1` — a different tag from the one
        the author typed and will later reference. An uppercase name is refused
        with an explanation instead of being silently rewritten.
        """
        return value.strip()


class ImageBuildResponse(SchemaBase):
    id: str
    reference: str
    status: str
    status_message: str | None = None
    image_id: str | None = None
    size_bytes: int = 0
    job_id: str | None = None
    requested_by_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    created_at: datetime
    #: Byte length of the log, so a client knows what to ask for next without
    #: fetching the log itself.
    log_bytes: int = 0


class ImageBuildDetailResponse(ImageBuildResponse):
    dockerfile: str
    build_args: dict[str, str] = Field(default_factory=dict)


class ImageBuildLogResponse(SchemaBase):
    """A byte-offset slice of a build log.

    Offsets rather than line numbers: a build log is appended to while being
    read, and a line-based cursor breaks the moment a partial line is flushed.
    """

    build_id: str
    status: str
    #: Where this chunk starts. Echoed back so a client can detect a truncation
    #: or restart rather than silently splicing two unrelated regions together.
    offset: int
    #: Offset to request next. Equals `offset + len(chunk)`.
    next_offset: int
    chunk: str
    #: True once the build has reached a terminal state *and* the log is fully
    #: consumed — the signal to stop polling.
    complete: bool
