# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""A deliberately small CTF challenge: find the flag.

The point is not the difficulty — it is that this is an ordinary program in an
ordinary image. Everything a real challenge needs is here: it listens on a port,
it serves content, and it holds a secret that is reachable only if the player
notices something.

The flag comes from an environment variable so the *same image* can be reused
across events with a different flag each time. Baking a flag into an image means
anyone who pulls the image has it.
"""

from __future__ import annotations

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FLAG = os.environ.get("CTF_FLAG", "CYBERFORGE{n0_fl4g_c0nf1gur3d}")
PORT = int(os.environ.get("PORT", "8080"))

INDEX = b"""<!doctype html>
<title>Acme Internal Portal</title>
<h1>Acme Internal Portal</h1>
<p>This portal is for staff use only.</p>
<p>If you are seeing this page, the service is running correctly.</p>

<!--
  TODO(ops): the /flag endpoint still trusts the X-Client header for auth.
  The admin console sends `X-Client: admin-console`. Fix before launch.
-->
"""


class Handler(BaseHTTPRequestHandler):
    # The default logger writes to stderr per request, which is noise in a lab.
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: bytes, content_type: str = "text/html") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 — the stdlib defines this name
        if self.path == "/":
            self._send(200, INDEX)
            return

        if self.path == "/flag":
            # The "vulnerability": authorisation decided by a client-controlled
            # header. Trivial once you read the page source, which is the lesson.
            if self.headers.get("X-Client") == "admin-console":
                self._send(200, f"{FLAG}\n".encode(), "text/plain")
            else:
                self._send(403, b"Forbidden: admin console only\n", "text/plain")
            return

        self._send(404, b"Not found\n", "text/plain")


if __name__ == "__main__":
    # 0.0.0.0, not 127.0.0.1: inside a container, binding to loopback means
    # nothing outside that container can ever reach it — including a published
    # port. This is the single most common reason a containerised service
    # "starts fine" and answers nothing.
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)  # noqa: S104
    print(f"listening on 0.0.0.0:{PORT}", flush=True)
    server.serve_forever()
