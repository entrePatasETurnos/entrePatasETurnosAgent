"""Fixtures for driving the Starlette app in-process (httpx2 ASGI transport, no sockets)."""

from __future__ import annotations

import io

import httpx2 as httpx
import pytest
from starlette.types import ASGIApp

from entrepataseturnos_agent.log import configure_logging
from entrepataseturnos_agent.web.auth import JwtVerifier
from tests.support import ISSUER, rsa_key


@pytest.fixture
def logs() -> io.StringIO:
    buf = io.StringIO()
    configure_logging("DEBUG", stream=buf)
    return buf


@pytest.fixture
def verifier() -> JwtVerifier:
    return JwtVerifier(rsa_key().public_key(), ISSUER)


def client_for(app: ASGIApp) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent")
