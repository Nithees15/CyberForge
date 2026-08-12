# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Evaluate a lab's declared success check.

A guided lab carries a `success_check` in its spec — a small declarative
statement of what "done" looks like. This runs it and says whether it holds.

Three deliberate constraints:

* **Declarative only.** There is no "run this script" check type. An arbitrary
  script would be a second remote-code path with none of the gating `exec` has,
  and a check that can run anything is a check nobody can audit.
* **Inside the lab, not from the host.** HTTP and TCP checks execute *from
  inside one of the lab's own containers*, so they work on an isolated network
  and require no published port. Checking from the host would only ever work
  for routed labs, which would quietly push authors toward exposing things.
* **A failure explains itself.** Every result carries a sentence saying what was
  tried and what happened, plus the author's hint. "Not passed" with no reason
  teaches nothing.
"""

from __future__ import annotations

import shlex
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError
from app.core.logging import get_logger
from app.core.security import compare_digest
from app.models.enums import LabStatus, ServiceState
from app.models.lab import Lab
from app.models.lab import LabService as LabServiceModel
from app.schemas.lab import SuccessCheck
from app.services.docker import DockerAdapter, get_docker

logger = get_logger(__name__)

#: A check must not hang a request. Generous enough for a slow first response
#: from a service that has just started, short enough to stay interactive.
CHECK_TIMEOUT_SECONDS = 15


class VerifyService:
    """Runs the `success_check` a lab template declares."""

    def __init__(
        self,
        session: AsyncSession,
        docker: DockerAdapter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.docker = docker or get_docker()
        self.settings = settings or get_settings()

    @staticmethod
    def declared_check(lab: Lab) -> SuccessCheck | None:
        """The lab's check, or None when it declares none.

        Read from `config`, where `instantiate` copies it out of the template
        spec — so a lab keeps its check even after the template it came from is
        edited or removed.
        """
        raw = (lab.config or {}).get("success_check")
        if not isinstance(raw, dict):
            return None
        try:
            return SuccessCheck.model_validate(raw)
        except ValueError:
            # A malformed check is an authoring error, not a lab failure. Log it
            # and report the lab as unverifiable rather than as failed.
            logger.warning("invalid_success_check", lab_id=str(lab.id))
            return None

    async def verify(self, lab: Lab, *, answer: str | None = None) -> dict[str, Any]:
        check = self.declared_check(lab)
        if check is None:
            return {
                "passed": False,
                "unverifiable": True,
                "detail": "This lab does not declare a success check, so there is nothing to verify.",
            }

        if check.type == "flag":
            return self._verify_flag(lab, check, answer)

        if lab.status_enum is not LabStatus.RUNNING:
            return self._fail(check, f"The lab is {lab.status}. Start it before verifying.")

        service = self._service(lab, check.service)
        if service is None:
            return self._fail(check, f"This lab has no service called '{check.service}'.")

        if check.type == "container":
            running = service.state == ServiceState.RUNNING.value
            return {
                "passed": running,
                "check_type": check.type,
                "unverifiable": False,
                "hint": None if running else check.hint,
                "detail": (
                    f"Service '{service.name}' is running."
                    if running
                    else f"Service '{service.name}' is {service.state}, not running."
                ),
            }

        # HTTP and TCP both need a container to run the probe *from*. Any
        # running service on the lab's network will do; preferring a different
        # one keeps a probe against a wedged target from being blocked by the
        # target itself.
        prober = self._prober(lab, avoid=service)
        if prober is None or not prober.container_id:
            return self._fail(
                check,
                "No running container in this lab could run the check from inside the lab network.",
            )

        if check.type == "http":
            return await self._verify_http(check, service, prober)
        return await self._verify_tcp(check, service, prober)

    # ------------------------------------------------------------- checks

    def _verify_flag(self, lab: Lab, check: SuccessCheck, answer: str | None) -> dict[str, Any]:
        if not answer:
            return self._fail(check, "Submit the flag to verify this lab.")

        expected = self._expected_flag(lab, check)
        if expected is None:
            return {
                "passed": False,
                "unverifiable": True,
                "check_type": check.type,
                "detail": (
                    f"No service in this lab defines '{check.value_env}', so the expected "
                    "answer is unknown."
                ),
            }

        # Constant-time: a flag is a secret, and a timing-distinguishable
        # comparison leaks it a character at a time.
        if compare_digest(answer.strip(), expected.strip()):
            return {
                "passed": True,
                "check_type": check.type,
                "unverifiable": False,
                "detail": "Correct.",
            }
        return self._fail(check, "That is not the right answer.")

    @staticmethod
    def _expected_flag(lab: Lab, check: SuccessCheck) -> str | None:
        for service in lab.services:
            value = (service.environment or {}).get(check.value_env or "")
            if value:
                return str(value)
        return None

    #: Emitted by a probe script when the container has no tool to run it with.
    #: A distinct marker rather than an empty or negative result, because "the
    #: prober cannot ask" and "the target said no" are different diagnoses and
    #: were previously reported identically. Against the catalog's own Kali box —
    #: which ships no curl, no wget and no nc — the HTTP check blamed the target
    #: and the TCP check reported the port closed, which was simply untrue.
    _NO_CLIENT = "CYBERFORGE_NO_PROBE_CLIENT"

    #: Pulls `200` out of a `HTTP/1.1 200 OK` status line. `sed` rather than
    #: `tr -d`, which deletes *characters* and would turn `200` into `2`.
    #:
    #: The leading `[[:space:]]*` is load-bearing: busybox `wget -S` **indents**
    #: each header by two spaces, so an anchored pattern silently matched
    #: nothing and the probe reported "no response" against a target returning
    #: a perfectly good 200.
    _STATUS_FROM_HEADERS = (
        r"sed -n 's|^[[:space:]]*HTTP/[0-9.]* \([0-9][0-9][0-9]\).*|\1|p' | head -1"
    )

    def _probe_script(self, url: str, host: str, port: int, path: str) -> str:
        """A shell HTTP probe that works in an arbitrary lab image.

        Three fallbacks, because no single tool is present in every image.
        `curl` and `wget` cover most of them; `bash`'s `/dev/tcp` covers the
        Debian-derived images that ship neither — which includes the catalog's
        own Kali box, where the original curl-or-wget probe simply could not
        run. When none is available the script says so, rather than producing
        output indistinguishable from a target that failed to answer.

        Output is uniform whichever branch runs: the body, then the status code
        alone on the final line.
        """
        quoted = shlex.quote(url)
        # Everything variable reaches bash as a **positional argument**, never
        # spliced into the script text. Interpolating the path directly meant a
        # path containing a double quote closed the `printf` string and the rest
        # ran as commands — inside the learner's own container, so not an
        # escalation, but a shell injection is not something to leave standing.
        bash_probe = (
            "exec 3<>/dev/tcp/$2/$3 || exit 1; "
            'printf "GET %s HTTP/1.0\\r\\nHost: %s:%s\\r\\nConnection: close\\r\\n\\r\\n" '
            '"$1" "$2" "$3" >&3; '
            "r=$(cat <&3); "
            f'printf "%s\\n%s" "$r" "$(printf "%s" "$r" | {self._STATUS_FROM_HEADERS})"'
        )
        bash_args = f"_ {shlex.quote(path)} {shlex.quote(host)} {shlex.quote(str(port))}"
        return "\n".join(
            [
                "if command -v curl >/dev/null 2>&1; then",
                f"  curl -sS -m 10 -o - -w '\\n%{{http_code}}' {quoted}",
                "elif command -v wget >/dev/null 2>&1; then",
                # Two calls, deliberately. `-S` writes headers to stderr and
                # `-q` suppresses them, so one invocation can yield the status
                # or the body but not both without temp files or fd juggling —
                # and a lab image may have a read-only filesystem. A second
                # request against a service on the same bridge is cheap.
                f"  s=$(wget -S -O /dev/null -T 10 {quoted} 2>&1 | {self._STATUS_FROM_HEADERS})",
                f"  b=$(wget -q -O - -T 10 {quoted} 2>/dev/null)",
                '  printf "%s\\n%s" "$b" "$s"',
                "elif command -v bash >/dev/null 2>&1; then",
                f"  bash -c {shlex.quote(bash_probe)} {bash_args}",
                "else",
                f"  echo {self._NO_CLIENT}",
                "  exit 127",
                "fi",
            ]
        )

    async def _verify_http(
        self, check: SuccessCheck, target: LabServiceModel, prober: LabServiceModel
    ) -> dict[str, Any]:
        url = f"http://{target.name}:{check.port}{check.path}"
        command = [
            "sh",
            "-c",
            self._probe_script(url, target.name, int(check.port or 80), check.path or "/"),
        ]
        result = await self._run(prober, command)
        if result is None:
            return self._fail(check, f"Could not run the check from '{prober.name}'.")

        if self._NO_CLIENT in result.stdout or self._NO_CLIENT in result.stderr:
            # Not a failure of the exercise — the platform could not perform the
            # measurement, which is what `unverifiable` exists to express.
            return {
                "passed": False,
                "unverifiable": True,
                "check_type": check.type,
                "detail": (
                    f"'{prober.name}' has no curl, wget or bash, so this lab cannot run an "
                    "HTTP check from inside its own network. Add one of them to that image, "
                    "or add a service that has one."
                ),
                "hint": None,
            }

        body, _, status = result.stdout.rpartition("\n")
        status_code = status.strip()

        if check.expect_status is not None and status_code != str(check.expect_status):
            return self._fail(
                check,
                f"GET {url} returned {status_code or 'no response'}, expected {check.expect_status}.",
            )
        if check.expect_body_contains and check.expect_body_contains not in body:
            return self._fail(
                check, f"GET {url} responded, but the body did not contain the expected text."
            )
        if check.expect_status is None and not status_code:
            return self._fail(check, f"GET {url} did not respond.")

        return {
            "passed": True,
            "check_type": check.type,
            "unverifiable": False,
            "detail": f"GET {url} returned {status_code} as expected.",
        }

    def _tcp_script(self, host: str, port: int) -> str:
        """A shell TCP connect that works in an arbitrary lab image.

        The original `nc -z … && echo open || echo closed` had a worse failure
        than the HTTP probe's: an image without `nc` — the catalog's own Kali
        box among them — took the `||` branch and reported the port **closed**.
        That is not an ambiguous result, it is a wrong one, and it is
        indistinguishable from a genuinely refused connection.
        """
        return "\n".join(
            [
                "if command -v nc >/dev/null 2>&1; then",
                '  nc -z -w 5 "$1" "$2" && echo open || echo closed',
                "elif command -v bash >/dev/null 2>&1; then",
                '  bash -c \'exec 3<>/dev/tcp/$1/$2\' _ "$1" "$2" '
                "2>/dev/null && echo open || echo closed",
                "else",
                f"  echo {self._NO_CLIENT}",
                "  exit 127",
                "fi",
            ]
        )

    async def _verify_tcp(
        self, check: SuccessCheck, target: LabServiceModel, prober: LabServiceModel
    ) -> dict[str, Any]:
        port = int(check.port or 0)
        command = [
            "sh",
            "-c",
            self._tcp_script(target.name, port),
            "_",
            target.name,
            str(port),
        ]
        result = await self._run(prober, command)
        if result is None:
            return self._fail(check, f"Could not run the check from '{prober.name}'.")

        if self._NO_CLIENT in result.stdout or self._NO_CLIENT in result.stderr:
            return {
                "passed": False,
                "unverifiable": True,
                "check_type": check.type,
                "detail": (
                    f"'{prober.name}' has neither nc nor bash, so this lab cannot test a TCP "
                    "port from inside its own network. Add one of them to that image, or add "
                    "a service that has one."
                ),
                "hint": None,
            }

        opened = "open" in result.stdout
        return {
            "passed": opened,
            "check_type": check.type,
            "unverifiable": False,
            "hint": None if opened else check.hint,
            "detail": (
                f"{target.name}:{check.port} accepted a connection."
                if opened
                else f"{target.name}:{check.port} refused the connection."
            ),
        }

    # ------------------------------------------------------------ plumbing

    async def _run(self, prober: LabServiceModel, command: list[str]) -> Any:
        """Execute inside the lab.

        Deliberately *not* gated on `docker_exec_enabled`. That flag governs a
        user running arbitrary commands; this runs a fixed, server-authored
        probe against the lab's own service, and disabling the console should
        not disable grading.
        """
        if not prober.container_id:
            return None
        try:
            return await self.docker.exec_command(
                prober.container_id, command, timeout=CHECK_TIMEOUT_SECONDS
            )
        except Exception as exc:  # noqa: BLE001 — a probe failure is a result, not a crash
            logger.info("verify_probe_failed", error=str(exc))
            return None

    @staticmethod
    def _service(lab: Lab, name: str | None) -> LabServiceModel | None:
        return next((s for s in lab.services if s.name == name), None)

    @staticmethod
    def _prober(lab: Lab, *, avoid: LabServiceModel) -> LabServiceModel | None:
        running = [
            s for s in lab.services if s.state == ServiceState.RUNNING.value and s.container_id
        ]
        return next((s for s in running if s.id != avoid.id), None) or next(iter(running), None)

    @staticmethod
    def _fail(check: SuccessCheck, detail: str) -> dict[str, Any]:
        return {
            "passed": False,
            "check_type": check.type,
            "unverifiable": False,
            "detail": detail,
            "hint": check.hint,
        }


def require_verifiable(lab: Lab) -> None:
    """Guard for endpoints that only make sense on a guided lab."""
    if VerifyService.declared_check(lab) is None:
        raise ConflictError(
            "This lab declares no success check, so it cannot be verified.",
            code="not_verifiable",
        )
