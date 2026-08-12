# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Built-in lab templates.

Each ``spec`` is exactly the JSON body ``POST /api/v1/labs`` accepts, so
instantiating a template is a pure data operation with no special-casing.

Image choices favour small, widely-mirrored images so a first lab starts quickly
on a modest connection. Every template defaults to an **internal** network — a
lab has no route to the host or the internet unless its author opts in.
"""

from __future__ import annotations

from typing import Any

BUILTIN_TEMPLATES: list[dict[str, Any]] = [
    {
        "slug": "blank-lab",
        "name": "Blank lab",
        "summary": "An empty lab you can build up service by service.",
        "description": (
            "Starts with no services. Use this when you want full control over the "
            "environment rather than adapting a preset."
        ),
        "category": "general",
        "difficulty": "beginner",
        "icon": "square-dashed",
        "estimated_memory_mb": 0,
        "estimated_duration_minutes": 0,
        "spec": {
            "name": "Blank lab",
            "description": "An empty lab.",
            "category": "general",
            "difficulty": "beginner",
            "services": [],
            "tags": [],
        },
    },
    {
        "slug": "web-recon-basics",
        "name": "Web reconnaissance basics",
        "summary": "A small static web target plus an Alpine attacker box on an isolated network.",
        "description": (
            "Two containers on a single internal network: an nginx server presenting a static "
            "site, and a lightweight attacker container with a shell. Nothing is exposed to the "
            "host — practise directory discovery and header analysis entirely inside the lab.\n\n"
            "Suggested exercises: enumerate paths, read response headers, identify the server "
            "banner, and map the site structure."
        ),
        "category": "web",
        "difficulty": "beginner",
        "icon": "globe",
        "estimated_memory_mb": 320,
        "estimated_duration_minutes": 45,
        "spec": {
            "name": "Web reconnaissance basics",
            "description": "Static web target and an attacker box on an isolated network.",
            "objective": (
                "Enumerate the target web server without any external network access. "
                "Identify the server software, discover reachable paths, and record findings."
            ),
            "category": "web",
            "difficulty": "beginner",
            "memory_limit_mb": 512,
            "auto_sleep_minutes": 60,
            "tags": ["web", "recon", "beginner"],
            "services": [
                {
                    "name": "target-web",
                    "description": "nginx serving a small static site.",
                    "image": "nginx:1.27-alpine",
                    "networks": ["labnet"],
                    "memory_limit_mb": 128,
                    "position": 0,
                    "healthcheck": {
                        "test": ["CMD", "wget", "-q", "--spider", "http://localhost/"],
                        "interval_seconds": 30,
                        "timeout_seconds": 5,
                        "retries": 3,
                        "start_period_seconds": 5,
                    },
                },
                {
                    "name": "attacker",
                    "description": "Alpine shell with basic networking tools.",
                    "image": "alpine:3.20",
                    "command": "sleep infinity",
                    "networks": ["labnet"],
                    "memory_limit_mb": 128,
                    "position": 1,
                    "is_entrypoint": True,
                },
            ],
        },
    },
    {
        "slug": "network-segmentation",
        "name": "Network segmentation drill",
        "summary": "Three hosts across two isolated networks — practise pivoting and segmentation.",
        "description": (
            "A DMZ network and an internal network, joined by a dual-homed pivot host. The "
            "internal service is unreachable from the DMZ attacker until the pivot is used.\n\n"
            "This is the canonical shape for teaching why flat networks are dangerous: the "
            "same containers become trivially reachable if you move them onto one network."
        ),
        "category": "network",
        "difficulty": "intermediate",
        "icon": "network",
        "estimated_memory_mb": 448,
        "estimated_duration_minutes": 90,
        "spec": {
            "name": "Network segmentation drill",
            "description": "Two isolated networks joined by a dual-homed pivot host.",
            "objective": (
                "Reach the internal service from the DMZ attacker. Document which network "
                "boundary blocked direct access and how the pivot changed that."
            ),
            "category": "network",
            "difficulty": "intermediate",
            "memory_limit_mb": 768,
            "auto_sleep_minutes": 90,
            "tags": ["network", "pivoting", "segmentation"],
            "services": [
                {
                    "name": "dmz-attacker",
                    "description": "Attacker foothold in the DMZ.",
                    "image": "alpine:3.20",
                    "command": "sleep infinity",
                    "networks": ["dmz"],
                    "memory_limit_mb": 128,
                    "position": 0,
                    "is_entrypoint": True,
                },
                {
                    "name": "pivot",
                    "description": "Dual-homed host bridging the DMZ and the internal network.",
                    "image": "alpine:3.20",
                    "command": "sleep infinity",
                    "networks": ["dmz", "internal"],
                    "memory_limit_mb": 128,
                    "position": 1,
                    "capabilities": {
                        "add": ["NET_ADMIN", "NET_RAW"],
                        "drop": ["ALL"],
                        "privileged": False,
                    },
                },
                {
                    "name": "internal-service",
                    "description": "The protected service; not reachable from the DMZ.",
                    "image": "nginx:1.27-alpine",
                    "networks": ["internal"],
                    "memory_limit_mb": 128,
                    "position": 2,
                },
            ],
        },
    },
    {
        "slug": "log-analysis-blue-team",
        "name": "Log analysis (blue team)",
        "summary": "A log-producing service and an analysis box — practise detection, not exploitation.",
        "description": (
            "A defensive lab. An nginx container generates access logs while an analysis "
            "container provides the tooling to work through them.\n\n"
            "Suggested exercises: identify scanning patterns by user agent and request rate, "
            "build a timeline, and write up indicators."
        ),
        "category": "blue_team",
        "difficulty": "beginner",
        "icon": "shield-check",
        "estimated_memory_mb": 320,
        "estimated_duration_minutes": 60,
        "spec": {
            "name": "Log analysis (blue team)",
            "description": "Generate and analyse web server logs.",
            "objective": (
                "Identify anomalous request patterns in the access log and produce a short "
                "written timeline of what an attacker appeared to attempt."
            ),
            "category": "blue_team",
            "difficulty": "beginner",
            "memory_limit_mb": 512,
            "auto_sleep_minutes": 60,
            "tags": ["blue-team", "logs", "detection"],
            "services": [
                {
                    "name": "web",
                    "description": "Log-producing web server.",
                    "image": "nginx:1.27-alpine",
                    "networks": ["labnet"],
                    "memory_limit_mb": 128,
                    "volumes": [
                        {
                            "source": "weblogs",
                            "target": "/var/log/nginx",
                            "type": "volume",
                            "mode": "rw",
                        }
                    ],
                    "position": 0,
                },
                {
                    "name": "analyst",
                    "description": "Analysis workstation with the log volume mounted read-only.",
                    "image": "alpine:3.20",
                    "command": "sleep infinity",
                    "networks": ["labnet"],
                    "memory_limit_mb": 192,
                    "volumes": [
                        {"source": "weblogs", "target": "/logs", "type": "volume", "mode": "ro"}
                    ],
                    "position": 1,
                    "is_entrypoint": True,
                },
            ],
        },
    },
    {
        "slug": "database-hardening",
        "name": "Database hardening",
        "summary": "A PostgreSQL instance on an internal network — audit and harden it.",
        "description": (
            "A database with a deliberately permissive starting configuration, plus a client "
            "container. The database is on an internal network with no host port published, so "
            "the exercise stays contained.\n\n"
            "Suggested exercises: enumerate roles and privileges, identify over-granted "
            "permissions, and produce a hardening checklist."
        ),
        "category": "blue_team",
        "difficulty": "intermediate",
        "icon": "database",
        "estimated_memory_mb": 512,
        "estimated_duration_minutes": 75,
        "spec": {
            "name": "Database hardening",
            "description": "Audit and harden a PostgreSQL instance.",
            "objective": (
                "Enumerate roles, privileges and configuration. Produce a prioritised list of "
                "hardening changes with the rationale for each."
            ),
            "category": "blue_team",
            "difficulty": "intermediate",
            "memory_limit_mb": 768,
            "auto_sleep_minutes": 60,
            "tags": ["database", "hardening", "postgres"],
            "services": [
                {
                    "name": "db",
                    "description": "PostgreSQL target. No host port is published.",
                    "image": "postgres:16-alpine",
                    "networks": ["labnet"],
                    "memory_limit_mb": 384,
                    "environment": {
                        "POSTGRES_PASSWORD": "labpassword",
                        "POSTGRES_USER": "labadmin",
                        "POSTGRES_DB": "labdb",
                    },
                    "position": 0,
                    "healthcheck": {
                        "test": ["CMD-SHELL", "pg_isready -U labadmin"],
                        "interval_seconds": 15,
                        "timeout_seconds": 5,
                        "retries": 5,
                        "start_period_seconds": 15,
                    },
                },
                {
                    "name": "client",
                    "description": "psql client for auditing the database.",
                    "image": "postgres:16-alpine",
                    "command": "sleep infinity",
                    "networks": ["labnet"],
                    "memory_limit_mb": 128,
                    "environment": {"PGPASSWORD": "labpassword"},
                    "position": 1,
                    "is_entrypoint": True,
                },
            ],
        },
    },
    {
        "slug": "isolated-malware-sandbox",
        "name": "Isolated analysis sandbox",
        "summary": "A single fully-isolated container for static analysis of untrusted files.",
        "description": (
            "One container on an internal network with **all** Linux capabilities dropped and "
            "no route out. Intended for *static* inspection of untrusted files — hashing, "
            "strings, structure — not for detonating live samples.\n\n"
            "**Read this before using it for anything real:** container isolation is not a "
            "security boundary against a determined sample. CyberForge removes network egress "
            "and drops capabilities, which raises the bar considerably, but a kernel exploit "
            "would still escape. Use a hardware-isolated VM for live detonation."
        ),
        "category": "malware",
        "difficulty": "advanced",
        "icon": "biohazard",
        "estimated_memory_mb": 512,
        "estimated_duration_minutes": 120,
        "spec": {
            "name": "Isolated analysis sandbox",
            "description": "Fully isolated container for static analysis of untrusted files.",
            "objective": (
                "Perform static analysis on a supplied sample: compute hashes, extract strings "
                "and identify file structure. Do not execute the sample."
            ),
            "category": "malware",
            "difficulty": "advanced",
            "memory_limit_mb": 512,
            "cpu_limit": 1.0,
            "auto_sleep_minutes": 30,
            "tags": ["malware", "static-analysis", "isolated"],
            "services": [
                {
                    "name": "sandbox",
                    "description": "Isolated workstation. No network egress, all capabilities dropped.",
                    "image": "alpine:3.20",
                    "command": "sleep infinity",
                    "networks": ["isolated"],
                    "memory_limit_mb": 512,
                    "cpu_limit": 1.0,
                    "restart_policy": "no",
                    "capabilities": {"add": [], "drop": ["ALL"], "privileged": False},
                    "volumes": [
                        {"source": "samples", "target": "/samples", "type": "volume", "mode": "ro"}
                    ],
                    "position": 0,
                    "is_entrypoint": True,
                }
            ],
        },
    },
    {
        "slug": "ctf-jeopardy-starter",
        "name": "CTF jeopardy starter",
        "summary": "A challenge server and a player box — a base for building CTF challenges.",
        "description": (
            "A minimal two-container scaffold for authoring jeopardy-style challenges.\n\n"
            "The challenge serves a placeholder page on port 8080; replace it with your own "
            "image. The player box is your foothold — open a terminal on it and reach the "
            "challenge at `http://challenge:8080` over `ctfnet`.\n\n"
            "`ctfnet` is isolated, so nothing is reachable from the host until you say so. To "
            "expose the challenge in a browser: add a host port to the challenge service, then "
            "declare the network routed under Networking (`internal: false`). Starting will be "
            "refused until you do both — a published port on an isolated network is silently "
            "dropped by Docker, so the platform stops rather than hand you a lab that looks "
            "fine and does nothing."
        ),
        "category": "general",
        "difficulty": "intermediate",
        "icon": "flag",
        "estimated_memory_mb": 320,
        "estimated_duration_minutes": 60,
        "spec": {
            "name": "CTF jeopardy starter",
            "description": "Scaffold for authoring CTF challenges.",
            "category": "general",
            "difficulty": "intermediate",
            "memory_limit_mb": 512,
            "auto_sleep_minutes": 120,
            "tags": ["ctf", "starter"],
            # Declared rather than left implicit: an undeclared network is
            # isolated anyway, but it does not appear in the Networking panel,
            # so the one setting an author needs to change to expose a challenge
            # is invisible until they add it by hand.
            "networks_spec": [
                {
                    "name": "ctfnet",
                    "internal": True,
                    "description": "Challenge network. Set internal: false to publish ports.",
                }
            ],
            "services": [
                {
                    "name": "challenge",
                    "description": "Serves a placeholder on :8080. Replace with your image.",
                    # Not nginx. Services run with `cap_drop: ALL`, and the stock
                    # nginx entrypoint chowns its cache directory — so it needs
                    # CAP_CHOWN and crash-loops without it. A starter template
                    # must run under the platform's own defaults, otherwise the
                    # first thing a new author sees is a broken container.
                    # busybox httpd needs no capabilities and binds an
                    # unprivileged port.
                    "image": "busybox:1.37",
                    "command": (
                        "sh -c \"mkdir -p /www && echo '<h1>Your challenge goes here</h1>' "
                        '> /www/index.html && httpd -f -p 8080 -h /www"'
                    ),
                    "networks": ["ctfnet"],
                    "memory_limit_mb": 192,
                    "position": 0,
                },
                {
                    "name": "player",
                    "description": "Player workstation.",
                    "image": "alpine:3.20",
                    "command": "sleep infinity",
                    "networks": ["ctfnet"],
                    "memory_limit_mb": 128,
                    "position": 1,
                    "is_entrypoint": True,
                },
            ],
        },
    },
]
