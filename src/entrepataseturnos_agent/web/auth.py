"""Authentication of chat requests (spec 003 FR-001–FR-005, research R3).

The API's access tokens are verified **locally**: RS256 only, signature by the configured public
key, ``iss`` equal to the configured issuer, ``exp`` at most 60 s in the past, a ``sub``. API
tokens carry no ``aud``; one that does is rejected (fail closed). Every failure is an
``AuthError`` with a coarse reason for the logs; clients always get the same ``401``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from jwt.exceptions import InvalidSubjectError
from pydantic import SecretStr

from entrepataseturnos_agent.log import pseudonym

LEEWAY_SECONDS = 60
MAX_TOKEN_CHARS = (
    8192  # also the MCP server's credential limit: any accepted token can be forwarded
)
MAX_SUBJECT_CHARS = 64

AuthReason = Literal[
    "malformed",
    "bad_signature",
    "expired",
    "wrong_issuer",
    "missing_claim",
    "algorithm",
    "audience",
    "invalid",
]


class AuthError(Exception):
    def __init__(self, reason: AuthReason) -> None:
        super().__init__(reason)
        self.reason: AuthReason = reason


@dataclass(frozen=True)
class CallerIdentity:
    """Who is asking. Never serialized; only ``pseudonym`` may reach logs."""

    subject: str = field(repr=False)
    access_token: SecretStr = field(repr=False)
    pseudonym: str
    expires_at: float


class JwtVerifier:
    def __init__(self, public_key: RSAPublicKey, issuer: str) -> None:
        self._key = public_key
        self._issuer = issuer

    def verify(self, token: str) -> CallerIdentity:
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=["RS256"],
                issuer=self._issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iss", "sub"]},
            )
        except jwt.ExpiredSignatureError:
            raise AuthError("expired") from None
        except jwt.InvalidAlgorithmError:
            raise AuthError("algorithm") from None
        except jwt.InvalidSignatureError:
            raise AuthError("bad_signature") from None
        except jwt.InvalidIssuerError:
            raise AuthError("wrong_issuer") from None
        except (jwt.MissingRequiredClaimError, InvalidSubjectError):
            raise AuthError("missing_claim") from None
        except jwt.InvalidAudienceError:
            raise AuthError("audience") from None
        except jwt.DecodeError:
            raise AuthError("malformed") from None
        except jwt.InvalidTokenError:
            raise AuthError("invalid") from None

        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or len(subject) > MAX_SUBJECT_CHARS:
            raise AuthError("missing_claim")
        return CallerIdentity(
            subject=subject,
            access_token=SecretStr(token),
            pseudonym=pseudonym(subject),
            expires_at=float(claims["exp"]),
        )
