"""Local lab chat page: http://localhost:3000. Standard library only, never deployed.

It exists so you never copy a token by hand. The page gets a Google ID token from Google's own
button; this server swaps it with the real API for a session, exactly as the site does:

    POST /session/google    sign in with the Google ID token
    POST /session/refresh   a new access token (they last about 15 minutes)
    POST /session/end       sign out

The long-lived refresh token stays in an httpOnly cookie, out of reach of page JavaScript. The page
only gets the short-lived access token, keeps it in memory, and sends it to the agent.
Nothing is stored or logged here.

Use the address http://localhost:3000 exactly: Google and the agent both check it.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BIND = os.environ.get("WEB_BIND", "127.0.0.1")
PORT = int(os.environ.get("WEB_PORT", "3000"))
API = os.environ.get("API_BASE_URL", "https://api.entrepataseturnos.com").rstrip("/")
AGENT_WS = os.environ.get("AGENT_WS_URL", "ws://localhost:8000/api/chat")
# The site's Google client ID. Public by design: every visitor's browser receives it.
GOOGLE_CLIENT_ID = os.environ.get(
    "GOOGLE_CLIENT_ID",
    "821727991258-lecblo0h0o752t8rgco9ajfd2qiovht5.apps.googleusercontent.com",
)

HOST = f"localhost:{PORT}"
ORIGIN = f"http://{HOST}"
COOKIE = "lab_session"  # "<session id>.<refresh token>"
COOKIE_SECONDS = 30 * 24 * 3600
MAX_BODY = 16 * 1024
SESSION_VALUE = re.compile(r"(\d{1,20})\.([A-Za-z0-9_.~+/=-]{1,2048})")

STATIC = Path(__file__).parent / "static"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
AGENT_ORIGIN = "/".join(AGENT_WS.split("/")[:3])
GSI = "https://accounts.google.com/gsi"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        f"default-src 'none'; script-src 'self' {GSI}/client; "
        f"style-src 'self' 'unsafe-inline' {GSI}/style; frame-src {GSI}/; "
        f"connect-src 'self' {AGENT_ORIGIN} {GSI}/; img-src 'self' data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    # Both required by Google's sign-in popup on http://localhost.
    "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
    "Referrer-Policy": "no-referrer-when-downgrade",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


class ApiFailure(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def call_api(method: str, path: str, body: Any = None, token: str | None = None) -> dict[str, Any]:
    headers = {"Accept": "application/json", "User-Agent": "agent-lab"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(API + path, data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
            raw = response.read()
        return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            code = str(json.loads(exc.read())["error"])
        except (ValueError, KeyError, TypeError):
            code = "api_error"
        raise ApiFailure(exc.code, code) from None
    except (OSError, ValueError):
        raise ApiFailure(502, "api_unreachable") from None


class Handler(BaseHTTPRequestHandler):
    server_version = "agent-lab"
    sys_version = ""

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if not self._host_ok():
            self._json(403, {"error": f"open {ORIGIN}"})
        elif path == "/config":
            self._json(200, {"googleClientId": GOOGLE_CLIENT_ID, "agentUrl": AGENT_WS})
        elif path in FILES:
            name, kind = FILES[path]
            self._reply(200, (STATIC / name).read_bytes(), kind)
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        # Only this page may use the session: other sites (and DNS rebinding) are refused.
        if not self._host_ok() or self.headers.get("Origin") != ORIGIN:
            self._json(403, {"error": "forbidden"})
            return
        routes = {
            "/session/google": self._sign_in,
            "/session/refresh": self._refresh,
            "/session/end": self._sign_out,
        }
        route = routes.get(self.path)
        if route is None:
            self._json(404, {"error": "not_found"})
            return
        try:
            route(self._body())
        except ApiFailure as exc:
            # 401 on refresh: the session is over, forget it. Any other failure keeps it.
            self._json(exc.status, {"error": exc.code}, clear=exc.status == 401)

    # --- session routes --------------------------------------------------------------------

    def _sign_in(self, body: dict[str, Any]) -> None:
        id_token = body.get("idToken")
        if not isinstance(id_token, str) or not id_token:
            raise ApiFailure(400, "invalid_request")
        self._session(
            call_api(
                "POST",
                "/v1/auth/sessions/google",
                {"idToken": id_token, "deviceName": "Agent lab"},
            )
        )

    def _refresh(self, _body: dict[str, Any]) -> None:
        saved = self._saved_session()
        if saved is None:
            raise ApiFailure(401, "signed_out")
        session_id, refresh_token = saved
        self._session(
            call_api(
                "POST",
                f"/v1/auth/sessions/{session_id}/refresh",
                {"refreshToken": refresh_token},
            )
        )

    def _sign_out(self, body: dict[str, Any]) -> None:
        saved = self._saved_session()
        token = body.get("accessToken")
        revoked = saved is None
        if saved is not None and isinstance(token, str) and token.isascii() and token.isprintable():
            try:
                call_api("DELETE", f"/v1/auth/sessions/{saved[0]}", token=token)
                revoked = True
            except ApiFailure:
                pass  # still forget it here; the page says the API was not told
        self._json(200, {"revoked": revoked}, clear=True)

    def _session(self, session: dict[str, Any]) -> None:
        """Refresh token to the cookie, access token to the page."""
        value = f"{session.get('sessionId')}.{session.get('refreshToken')}"
        if not SESSION_VALUE.fullmatch(value) or "accessToken" not in session:
            raise ApiFailure(502, "api_error")
        self._json(
            200,
            {
                "accessToken": session["accessToken"],
                "expiresIn": session.get("expiresIn", 900),
                "userName": session.get("userName") or "",
            },
            cookie=value,
        )

    # --- plumbing --------------------------------------------------------------------------

    def _host_ok(self) -> bool:
        return self.headers.get("Host") == HOST

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= MAX_BODY:
                raise ValueError
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise ApiFailure(400, "invalid_request") from None
        if not isinstance(data, dict):
            raise ApiFailure(400, "invalid_request")
        return data

    def _saved_session(self) -> tuple[str, str] | None:
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return None
        match = SESSION_VALUE.fullmatch(morsel.value) if morsel else None
        return (match[1], match[2]) if match else None

    def _json(
        self, status: int, data: dict[str, Any], *, cookie: str | None = None, clear: bool = False
    ) -> None:
        headers = {}
        if cookie is not None or clear:
            # No "Secure": this is plain http on localhost.
            headers["Set-Cookie"] = (
                f"{COOKIE}={'' if clear else cookie}; Max-Age={0 if clear else COOKIE_SECONDS}; "
                "Path=/session; HttpOnly; SameSite=Strict"
            )
        self._reply(status, json.dumps(data).encode(), "application/json", headers)

    def _reply(
        self, status: int, body: bytes, kind: str, headers: dict[str, str] | None = None
    ) -> None:
        self.send_response(status)
        for name, value in {**SECURITY_HEADERS, **(headers or {})}.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print(f"Agent lab: {ORIGIN}")
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
