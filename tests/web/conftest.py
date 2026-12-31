"""Shared helpers of the web tests."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from entrepataseturnos_agent.web.auth import JwtVerifier
from tests.support import ISSUER, rsa_key


@pytest.fixture
def verifier() -> JwtVerifier:
    return JwtVerifier(rsa_key().public_key(), ISSUER)


def events(buf: io.StringIO, name: str | None = None) -> list[dict[str, Any]]:
    out = [json.loads(line) for line in buf.getvalue().splitlines() if line]
    return [e for e in out if name is None or e["event"] == name]
