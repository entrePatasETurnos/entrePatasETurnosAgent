"""Bearer parsing and RS256 verification (spec 003 FR-001–FR-004, research R3)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest

from entrepataseturnos_agent.web.auth import AuthError, JwtVerifier, parse_bearer
from tests.support import ISSUER, public_pem, rsa_key, sign


@pytest.fixture
def verifier() -> JwtVerifier:
    return JwtVerifier(rsa_key().public_key(), ISSUER)


def reason(fn: object, *args: object) -> str:
    with pytest.raises(AuthError) as exc:
        fn(*args)  # type: ignore[operator]
    return exc.value.reason


# --- header parsing ----------------------------------------------------------------------------


def test_parse_bearer_accepts_one_well_formed_header() -> None:
    token = sign()
    assert parse_bearer([f"Bearer {token}"]) == token
    assert parse_bearer([f"bearer {token}"]) == token
    assert parse_bearer([f"BEARER {token}"]) == token


@pytest.mark.parametrize(
    "values,expected",
    [
        ([], "missing"),
        ([""], "malformed"),
        (["Basic dXNlcjpwYXNz"], "malformed"),
        (["Bearer"], "malformed"),
        (["Bearer "], "malformed"),
        (["Bearer  a.b.c"], "malformed"),
        (["Bearer a.b.c extra"], "malformed"),
        (["Bearer a.b"], "malformed"),
        (["Bearer a.b.c.d"], "malformed"),
        (["Bearer a.b+c.d"], "malformed"),
        (["Bearer a.b.c\n"], "malformed"),
        (["Bearer " + "a" * 8190 + ".b.c"], "malformed"),
        (["Bearer a.b.c", "Bearer a.b.c"], "malformed"),
    ],
    ids=[
        "no-header",
        "empty",
        "basic",
        "scheme-only",
        "empty-token",
        "two-spaces",
        "extra-part",
        "one-dot",
        "three-dots",
        "bad-charset",
        "newline",
        "too-long",
        "duplicate-header",
    ],
)
def test_parse_bearer_rejects(values: list[str], expected: str) -> None:
    assert reason(parse_bearer, values) == expected


# --- token verification ------------------------------------------------------------------------


def test_valid_token(verifier: JwtVerifier) -> None:
    token = sign(sub="42")
    identity = verifier.verify(token)
    assert identity.subject == "42"
    assert identity.access_token.get_secret_value() == token
    assert len(identity.pseudonym) == 16
    assert identity.expires_at > time.time()


def test_identity_never_renders_the_token(verifier: JwtVerifier) -> None:
    token = sign()
    identity = verifier.verify(token)
    for rendered in (repr(identity), str(identity)):
        assert token not in rendered
        assert token.split(".")[1] not in rendered


def test_signed_by_another_key(verifier: JwtVerifier) -> None:
    assert reason(verifier.verify, sign(rsa_key(slot=1))) == "bad_signature"


def test_wrong_issuer_by_one_character(verifier: JwtVerifier) -> None:
    assert reason(verifier.verify, sign(iss=ISSUER + "/")) == "wrong_issuer"
    assert reason(verifier.verify, sign(iss=ISSUER.upper())) == "wrong_issuer"


def test_expiry_leeway_is_sixty_seconds(verifier: JwtVerifier) -> None:
    assert reason(verifier.verify, sign(exp_in=-61)) == "expired"
    assert verifier.verify(sign(exp_in=-59)).subject == "42"


@pytest.mark.parametrize("missing", ["sub", "exp", "iss"])
def test_missing_required_claim(verifier: JwtVerifier, missing: str) -> None:
    token = {
        "sub": lambda: sign(sub=None),
        "exp": lambda: sign(exp_in=None),
        "iss": lambda: sign(iss=None),
    }[missing]()
    assert reason(verifier.verify, token) == "missing_claim"


def test_subject_longer_than_64_is_rejected(verifier: JwtVerifier) -> None:
    assert reason(verifier.verify, sign(sub="9" * 65)) == "missing_claim"
    assert reason(verifier.verify, sign(sub="")) == "missing_claim"


def test_token_with_audience_is_rejected(verifier: JwtVerifier) -> None:
    with pytest.raises(AuthError):
        verifier.verify(sign(aud="someone-else"))


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unsigned(alg: str, claims: dict[str, object]) -> tuple[str, str]:
    head = _b64(json.dumps({"alg": alg, "typ": "JWT"}).encode())
    body = _b64(json.dumps(claims).encode())
    return head, body


def test_alg_none_is_rejected(verifier: JwtVerifier) -> None:
    now = int(time.time())
    head, body = _unsigned("none", {"iss": ISSUER, "sub": "42", "exp": now + 600})
    assert reason(verifier.verify, f"{head}.{body}.") == "algorithm"


def test_hs256_signed_with_the_public_key_is_rejected(verifier: JwtVerifier) -> None:
    # The classic algorithm-confusion attack: HMAC keyed with the (public) RSA PEM.
    now = int(time.time())
    head, body = _unsigned("HS256", {"iss": ISSUER, "sub": "42", "exp": now + 600})
    mac = hmac.new(public_pem(rsa_key()), f"{head}.{body}".encode(), hashlib.sha256).digest()
    assert reason(verifier.verify, f"{head}.{body}.{_b64(mac)}") == "algorithm"


def test_rs512_is_rejected(verifier: JwtVerifier) -> None:
    token = sign(algorithm="RS512")
    assert reason(verifier.verify, token) == "algorithm"


def test_garbage_is_malformed(verifier: JwtVerifier) -> None:
    assert reason(verifier.verify, "aaaa.bbbb.cccc") == "malformed"


def test_api_style_token_round_trip(verifier: JwtVerifier) -> None:
    # Exactly the claims AccessTokenIssuer writes: iss, sub, jti, iat, exp.
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": "1234", "jti": "x", "iat": now, "exp": now + 900}
    token = jwt.encode(claims, rsa_key(), algorithm="RS256")
    assert verifier.verify(token).subject == "1234"
