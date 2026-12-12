"""Acme Staff Portal: a deliberately vulnerable web app for the "web-basic" lab machine.

The login builds its SQL query by pasting the username and password into the text, so a
classic SQL injection logs in as the admin. The admin page shows the lab's flag, which Pragmo
(or CyberForge) passes in as the LAB_FLAG environment variable, made for each learner.

Standard library only (no pip), so the image builds without downloads. For training on your own
machine only: never expose this app to a network.
"""
import html
import os
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

FLAG = os.environ.get("LAB_FLAG", "FLAG{set-LAB_FLAG}")
DB = sqlite3.connect(":memory:", check_same_thread=False)
DB.executescript(
    """
    CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password TEXT, role TEXT);
    INSERT INTO users (username, password, role) VALUES
      ('admin', '%s', 'admin'),
      ('jdoe', 'Summer2024!', 'staff'),
      ('asmith', 'Welcome1', 'staff');
    """ % secrets.token_hex(16)
)
SESSIONS: dict[str, tuple[str, str]] = {}

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Acme Staff Portal</title>
<style>body{{font:15px system-ui;margin:40px auto;max-width:560px;color:#1d2433}}
input{{display:block;margin:6px 0 12px;padding:8px;width:100%}}button{{padding:8px 16px}}
.err{{color:#b3261e}} code{{background:#eef1f6;padding:2px 6px}}</style></head>
<body><h1>Acme Staff Portal</h1>{body}</body></html>"""


def login_form(error: str = "") -> str:
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return PAGE.format(body=f"""{err}<form method="post" action="/login">
<label>Username<input name="username" autofocus></label>
<label>Password<input name="password" type="password"></label>
<button>Sign in</button></form>""")


class Handler(BaseHTTPRequestHandler):
    server_version = "AcmePortal/1.0"

    def log_message(self, fmt, *args):  # quiet: the lab's log is the learner's terminal
        pass

    def _send(self, code: int, body: str, headers: dict | None = None):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _session(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        sid = c["sid"].value if "sid" in c else ""
        return SESSIONS.get(sid)

    def do_GET(self):
        if self.path in ("/", "/login"):
            return self._send(200, login_form())
        if self.path == "/admin":
            who = self._session()
            if not who:
                return self._send(302, "", {"Location": "/login"})
            if who[1] != "admin":
                return self._send(403, PAGE.format(body=f"<p>Hello {html.escape(who[0])}. Staff accounts can't open the admin page.</p>"))
            return self._send(200, PAGE.format(body=f"<p>Welcome, administrator.</p><p>Flag: <code>{html.escape(FLAG)}</code></p>"))
        if self.path == "/health":
            return self._send(200, "ok")
        return self._send(404, PAGE.format(body="<p>Not found.</p>"))

    def do_POST(self):
        if self.path != "/login":
            return self._send(404, "")
        length = min(int(self.headers.get("Content-Length", "0") or 0), 4096)
        form = parse_qs(self.rfile.read(length).decode(errors="replace"))
        user = form.get("username", [""])[0]
        pw = form.get("password", [""])[0]
        # The vulnerability: user input pasted straight into SQL.
        query = f"SELECT username, role FROM users WHERE username = '{user}' AND password = '{pw}'"
        try:
            row = DB.execute(query).fetchone()
        except sqlite3.Error as e:
            return self._send(500, login_form(f"Database error: {e}"))
        if not row:
            return self._send(401, login_form("Wrong username or password."))
        sid = secrets.token_hex(16)
        SESSIONS[sid] = (row[0], row[1])
        return self._send(302, "", {"Location": "/admin", "Set-Cookie": f"sid={sid}; HttpOnly; Path=/"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
