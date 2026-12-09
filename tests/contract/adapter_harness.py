"""Faked HTTP transport shared by the adapter contract tests. No real network is used."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2 as httpx

Handler = Callable[[httpx.Request], httpx.Response]
MODEL = "decoy-model-1"
FIXTURES = Path(__file__).parent / "fixtures"

# One body that satisfies both SDKs' model objects (OpenAI Model, Anthropic ModelInfo).
MODEL_BODY = {
    "id": MODEL,
    "object": "model",
    "created": 0,
    "owned_by": "decoy",
    "type": "model",
    "display_name": "Decoy",
    "created_at": "2025-01-01T00:00:00Z",
}


def fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return data


def sse(name: str) -> str:
    return (FIXTURES / name).read_text()


@dataclass
class Stream:
    """A 200 ``text/event-stream`` reply. With ``fail_after``, the connection breaks after that
    many SSE events have been sent (a network error in the middle of a reply)."""

    body: str
    fail_after: int | None = None


class _Body(httpx.AsyncByteStream):
    def __init__(self, stream: Stream) -> None:
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        events = [e + "\n\n" for e in self._stream.body.split("\n\n") if e.strip()]
        for sent, event in enumerate(events):
            if self._stream.fail_after is not None and sent >= self._stream.fail_after:
                raise httpx.ReadError("connection reset")
            yield event.encode()


class Recorder:
    """Replays a scripted sequence of responses/exceptions and records each request.

    An outcome is a status code (the body is a model object, or an error body for >= 400),
    a ``dict`` (a 200 with that JSON body) or an exception raised by the transport.
    """

    def __init__(self, *outcomes: int | dict[str, Any] | Stream | Exception) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, Stream):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_Body(outcome),
                request=request,
            )
        if isinstance(outcome, dict):
            return httpx.Response(200, json=outcome, request=request)
        body: dict[str, Any] = MODEL_BODY
        if outcome >= 400:
            body = {"error": {"type": "error", "message": f"status {outcome}"}}
        return httpx.Response(outcome, json=body, request=request)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def async_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))

    def json_body(self, index: int = -1) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[index].content)
        return body
