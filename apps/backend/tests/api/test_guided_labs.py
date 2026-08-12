# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Guided labs: the brief, the success check, and grading.

A lab that can state its objective and check its own answer is the difference
between a container and an exercise. These pin the parts that are easy to get
subtly wrong:

* the check survives instantiation, so a lab keeps it when the template changes;
* an unverifiable lab is neither a pass nor a failure;
* a flag comparison is constant-time and does not leak the flag on failure;
* HTTP and TCP checks run *inside* the lab, so an isolated lab is still gradeable.
"""

from __future__ import annotations

import shlex
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lab import Lab, LabService
from app.models.user import User
from app.schemas.lab import LabServiceCreate, SuccessCheck
from app.services.verify_service import VerifyService

#: Applied per-test rather than module-wide: the schema tests below are
#: synchronous, and a blanket mark makes pytest-asyncio warn on each one.
asyncio = pytest.mark.asyncio


async def _lab(
    session: AsyncSession,
    owner: User,
    *,
    config: dict[str, Any] | None = None,
    status: str = "running",
    services: list[dict[str, Any]] | None = None,
) -> Lab:
    lab = Lab(
        slug=f"guided-{status}-{id(object())}",
        name="Guided",
        status=status,
        owner_id=owner.id,
        memory_limit_mb=256,
        config=config or {},
    )
    session.add(lab)
    await session.flush()
    for index, spec in enumerate(services or []):
        session.add(
            LabService(
                lab_id=lab.id,
                name=spec.get("name", "target"),
                image="busybox:1.37",
                state=spec.get("state", "running"),
                container_id=spec.get("container_id", f"container-{index}"),
                environment=spec.get("environment", {}),
                networks=["labnet"],
                position=index,
            )
        )
    await session.commit()

    from app.repositories.lab import LabRepository

    loaded = await LabRepository(session).get_full(lab.id)
    assert loaded is not None
    return loaded


# ------------------------------------------------------------ declaration


def test_a_valid_check_parses() -> None:
    check = SuccessCheck.model_validate(
        {"type": "http", "service": "web", "port": 8080, "expect_status": 200}
    )
    assert check.type == "http"


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "http", "port": 80},  # no service
        {"type": "http", "service": "web"},  # no port
        {"type": "tcp", "service": "web"},  # no port
        {"type": "flag"},  # no value_env
        {"type": "container"},  # no service
    ],
)
def test_an_incoherent_check_is_refused(payload: dict[str, Any]) -> None:
    """Caught at authoring time, not as a confusing runtime result."""
    with pytest.raises(ValueError):
        SuccessCheck.model_validate(payload)


# ---------------------------------------------------------------- grading


@asyncio
async def test_a_lab_with_no_check_is_unverifiable(session: AsyncSession, admin_user: User) -> None:
    """Not a pass and not a failure — the distinction matters for a report."""
    lab = await _lab(session, admin_user)

    result = await VerifyService(session).verify(lab)

    assert result["unverifiable"] is True
    assert result["passed"] is False


@asyncio
async def test_a_correct_flag_passes(session: AsyncSession, admin_user: User) -> None:
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "flag", "value_env": "CTF_FLAG"}},
        services=[{"name": "target", "environment": {"CTF_FLAG": "CYBERFORGE{correct}"}}],
    )

    result = await VerifyService(session).verify(lab, answer="CYBERFORGE{correct}")

    assert result["passed"] is True


@asyncio
async def test_a_wrong_flag_fails_without_revealing_it(
    session: AsyncSession, admin_user: User
) -> None:
    """The failure message must not leak the answer it just rejected."""
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "flag", "value_env": "CTF_FLAG", "hint": "Look again."}},
        services=[{"name": "target", "environment": {"CTF_FLAG": "CYBERFORGE{secret}"}}],
    )

    result = await VerifyService(session).verify(lab, answer="CYBERFORGE{wrong}")

    assert result["passed"] is False
    assert "secret" not in result["detail"]
    assert result["hint"] == "Look again."


@asyncio
async def test_surrounding_whitespace_on_a_flag_is_forgiven(
    session: AsyncSession, admin_user: User
) -> None:
    """A pasted flag usually carries a trailing newline; that is not a wrong answer."""
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "flag", "value_env": "CTF_FLAG"}},
        services=[{"name": "target", "environment": {"CTF_FLAG": "CYBERFORGE{ok}"}}],
    )

    assert (await VerifyService(session).verify(lab, answer="  CYBERFORGE{ok}\n "))["passed"]


@asyncio
async def test_a_container_check_reads_service_state(
    session: AsyncSession, admin_user: User
) -> None:
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "container", "service": "target"}},
        services=[{"name": "target", "state": "running"}],
    )

    assert (await VerifyService(session).verify(lab))["passed"] is True


@asyncio
async def test_a_stopped_container_fails_its_check(session: AsyncSession, admin_user: User) -> None:
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "container", "service": "target"}},
        services=[{"name": "target", "state": "exited"}],
    )

    result = await VerifyService(session).verify(lab)

    assert result["passed"] is False
    assert "exited" in result["detail"]


@asyncio
async def test_a_stopped_lab_says_so_rather_than_failing_obscurely(
    session: AsyncSession, admin_user: User
) -> None:
    lab = await _lab(
        session,
        admin_user,
        status="stopped",
        config={"success_check": {"type": "http", "service": "web", "port": 80}},
        services=[{"name": "web"}],
    )

    result = await VerifyService(session).verify(lab)

    assert result["passed"] is False
    assert "stopped" in result["detail"]


@asyncio
async def test_a_check_naming_an_absent_service_is_diagnosable(
    session: AsyncSession, admin_user: User
) -> None:
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "container", "service": "does-not-exist"}},
        services=[{"name": "target"}],
    )

    assert "does-not-exist" in (await VerifyService(session).verify(lab))["detail"]


@asyncio
async def test_a_malformed_check_is_unverifiable_not_failed(
    session: AsyncSession, admin_user: User
) -> None:
    """An authoring mistake must not read as the learner getting it wrong."""
    lab = await _lab(
        session, admin_user, config={"success_check": {"type": "http", "service": "web"}}
    )

    result = await VerifyService(session).verify(lab)

    assert result["unverifiable"] is True


# ------------------------------------------------------------------- API


@asyncio
async def test_verify_over_the_api(
    session: AsyncSession, admin_user: User, auth_client: AsyncClient
) -> None:
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "flag", "value_env": "CTF_FLAG"}},
        services=[{"name": "target", "environment": {"CTF_FLAG": "CYBERFORGE{api}"}}],
    )

    response = await auth_client.post(
        f"/api/v1/labs/{lab.id}/verify", json={"answer": "CYBERFORGE{api}"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["passed"] is True


@asyncio
async def test_verify_with_no_body_is_accepted(
    session: AsyncSession, admin_user: User, auth_client: AsyncClient
) -> None:
    """A non-flag check needs no payload; requiring one would be noise."""
    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "container", "service": "target"}},
        services=[{"name": "target", "state": "running"}],
    )

    response = await auth_client.post(f"/api/v1/labs/{lab.id}/verify")

    assert response.status_code == 200, response.text
    assert response.json()["passed"] is True


# ------------------------------------------------------- the HTTP probe shell


#: Each branch below was run against the named real image before being pinned
#: here, because the failure mode is a shell quoting or flag bug that no amount
#: of Python-level testing can catch.
def _probe(**kwargs: Any) -> str:
    service = VerifyService.__new__(VerifyService)
    return service._probe_script(
        kwargs.get("url", "http://dvwa:80/login.php"),
        kwargs.get("host", "dvwa"),
        kwargs.get("port", 80),
        kwargs.get("path", "/login.php"),
    )


def test_the_probe_tries_every_client_before_giving_up() -> None:
    """No single HTTP client is present in every image.

    The catalog's own Kali box has neither curl nor wget, and the original
    curl-or-wget probe could not run there at all — it reported the *target* as
    unresponsive when the prober was the thing that could not ask.
    """
    script = _probe()

    assert "command -v curl" in script
    assert "command -v wget" in script
    assert "/dev/tcp/" in script
    assert "CYBERFORGE_NO_PROBE_CLIENT" in script


def test_the_status_pattern_tolerates_indented_headers() -> None:
    """busybox `wget -S` indents every header by two spaces.

    An anchored pattern matched nothing there, and the probe reported "no
    response" for a target that had answered 200. Verified against
    `alpine:3.20`.
    """
    assert "[[:space:]]*HTTP/" in VerifyService._STATUS_FROM_HEADERS


def test_the_status_is_extracted_with_sed_not_tr() -> None:
    """`tr -d 'HTTP/1.0 '` deletes *characters*, turning `200` into `2`."""
    assert "sed -n" in VerifyService._STATUS_FROM_HEADERS
    assert "tr -d" not in VerifyService._STATUS_FROM_HEADERS


def test_the_wget_branch_asks_twice_rather_than_using_a_temp_file() -> None:
    """`-S` writes headers to stderr and `-q` suppresses them, so one call
    cannot yield both. A temp file would fail on a read-only lab image."""
    script = _probe()
    wget_branch = script.split("elif command -v wget")[1].split("elif command -v bash")[0]

    assert wget_branch.count("wget ") == 2
    assert "-O /dev/null" in wget_branch
    assert "/tmp/" not in wget_branch


@pytest.mark.parametrize("hostile", ['/a"; id; echo "', "/a;id", "/a$(id)", "/a`id`", "/a'b"])
def test_a_hostile_path_cannot_break_out_of_the_probe(hostile: str) -> None:
    """The path is user-controlled and reaches three different shells.

    Interpolating it into the bash branch's `printf` meant a path containing a
    double quote closed the string and the rest ran as commands. Every variable
    is now `shlex.quote`d and passed positionally.
    """
    script = _probe(url=f"http://x:80{hostile}", host="x", port=80, path=hostile)

    # Every occurrence must be inside a shell-quoted token — nowhere does the
    # raw text sit where the shell would parse it.
    residue = script
    for token in (shlex.quote(f"http://x:80{hostile}"), shlex.quote(hostile)):
        residue = residue.replace(token, "")
    assert hostile not in residue


@pytest.mark.parametrize("hostile", ["a;id", "a$(id)", "a`id`", "a b", "a|id", "a&id", "a/../b"])
def test_a_service_name_cannot_carry_a_shell_metacharacter(hostile: str) -> None:
    """The host is interpolated *unquoted* into `/dev/tcp/<host>/<port>`.

    That is safe only because a service name cannot contain a metacharacter in
    the first place. This pins the constraint the probe relies on, so loosening
    the name pattern fails here rather than becoming a command injection.
    """
    with pytest.raises(ValueError):
        LabServiceCreate.model_validate({"name": hostile, "image": "alpine:3.20"})


@asyncio
async def test_a_prober_with_no_http_client_is_unverifiable_not_failed(
    session: AsyncSession, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The platform could not take the measurement. That is not a wrong answer."""
    from app.services.docker.adapter import ExecResult

    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "http", "service": "web", "port": 80}},
        services=[{"name": "web"}, {"name": "box"}],
    )
    service = VerifyService(session)
    monkeypatch.setattr(
        service,
        "_run",
        lambda *_a, **_k: _resolved(
            ExecResult(exit_code=127, stdout="CYBERFORGE_NO_PROBE_CLIENT", stderr="", duration_ms=1)
        ),
    )

    result = await service.verify(lab)

    assert result["unverifiable"] is True
    assert result["passed"] is False
    assert "curl" in result["detail"]


async def _resolved(value: Any) -> Any:
    return value


def _tcp(host: str = "dvwa", port: int = 80) -> str:
    return VerifyService.__new__(VerifyService)._tcp_script(host, port)


def test_the_tcp_probe_falls_back_when_nc_is_absent() -> None:
    """The worst of the two original bugs.

    `nc -z … && echo open || echo closed` took the `||` branch when `nc` did not
    exist, so an image without it — the catalog's Kali box included — reported
    every port **closed**. Not an ambiguous result: a wrong one, indistinguishable
    from a genuinely refused connection. Verified against `kalilinux/kali-rolling`
    and `alpine:3.20`.
    """
    script = _tcp()

    assert "command -v nc" in script
    assert "/dev/tcp/" in script
    assert "CYBERFORGE_NO_PROBE_CLIENT" in script


def test_the_tcp_probe_takes_its_target_as_arguments() -> None:
    """`$1`/`$2`, never spliced into the script text."""
    script = _tcp(host="evil;id", port=80)

    assert "evil;id" not in script
    assert '"$1"' in script and '"$2"' in script


@asyncio
async def test_a_prober_with_no_tcp_client_is_unverifiable_not_closed(
    session: AsyncSession, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.docker.adapter import ExecResult

    lab = await _lab(
        session,
        admin_user,
        config={"success_check": {"type": "tcp", "service": "web", "port": 22}},
        services=[{"name": "web"}, {"name": "box"}],
    )
    service = VerifyService(session)
    monkeypatch.setattr(
        service,
        "_run",
        lambda *_a, **_k: _resolved(
            ExecResult(exit_code=127, stdout="CYBERFORGE_NO_PROBE_CLIENT", stderr="", duration_ms=1)
        ),
    )

    result = await service.verify(lab)

    assert result["unverifiable"] is True
    assert "refused" not in result["detail"]
