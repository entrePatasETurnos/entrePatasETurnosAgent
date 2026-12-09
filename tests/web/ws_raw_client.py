"""A minimal blocking WebSocket client over a real socket (wsproto), for tests against uvicorn.

It answers pings unless told not to (``answer_pings=False`` simulates a vanished client).
"""

from __future__ import annotations

import json
import socket
import time
from typing import Any

from wsproto import ConnectionType, WSConnection
from wsproto.events import (
    AcceptConnection,
    BytesMessage,
    CloseConnection,
    Ping,
    RejectConnection,
    RejectData,
    Request,
    TextMessage,
)


class Rejected(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f"handshake rejected with {status}")
        self.status = status


class Closed(Exception):
    def __init__(self, code: int, reason: str | None) -> None:
        super().__init__(f"closed {code} {reason}")
        self.code = code
        self.reason = reason


class RawWs:
    def __init__(
        self,
        port: int,
        *,
        origin: str | None = "https://www.entrepataseturnos.com",
        path: str = "/api/chat",
        answer_pings: bool = True,
        timeout: float = 10.0,
    ) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.ws = WSConnection(ConnectionType.CLIENT)
        self.answer_pings = answer_pings
        self.pings = 0
        self._pending: list[Any] = []
        self._text: list[str] = []
        self._closed: Closed | None = None  # raised once the messages before it are read
        headers = [(b"origin", origin.encode())] if origin else []
        request = Request(host="127.0.0.1", target=path, extra_headers=headers)
        self.sock.sendall(self.ws.send(request))
        while True:
            for event in self._events():
                if isinstance(event, AcceptConnection):
                    return
                if isinstance(event, RejectConnection):
                    raise Rejected(event.status_code)
                if isinstance(event, RejectData):
                    continue

    def _events(self) -> list[Any]:
        if self._pending:
            out, self._pending = self._pending, []
            return out
        data = self.sock.recv(65536)
        self.ws.receive_data(data or None)
        return list(self.ws.events())

    def send_json(self, frame: dict[str, Any]) -> None:
        self.send_text(json.dumps(frame, ensure_ascii=False))

    def send_text(self, text: str) -> None:
        self.sock.sendall(self.ws.send(TextMessage(data=text)))

    def recv(self, timeout: float = 10.0) -> dict[str, Any]:
        """The next JSON event; raises ``Closed`` if the server closes instead."""
        deadline = time.monotonic() + timeout
        while True:
            if self._text:
                event: dict[str, Any] = json.loads(self._text.pop(0))
                return event
            if self._closed is not None:
                raise self._closed
            self.sock.settimeout(max(deadline - time.monotonic(), 0.01))
            for event in self._events():
                if isinstance(event, TextMessage):
                    self._text.append(event.data)
                elif isinstance(event, Ping):
                    self.pings += 1
                    if self.answer_pings:
                        self.sock.sendall(self.ws.send(event.response()))
                elif isinstance(event, CloseConnection):
                    try:
                        self.sock.sendall(self.ws.send(event.response()))
                    except Exception:  # noqa: S110 - best effort
                        pass
                    # A close can arrive in the same read as the last messages: deliver those first.
                    self._closed = Closed(event.code, event.reason)
                    break
                elif isinstance(event, BytesMessage):
                    raise AssertionError("the agent never sends binary frames")

    def expect_close(self, timeout: float = 10.0) -> tuple[int, list[dict[str, Any]]]:
        seen: list[dict[str, Any]] = []
        try:
            while True:
                seen.append(self.recv(timeout))
        except Closed as closed:
            return closed.code, seen

    def close(self) -> None:
        try:
            self.sock.sendall(self.ws.send(CloseConnection(code=1000)))
        except Exception:  # noqa: S110 - best effort
            pass
        self.sock.close()
