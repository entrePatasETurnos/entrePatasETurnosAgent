"""Faked HTTP transport shared by the adapter contract tests. No real network is used."""

from __future__ import annotations

from collections.abc import Callable

import httpx2 as httpx

Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    """Replays a scripted sequence of responses/exceptions and records each request."""

    def __init__(self, *outcomes: int | Exception) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        body = {"data": [], "object": "list", "has_more": False, "first_id": None, "last_id": None}
        if outcome >= 400:
            body = {"error": {"type": "error", "message": f"status {outcome}"}}
        return httpx.Response(outcome, json=body, request=request)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))
