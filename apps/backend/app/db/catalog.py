# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The vulnerable-target catalog.

Curated, ready-to-run wrappers around the training targets people actually use —
DVWA, Juice Shop, WebGoat, bWAPP, Metasploitable2 — plus a Kali attacker box
that joins the lab network.

Written for external documentation to depend on. Three properties matter:

**Stable slugs.** ``web/dvwa``, ``player/kali`` and friends are a public
interface. External content links a template by slug and must not have it drift.
Renaming one is a breaking change.

**Isolated by default.** Every target sits on an ``internal`` network with no
published port. A target is meant to be attacked *from the player box on the
same network*, not exposed to the host — and several of these are deliberately,
seriously vulnerable. Publishing a port is a decision the author makes
explicitly, which is exactly the coupling ADR-0033 enforces at start time.

**ATT&CK ids, not names.** ``attack`` holds technique ids only. Names are
revised between ATT&CK versions; ids are stable, so an external index linking
the same technique stays in step.

The images are pulled from public registries on first start. They are large
compared to the rest of the built-ins, which is why estimated memory is stated
honestly rather than optimistically.
"""

from __future__ import annotations

from typing import Any

#: The network every catalog target shares with the player box. Isolated, so a
#: deliberately vulnerable service is reachable from the attacker container and
#: from nowhere else.
LAB_NET = "labnet"

_ISOLATED = [
    {
        "name": LAB_NET,
        "internal": True,
        "description": "Isolated. The player box is on it; the host is not.",
    }
]


def _player_service(position: int = 1) -> dict[str, Any]:
    """The Kali attacker box, as a service within another lab's spec.

    `sleep infinity` because a container exits when its command does, and an
    attacker box has no job of its own — it exists to be shelled into. Kali's
    `kali-rolling` base is deliberately minimal; `apt install` what a given
    exercise needs, and remember it is gone on the next lab start.
    """
    return {
        "name": "player",
        "description": "Kali attacker box. Open a console here.",
        "image": "kalilinux/kali-rolling:latest",
        "command": "sleep infinity",
        "networks": [LAB_NET],
        "memory_limit_mb": 1024,
        "position": position,
        "is_entrypoint": True,
        # Kali needs more than nothing to be useful: installing packages and
        # binding raw sockets for scanning both require capabilities the
        # platform drops by default. Still not privileged.
        "capabilities": {
            "add": ["NET_RAW", "NET_ADMIN", "CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE"],
            "drop": ["ALL"],
            "privileged": False,
        },
    }


CATALOG_TEMPLATES: list[dict[str, Any]] = [
    # ------------------------------------------------------------ player box
    {
        "slug": "player/kali",
        "name": "Kali attacker box",
        "summary": "A Kali container on an isolated lab network — the attacker side of any exercise.",
        "description": (
            "A Kali Linux container with no target attached, on an isolated network.\n\n"
            "Most exercises want a shell on the same network as something else. Start "
            "this alongside a target lab and attach both to `labnet`, or use one of the "
            "combined `web/*` templates which already bundle a player box.\n\n"
            "Open a console on the `player` service. Anything you `apt install` lives "
            "for the life of the container and is gone when the lab restarts — install "
            "in the exercise, not once."
        ),
        "category": "red_team",
        "difficulty": "beginner",
        "icon": "terminal",
        "estimated_memory_mb": 1024,
        "estimated_duration_minutes": 0,
        "tags": ["kali", "attacker", "player", "toolbox"],
        "attack": [],
        "spec": {
            "name": "Kali attacker box",
            "category": "red_team",
            "difficulty": "beginner",
            "memory_limit_mb": 1536,
            "auto_sleep_minutes": 120,
            "networks_spec": _ISOLATED,
            "services": [_player_service(position=0)],
            "brief_markdown": (
                "## Attacker box\n\n"
                "You have a Kali shell on `labnet`. Nothing else is on this network yet.\n\n"
                "Attach a target by adding a service to this lab, or start one of the "
                "`web/*` catalog labs which bundle a target and a player box together.\n\n"
                "```sh\n"
                "apt update && apt install -y nmap curl\n"
                "nmap -sV target\n"
                "```"
            ),
        },
    },
    # ---------------------------------------------------------------- DVWA
    {
        "slug": "web/dvwa",
        "name": "DVWA — Damn Vulnerable Web Application",
        "summary": (
            "The classic teaching target: SQLi, XSS, command injection, "
            "file upload, at four difficulty levels."
        ),
        "description": (
            "DVWA with a MariaDB backend and a Kali player box, all on one isolated network.\n\n"
            "**Log in as `admin` / `password`, then press *Create / Reset Database*** — DVWA "
            "does not seed itself, and every exercise fails confusingly until you do.\n\n"
            "Security level is set to *low* on first run. Raise it in DVWA's own settings "
            "as you work: the same exercise at *low*, *medium* and *high* is the point of "
            "this target.\n\n"
            "Nothing is published to the host. Reach the app from the player box at "
            "`http://dvwa`."
        ),
        "category": "web",
        "difficulty": "beginner",
        "icon": "bug",
        "estimated_memory_mb": 1024,
        "estimated_duration_minutes": 90,
        "tags": ["web", "sqli", "xss", "command-injection", "owasp-top-10", "dvwa"],
        # Exploitation of a public-facing app; SQLi and command injection as the
        # techniques the exercises actually teach.
        "attack": ["T1190", "T1059", "T1505.003"],
        "spec": {
            "name": "DVWA",
            "category": "web",
            "difficulty": "beginner",
            "memory_limit_mb": 1536,
            "auto_sleep_minutes": 60,
            "networks_spec": _ISOLATED,
            "services": [
                {
                    "name": "dvwa",
                    "description": "The vulnerable application. Reach it at http://dvwa.",
                    "image": "vulnerables/web-dvwa:latest",
                    "networks": [LAB_NET],
                    "memory_limit_mb": 512,
                    "position": 0,
                    # The stock image runs Apache as root and writes to its own
                    # config at boot; without these it fails to start under the
                    # platform's default `cap_drop: ALL`.
                    "capabilities": {
                        "add": ["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE", "NET_BIND_SERVICE"],
                        "drop": ["ALL"],
                        "privileged": False,
                    },
                },
                _player_service(position=1),
            ],
            "brief_markdown": (
                "## DVWA\n\n"
                "**Setup, before anything else:** browse to `http://dvwa`, sign in as "
                "`admin` / `password`, and press **Create / Reset Database**.\n\n"
                "### Objective\n"
                "Use the SQL Injection page to list the application's users.\n\n"
                "### From the player box\n"
                "```sh\n"
                "apt update && apt install -y curl sqlmap\n"
                "curl -s http://dvwa/login.php | head\n"
                "```\n\n"
                "Then raise the security level and do it again — the difference between "
                "*low* and *high* is the lesson."
            ),
            "success_check": {
                "type": "http",
                "service": "dvwa",
                "port": 80,
                "path": "/login.php",
                "expect_status": 200,
                "hint": (
                    "The DVWA container is not serving yet. Give it a moment "
                    "after start, then check the lab's containers."
                ),
            },
        },
    },
    # --------------------------------------------------------- Juice Shop
    {
        "slug": "web/juice-shop",
        "name": "OWASP Juice Shop",
        "summary": (
            "A modern single-page app with the whole OWASP Top "
            "10 hidden in it, and a built-in scoreboard."
        ),
        "description": (
            "OWASP Juice Shop with a Kali player box on an isolated network.\n\n"
            "Juice Shop grades itself — find the hidden scoreboard and it tracks which "
            "challenges you have solved, which makes it the best self-directed target in "
            "this catalog.\n\n"
            "It is a modern JavaScript application rather than a PHP relic, so the bugs "
            "look like bugs you would find in current software. Reach it from the player "
            "box at `http://juice-shop:3000`."
        ),
        "category": "web",
        "difficulty": "intermediate",
        "icon": "shopping-cart",
        "estimated_memory_mb": 1024,
        "estimated_duration_minutes": 120,
        "tags": ["web", "owasp-top-10", "spa", "juice-shop", "xss", "sqli", "jwt"],
        "attack": ["T1190", "T1552.001", "T1078", "T1213"],
        "spec": {
            "name": "OWASP Juice Shop",
            "category": "web",
            "difficulty": "intermediate",
            "memory_limit_mb": 1536,
            "auto_sleep_minutes": 60,
            "networks_spec": _ISOLATED,
            "services": [
                {
                    "name": "juice-shop",
                    "description": "The application. Reach it at http://juice-shop:3000.",
                    "image": "bkimminich/juice-shop:latest",
                    "networks": [LAB_NET],
                    "memory_limit_mb": 768,
                    "position": 0,
                },
                _player_service(position=1),
            ],
            "brief_markdown": (
                "## OWASP Juice Shop\n\n"
                "### Objective\n"
                "Find the hidden **scoreboard**, then solve at least one challenge.\n\n"
                "The scoreboard is not linked from anywhere in the interface. Look at what "
                "the application ships to the browser.\n\n"
                "### From the player box\n"
                "```sh\n"
                "apt update && apt install -y curl\n"
                "curl -s http://juice-shop:3000/ | grep -o 'main.*\\.js'\n"
                "```"
            ),
            "success_check": {
                "type": "http",
                "service": "juice-shop",
                "port": 3000,
                "path": "/",
                "expect_status": 200,
                "expect_body_contains": "OWASP Juice Shop",
                "hint": "Juice Shop takes 20-40 seconds to boot on first start. Try again shortly.",
            },
        },
    },
    # ------------------------------------------------------------- WebGoat
    {
        "slug": "web/webgoat",
        "name": "OWASP WebGoat",
        "summary": (
            "A guided, lesson-by-lesson tour of web vulnerabilities, "
            "with the theory alongside each exercise."
        ),
        "description": (
            "WebGoat teaches rather than merely presenting a target: each lesson explains "
            "the vulnerability, then asks you to exploit it, and checks your answer.\n\n"
            "Start here if the vulnerability class itself is unfamiliar; use DVWA or Juice "
            "Shop when you want to practise finding bugs rather than being shown them.\n\n"
            "Register a local account on first visit. Reach it at `http://webgoat:8080/WebGoat`."
        ),
        "category": "web",
        "difficulty": "beginner",
        "icon": "graduation-cap",
        "estimated_memory_mb": 1280,
        "estimated_duration_minutes": 120,
        "tags": ["web", "owasp-top-10", "guided", "webgoat", "training"],
        "attack": ["T1190", "T1059", "T1552.001"],
        "spec": {
            "name": "OWASP WebGoat",
            "category": "web",
            "difficulty": "beginner",
            "memory_limit_mb": 1792,
            "auto_sleep_minutes": 60,
            "networks_spec": _ISOLATED,
            "services": [
                {
                    "name": "webgoat",
                    "description": "WebGoat and WebWolf. Reach it at http://webgoat:8080/WebGoat.",
                    "image": "webgoat/webgoat:latest",
                    "networks": [LAB_NET],
                    "memory_limit_mb": 1024,
                    "position": 0,
                    "environment": {"TZ": "UTC"},
                },
                _player_service(position=1),
            ],
            "brief_markdown": (
                "## OWASP WebGoat\n\n"
                "### Objective\n"
                "Register an account at `http://webgoat:8080/WebGoat`, then complete the "
                "**SQL Injection (intro)** lesson.\n\n"
                "WebGoat marks each lesson complete itself, so it grades you as you go.\n\n"
                "This is a Java application and takes a minute or so to become ready on "
                "first start."
            ),
            "success_check": {
                "type": "http",
                "service": "webgoat",
                "port": 8080,
                "path": "/WebGoat/login",
                "expect_status": 200,
                "hint": "WebGoat is a Java app and is slow to boot — allow a minute after the lab starts.",
            },
        },
    },
    # --------------------------------------------------------------- bWAPP
    {
        "slug": "web/bwapp",
        "name": "bWAPP — buggy web application",
        "summary": "Over a hundred distinct web vulnerabilities, wider in coverage than DVWA.",
        "description": (
            "bWAPP covers considerably more ground than DVWA — well beyond the OWASP Top "
            "10, into XXE, SSRF, deserialisation and more obscure classes.\n\n"
            "**Visit `http://bwapp/install.php` once and press *install*** before anything "
            "else; the database is not seeded until you do.\n\n"
            "Default credentials are `bee` / `bug`. Reach it from the player box at "
            "`http://bwapp`."
        ),
        "category": "web",
        "difficulty": "intermediate",
        "icon": "bug-play",
        "estimated_memory_mb": 768,
        "estimated_duration_minutes": 120,
        "tags": ["web", "bwapp", "xxe", "ssrf", "owasp-top-10"],
        "attack": ["T1190", "T1059", "T1505.003", "T1213"],
        "spec": {
            "name": "bWAPP",
            "category": "web",
            "difficulty": "intermediate",
            "memory_limit_mb": 1280,
            "auto_sleep_minutes": 60,
            "networks_spec": _ISOLATED,
            "services": [
                {
                    "name": "bwapp",
                    "description": "bWAPP with its bundled MySQL. Reach it at http://bwapp.",
                    "image": "raesene/bwapp:latest",
                    "networks": [LAB_NET],
                    "memory_limit_mb": 512,
                    "position": 0,
                    "capabilities": {
                        "add": ["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE", "NET_BIND_SERVICE"],
                        "drop": ["ALL"],
                        "privileged": False,
                    },
                },
                _player_service(position=1),
            ],
            "brief_markdown": (
                "## bWAPP\n\n"
                "**Setup:** browse to `http://bwapp/install.php` and press *install*. "
                "Then sign in as `bee` / `bug`.\n\n"
                "### Objective\n"
                "Pick the **XML External Entity (XXE)** bug and read a file from the "
                "server's filesystem.\n\n"
                "bWAPP has a security-level selector like DVWA — start at *low*."
            ),
            "success_check": {
                "type": "http",
                "service": "bwapp",
                "port": 80,
                "path": "/login.php",
                "expect_status": 200,
                "hint": (
                    "Not serving yet. Check the lab's containers, "
                    "and remember install.php must be run once."
                ),
            },
        },
    },
    # ----------------------------------------------------- Metasploitable 2
    {
        "slug": "network/metasploitable2",
        "name": "Metasploitable 2",
        "summary": (
            "A whole vulnerable host: many exposed network services, "
            "for scanning and exploitation practice."
        ),
        "description": (
            "Metasploitable 2 is a deliberately vulnerable Linux host rather than a single "
            "web application. It exposes a long list of network services — FTP, SSH, "
            "Telnet, SMTP, HTTP, Samba, MySQL, PostgreSQL and more — several with known "
            "remote exploits.\n\n"
            "This is the right target for practising **discovery and enumeration**: run a "
            "scan, read the versions, decide what to attack.\n\n"
            "**This host is trivially exploitable by design.** It sits on an isolated "
            "network with nothing published, and it should stay that way. Do not route "
            "this lab to your host network."
        ),
        "category": "network",
        "difficulty": "intermediate",
        "icon": "server-crash",
        "estimated_memory_mb": 1024,
        "estimated_duration_minutes": 120,
        "tags": ["network", "enumeration", "nmap", "metasploit", "metasploitable"],
        "attack": ["T1046", "T1190", "T1210", "T1110", "T1078"],
        "spec": {
            "name": "Metasploitable 2",
            "category": "network",
            "difficulty": "intermediate",
            "memory_limit_mb": 1792,
            "auto_sleep_minutes": 60,
            "networks_spec": _ISOLATED,
            "services": [
                {
                    "name": "target",
                    "description": "The vulnerable host. Scan it from the player box.",
                    "image": "tleemcjr/metasploitable2:latest",
                    "command": "sh -c '/bin/services.sh && sleep infinity'",
                    "networks": [LAB_NET],
                    "memory_limit_mb": 768,
                    "position": 0,
                    # An entire vulnerable host in a container: the service
                    # bundle needs to bind privileged ports and change identity.
                    "capabilities": {
                        "add": [
                            "CHOWN",
                            "SETUID",
                            "SETGID",
                            "DAC_OVERRIDE",
                            "NET_BIND_SERVICE",
                            "NET_RAW",
                            "SYS_CHROOT",
                            "FOWNER",
                            "KILL",
                        ],
                        "drop": ["ALL"],
                        "privileged": False,
                    },
                },
                _player_service(position=1),
            ],
            "brief_markdown": (
                "## Metasploitable 2\n\n"
                "### Objective\n"
                "Enumerate the target and identify **three** services with known "
                "vulnerabilities, with their versions.\n\n"
                "### From the player box\n"
                "```sh\n"
                "apt update && apt install -y nmap\n"
                "nmap -sV -p- target\n"
                "```\n\n"
                "Record what you find as findings on an engagement — that is what the "
                "Engagements section is for."
            ),
            "success_check": {
                "type": "tcp",
                "service": "target",
                "port": 21,
                "hint": (
                    "The service bundle takes a few seconds after start. "
                    "If FTP never opens, check the target's logs."
                ),
            },
        },
    },
]
