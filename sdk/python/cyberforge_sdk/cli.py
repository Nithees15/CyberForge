# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""``cyberforge`` — a command-line client for the CyberForge API.

Exists so documentation can express a lab step as one readable line instead of a
`curl` incantation with a bearer token spliced into it:

    cyberforge lab import ./lab.json
    cyberforge lab start dvwa

Deliberately a **pure API client**. It holds no privileged path of its own, so
authentication, RBAC and the audit trail apply to it exactly as they do to the
browser — a command run here is indistinguishable, and equally accountable.

Credentials live in ``~/.cyberforge/credentials.json`` at mode 0600. The token
is a short-lived access token plus its refresh token; `login` is the only
command that ever handles a password.

Standard library only. A documentation reader should be able to run this without
first installing a dependency tree, and the SDK's own deps are for plugin
authors, not for this.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

__all__ = ["main"]

DEFAULT_URL = "http://localhost:8000"
CREDENTIALS = Path.home() / ".cyberforge" / "credentials.json"


class CliError(Exception):
    """A failure worth printing plainly, without a traceback.

    Carries the HTTP status when there was one, so the retry-on-expiry path can
    key on `401` rather than on whether the server's prose happened to contain
    the word "token".
    """

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------- credentials


def _load() -> dict[str, Any]:
    if not CREDENTIALS.exists():
        raise CliError("Not signed in. Run 'cyberforge login' first.")
    return dict(json.loads(CREDENTIALS.read_text(encoding="utf-8")))


def _save(data: dict[str, Any]) -> None:
    CREDENTIALS.parent.mkdir(parents=True, exist_ok=True)
    CREDENTIALS.write_text(json.dumps(data, indent=2), encoding="utf-8")
    # Best effort: a no-op on Windows, which uses ACLs rather than mode bits.
    try:
        CREDENTIALS.chmod(0o600)
    except OSError:
        pass


# ---------------------------------------------------------------- transport


def _request(
    method: str,
    path: str,
    *,
    body: Any = None,
    token: str | None = None,
    base: str | None = None,
    timeout: float = 60.0,
) -> Any:
    base = (base or DEFAULT_URL).rstrip("/")
    url = f"{base}/api/v1{path}"
    payload = json.dumps(body).encode() if body is not None else None

    request = urllib.request.Request(url, data=payload, method=method)
    request.add_header("Accept", "application/json")
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        raise CliError(_problem(error), status=error.code) from error
    except urllib.error.URLError as error:
        raise CliError(
            f"Could not reach CyberForge at {base} — {error.reason}"
        ) from error
    except TimeoutError as error:
        # Caught separately from URLError, which does not wrap a *read* timeout —
        # a slow response surfaced as an unhandled traceback. Named actionably
        # because the usual cause is a first start pulling a large image, where
        # the server is working fine and the client simply stopped waiting.
        raise CliError(
            f"{method} {path} did not answer within {timeout:.0f}s.\n"
            "  The server may still be working — a first start pulls the image, "
            "which can take several minutes.\n"
            "  Check with 'cyberforge lab ls' before retrying."
        ) from error


def _problem(error: urllib.error.HTTPError) -> str:
    """Render an RFC 9457 problem document as one readable line."""
    try:
        document = json.loads(error.read())
    except (ValueError, OSError):
        return f"HTTP {error.code}"

    parts = [
        str(document.get("detail") or document.get("title") or f"HTTP {error.code}")
    ]
    for entry in document.get("errors") or []:
        parts.append(f"  {entry.get('field')}: {entry.get('message')}")
    return "\n".join(parts)


#: Lifecycle actions block on Docker, and a first start pulls the image. DVWA
#: alone is ~950 MB, which is minutes on an ordinary connection — the default
#: 60s turned an ordinary first run into a traceback while the server carried on
#: and started the lab successfully.
LIFECYCLE_TIMEOUT = 900.0


def _call(method: str, path: str, *, body: Any = None, timeout: float = 60.0) -> Any:
    """An authenticated call that refreshes once on expiry.

    An access token lives fifteen minutes, which is shorter than a documentation
    session. Refreshing transparently keeps `cyberforge lab start` from failing
    with an authentication error twenty minutes into an exercise.
    """
    creds = _load()
    try:
        return _request(
            method,
            path,
            body=body,
            token=creds.get("access_token"),
            base=creds.get("url"),
            timeout=timeout,
        )
    except CliError as error:
        # `401`, not a substring of the message. Matching on prose meant a
        # server that reworded its problem detail silently stopped triggering a
        # refresh, and the command failed with an authentication error the CLI
        # was perfectly able to recover from.
        if error.status != 401:
            raise
        try:
            refreshed = _request(
                "POST",
                "/auth/refresh",
                body={"refresh_token": creds.get("refresh_token")},
                base=creds.get("url"),
            )
        except CliError as refresh_error:
            if refresh_error.status != 401:
                raise
            # The refresh token has aged out too, which no retry can fix. Say
            # the one thing that does, rather than passing the server's
            # description of a token the reader never knew existed.
            raise CliError(
                "Your session has expired. Run 'cyberforge login' to sign in again."
            ) from refresh_error
        creds["access_token"] = refreshed["access_token"]
        if refreshed.get("refresh_token"):
            creds["refresh_token"] = refreshed["refresh_token"]
        _save(creds)
        return _request(
            method,
            path,
            body=body,
            token=creds["access_token"],
            base=creds.get("url"),
            timeout=timeout,
        )


def _resolve_lab(reference: str) -> dict[str, Any]:
    """Find a lab by id, slug or name — whichever the reader has to hand.

    Documentation says "start the dvwa lab", not "start
    3dacb626-53fe-4d07-96a3-0bfb868bec1b", so a name has to work.
    """
    page = _call("GET", f"/labs?size=100&q={urllib.parse.quote(reference)}")
    items = page.get("items", []) if isinstance(page, dict) else []
    if not items:
        page = _call("GET", "/labs?size=200")
        items = page.get("items", []) if isinstance(page, dict) else []

    lowered = reference.lower()
    for lab in items:
        if lowered in {
            str(lab.get("id")),
            str(lab.get("slug")).lower(),
            str(lab.get("name")).lower(),
        }:
            return dict(lab)
    raise CliError(
        f"No lab matches '{reference}'. Run 'cyberforge lab ls' to see what exists."
    )


# ----------------------------------------------------------------- commands


def cmd_login(args: argparse.Namespace) -> int:
    username = args.username or input("Username: ")
    password = (
        args.password
        or os.environ.get("CYBERFORGE_PASSWORD")
        or getpass.getpass("Password: ")
    )

    tokens = _request(
        "POST",
        "/auth/login",
        body={"identifier": username, "password": password},
        base=args.url,
    )
    _save(
        {
            "url": (args.url or DEFAULT_URL).rstrip("/"),
            "username": username,
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token"),
        }
    )
    print(f"Signed in as {username} at {(args.url or DEFAULT_URL).rstrip('/')}")
    return 0


def cmd_logout(_: argparse.Namespace) -> int:
    if CREDENTIALS.exists():
        CREDENTIALS.unlink()
    print("Signed out.")
    return 0


def cmd_lab_ls(args: argparse.Namespace) -> int:
    page = _call("GET", f"/labs?size={args.limit}")
    items = page.get("items", [])
    if not items:
        print("No labs.")
        return 0
    width = max(len(str(lab.get("slug", ""))) for lab in items)
    for lab in items:
        print(
            f"{lab.get('slug', '')!s:<{width}}  {lab.get('status', ''):<12}  {lab.get('name', '')}"
        )
    return 0


def cmd_lab_import(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.exists():
        raise CliError(f"No such file: {path}")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise CliError(f"{path} is not valid JSON — {error}") from error

    # Accept both a full export document and a bare lab spec, because a
    # hand-written `lab.json` is usually the latter.
    if "lab" not in document:
        document = {"lab": document, "services": document.get("services", [])}

    if args.name:
        document["new_name"] = args.name

    lab = _call("POST", "/labs/import", body=document)
    print(f"Imported '{lab['name']}' ({lab['slug']})")
    if args.start:
        return _start(lab["id"], lab["name"])
    print(f"Start it with:  cyberforge lab start {lab['slug']}")
    return 0


def cmd_lab_export(args: argparse.Namespace) -> int:
    lab = _resolve_lab(args.lab)
    document = _call("GET", f"/labs/{lab['id']}/export")
    text = json.dumps(document, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(text)
    return 0


def cmd_lab_from_template(args: argparse.Namespace) -> int:
    page = _call(
        "GET", f"/labs/templates?size=200&q={urllib.parse.quote(args.template)}"
    )
    match = next(
        (t for t in page.get("items", []) if t.get("slug") == args.template),
        next(iter(page.get("items", [])), None),
    )
    if match is None:
        raise CliError(
            f"No template matches '{args.template}'. Try 'cyberforge template ls'."
        )

    lab = _call(
        "POST",
        f"/labs/templates/{match['id']}/instantiate",
        body={"name": args.name} if args.name else {},
    )
    print(f"Created '{lab['name']}' ({lab['slug']}) from {match['slug']}")
    if args.start:
        return _start(lab["id"], lab["name"])
    return 0


def _start(lab_id: str, name: str) -> int:
    print(f"Starting '{name}'… (a first start pulls the image, which can take a while)")
    result = _call("POST", f"/labs/{lab_id}/actions/start", timeout=LIFECYCLE_TIMEOUT)
    outcome = result.get("result", {}) if isinstance(result, dict) else {}
    if outcome.get("status") == "error":
        # A lifecycle action reports its outcome in the body rather than the
        # status code, so a plain 200 is not the same as success.
        raise CliError(outcome.get("message") or f"Could not start '{name}'.")
    print(f"'{name}' is {outcome.get('status', 'started')}")
    for endpoint in _endpoints(lab_id):
        print(f"  {endpoint}")
    return 0


def _endpoints(lab_id: str) -> list[str]:
    detail = _call("GET", f"/labs/{lab_id}")
    return [
        f"{service['name']}: {endpoint['url']}"
        for service in detail.get("services", [])
        for endpoint in service.get("endpoints") or []
    ]


def cmd_lab_action(args: argparse.Namespace, action: str) -> int:
    lab = _resolve_lab(args.lab)
    if action == "start":
        return _start(lab["id"], lab["name"])
    result = _call(
        "POST", f"/labs/{lab['id']}/actions/{action}", timeout=LIFECYCLE_TIMEOUT
    )
    outcome = result.get("result", {}) if isinstance(result, dict) else {}
    print(f"'{lab['name']}' is {outcome.get('status', action)}")
    return 0


def cmd_lab_rm(args: argparse.Namespace) -> int:
    lab = _resolve_lab(args.lab)
    suffix = "?hard=true" if args.hard else ""
    _call("DELETE", f"/labs/{lab['id']}{suffix}")
    print(f"Deleted '{lab['name']}'{' permanently' if args.hard else ''}")
    return 0


def cmd_lab_verify(args: argparse.Namespace) -> int:
    lab = _resolve_lab(args.lab)
    result = _call("POST", f"/labs/{lab['id']}/verify", body={"answer": args.answer})
    if result.get("unverifiable"):
        print(f"? {result['detail']}")
        return 2
    print(f"{'PASS' if result['passed'] else 'FAIL'}  {result['detail']}")
    if not result["passed"] and result.get("hint"):
        print(f"      hint: {result['hint']}")
    return 0 if result["passed"] else 1


def cmd_template_ls(args: argparse.Namespace) -> int:
    query = [f"size={args.limit}"]
    for key in ("category", "difficulty", "tag", "attack"):
        value = getattr(args, key, None)
        if value:
            query.append(f"{key}={urllib.parse.quote(value)}")
    page = _call("GET", f"/labs/templates?{'&'.join(query)}")
    items = page.get("items", [])
    if not items:
        print("No templates match.")
        return 0
    width = max(len(str(t.get("slug", ""))) for t in items)
    for template in items:
        print(
            f"{template.get('slug', '')!s:<{width}}  {template.get('summary') or template.get('name')}"
        )
    return 0


# ------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cyberforge",
        description="Command-line client for a CyberForge instance.",
    )
    parser.add_argument("--url", help=f"Base URL (default {DEFAULT_URL}).")
    sub = parser.add_subparsers(dest="command", required=True)

    login = sub.add_parser("login", help="Sign in and store a token.")
    login.add_argument("-u", "--username")
    login.add_argument(
        "-p",
        "--password",
        help="Prompted for if omitted. Prefer CYBERFORGE_PASSWORD over passing it here — "
        "an argument is visible in the process list and your shell history.",
    )
    login.set_defaults(func=cmd_login)

    sub.add_parser("logout", help="Forget the stored token.").set_defaults(
        func=cmd_logout
    )

    lab = sub.add_parser("lab", help="Work with labs.").add_subparsers(
        dest="lab_command", required=True
    )

    ls = lab.add_parser("ls", help="List labs.")
    ls.add_argument("--limit", type=int, default=50)
    ls.set_defaults(func=cmd_lab_ls)

    imp = lab.add_parser("import", help="Create a lab from a .json file.")
    imp.add_argument("file")
    imp.add_argument("--name", help="Override the lab name, avoiding a slug collision.")
    imp.add_argument("--start", action="store_true", help="Start it once imported.")
    imp.set_defaults(func=cmd_lab_import)

    exp = lab.add_parser("export", help="Write a lab out as portable JSON.")
    exp.add_argument("lab", help="Id, slug or name.")
    exp.add_argument("-o", "--output", help="File to write. Defaults to stdout.")
    exp.set_defaults(func=cmd_lab_export)

    new = lab.add_parser("new", help="Create a lab from a template.")
    new.add_argument("template", help="Template slug, e.g. web/dvwa.")
    new.add_argument("--name")
    new.add_argument("--start", action="store_true")
    new.set_defaults(func=cmd_lab_from_template)

    for action in (
        "start",
        "stop",
        "sleep",
        "resume",
        "restart",
        "archive",
        "unarchive",
    ):
        command = lab.add_parser(action, help=f"{action.capitalize()} a lab.")
        command.add_argument("lab", help="Id, slug or name.")
        command.set_defaults(func=lambda a, _action=action: cmd_lab_action(a, _action))

    remove = lab.add_parser("rm", help="Delete a lab.")
    remove.add_argument("lab")
    remove.add_argument("--hard", action="store_true", help="Delete permanently.")
    remove.set_defaults(func=cmd_lab_rm)

    verify = lab.add_parser("verify", help="Check the lab's success condition.")
    verify.add_argument("lab")
    verify.add_argument("--answer", help="Required for a flag check.")
    verify.set_defaults(func=cmd_lab_verify)

    template = sub.add_parser("template", help="Browse templates.").add_subparsers(
        dest="template_command", required=True
    )
    tls = template.add_parser("ls", help="List templates.")
    tls.add_argument("--limit", type=int, default=50)
    tls.add_argument("--category")
    tls.add_argument("--difficulty")
    tls.add_argument("--tag")
    tls.add_argument("--attack", help="ATT&CK technique id, e.g. T1190.")
    tls.set_defaults(func=cmd_template_ls)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = args.func(args)
        return int(result or 0)
    except CliError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
