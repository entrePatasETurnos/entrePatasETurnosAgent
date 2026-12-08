"""Shared test helpers: RSA keys, signed tokens and a complete, valid agent environment.

Everything here is a decoy generated at test time; no real key, token or URL is used.
"""

from __future__ import annotations

import time
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from entrepataseturnos_agent.config import Settings

ISSUER = "https://entrepataseturnos.test"
DECOY_OPENAI = "sk-decoy-openai-000000000000"  # noqa: S105 - decoy test value
MODEL = "decoy-model-1"


@cache
def rsa_key(bits: int = 2048, slot: int = 0) -> rsa.RSAPrivateKey:
    """A private key, generated once per (bits, slot) per test session."""
    del slot  # distinguishes otherwise identical cache entries
    return rsa.generate_private_key(public_exponent=65537, key_size=bits)


def public_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def sign(
    key: rsa.RSAPrivateKey | None = None,
    *,
    sub: str | None = "42",
    iss: str | None = ISSUER,
    exp_in: float | None = 900,
    algorithm: str = "RS256",
    **extra: Any,
) -> str:
    """An API-style access token (claims as issued by the API's AccessTokenIssuer)."""
    now = int(time.time())
    claims: dict[str, Any] = {"jti": f"test-{now}", "iat": now, **extra}
    if sub is not None:
        claims["sub"] = sub
    if iss is not None:
        claims["iss"] = iss
    if exp_in is not None:
        claims["exp"] = now + int(exp_in)
    return jwt.encode(claims, key or rsa_key(), algorithm=algorithm)


def write_files(tmp_path: Path) -> tuple[Path, Path]:
    """Write the public key and an MCP token file; return their paths."""
    key_file = tmp_path / "jwt-public.pem"
    key_file.write_bytes(public_pem(rsa_key()))
    token_file = tmp_path / "mcp-token"
    token_file.write_text("decoy-mcp-token\n")
    return key_file, token_file


def agent_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    """Environment variables for a fully configured agent."""
    key_file, token_file = write_files(tmp_path)
    env = {
        "OPENAI_API_KEY": DECOY_OPENAI,
        "LLM_MODEL": MODEL,
        "AUTH_JWT_PUBLIC_KEY_FILE": str(key_file),
        "AUTH_JWT_ISSUER": ISSUER,
        "MCP_URL": "http://127.0.0.1:9/mcp",
        "MCP_TOKEN_FILE": str(token_file),
    }
    env.update(overrides)
    return env


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """A validated Settings object (bypasses the process environment)."""
    values: dict[str, Any] = dict(agent_env(tmp_path))
    values.update(overrides)
    return Settings.model_validate(values)


if TYPE_CHECKING:
    from entrepataseturnos_agent.web.auth import CallerIdentity


def caller(sub: str = "42") -> CallerIdentity:
    """A verified CallerIdentity for ``sub``, with a real signed token."""
    from entrepataseturnos_agent.web.auth import JwtVerifier

    verifier = JwtVerifier(rsa_key().public_key(), ISSUER)
    return verifier.verify(sign(sub=sub))
