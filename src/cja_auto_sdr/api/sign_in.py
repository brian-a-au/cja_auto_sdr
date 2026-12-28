"""The sign-in step of the live test: one token request to Adobe's sign-in service.

``cjapy`` raises a plain exception with no status code when sign-in fails, so
the live test makes its own request here to say why sign-in failed. The result
uses the codes of the Adobe credentials standard, version 1. No value of the
credential or of the token goes into a message.

The request goes through ``requests``, as the one of ``cjapy`` does, so it uses
the same proxy variables and the same certificate settings. A sign-in that
works for ``cjapy`` therefore works here.

This module imports only the standard library, ``requests``,
``core.constants`` and ``core.credential_notices``, so it joins no import cycle.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import requests

from cja_auto_sdr.core.constants import HIDDEN_VALUE_DISPLAY
from cja_auto_sdr.core.credential_notices import mask_client_id

__all__ = [
    "IMS_SIGN_IN_URL",
    "NO_PRODUCT_ACCESS_MESSAGE",
    "SignInResult",
    "adobe_text",
    "post_token_request",
    "request_token",
]

IMS_SIGN_IN_URL = "https://ims-na1.adobelogin.com/ims/token/v3"
# Seconds to wait for a connection, and then for the answer.
_CONNECT_TIMEOUT = 10.0
_READ_TIMEOUT = 60.0
MESSAGE_LIMIT = 200

_DEVELOPER_CONSOLE = "the credential in the Adobe Developer Console"
_MESSAGES: dict[str, str] = {
    "bad_client_id": f"Adobe does not know the client ID. Copy the client ID again from {_DEVELOPER_CONSOLE}.",
    "bad_secret": (
        "Adobe knows the client ID and rejected the secret. Copy the client secret again from "
        f"{_DEVELOPER_CONSOLE}. A secret that was replaced no longer works."
    ),
    "scopes_rejected": (
        f"Adobe rejected one or more scopes. Copy the scopes exactly as they are shown for {_DEVELOPER_CONSOLE}."
    ),
    "unreachable": (
        "The tool could not reach Adobe's sign-in service, or the answer did not come from Adobe. "
        "Check the network, the proxy and Adobe's status page, then try again."
    ),
}

# Rule L2.6 of the standard: the one "no access" message for a CJA tool.
NO_PRODUCT_ACCESS_MESSAGE = (
    "Sign-in worked, but the credential cannot reach Customer Journey Analytics. In the Adobe Developer "
    "Console, add the Customer Journey Analytics API and the Adobe Experience Platform API to the credential. "
    "In the Adobe Admin Console, add its technical account to a CJA product profile."
)


@dataclass(frozen=True)
class SignInResult:
    """The result of the sign-in step. ``code`` and ``message`` are None when ``ok`` is True."""

    ok: bool
    code: str | None = None
    message: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "code": self.code, "message": self.message}


def post_token_request(fields: Mapping[str, str]) -> tuple[int, Any]:
    """Send the token request. Returns the HTTP status and the parsed JSON body, or None.

    This is the only function here that uses the network. Tests replace it.
    """
    response = requests.post(
        IMS_SIGN_IN_URL,
        data=dict(fields),
        headers={"Accept": "application/json"},
        timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT),
    )
    try:
        body = response.json()
    except ValueError:
        body = None
    return response.status_code, body


def adobe_text(text: str, client_id: str, client_credential: str) -> str:
    """Return a text from Adobe with no secret and no full client ID, cut to the limit.

    The secret is removed first, so no part of it is left at the cut.
    """
    if client_credential:
        text = text.replace(client_credential, HIDDEN_VALUE_DISPLAY)
    if client_id:
        text = text.replace(client_id, mask_client_id(client_id))
    # cja-rule: allow CJA012 the credentials standard sets this limit for all tools
    return text[:MESSAGE_LIMIT]


def _status_may_pass(status: int) -> bool:
    """HTTP 429 and the 5xx statuses can come from Adobe while the credential is right."""
    return status == 429 or status >= 500


def _sign_in_failed_message(answer: Mapping[str, Any], status: int, client_id: str, client_credential: str) -> str:
    """Return the message of ``sign_in_failed``: the HTTP status, a hint, and Adobe's own text.

    Only Adobe's own text is cut to the limit. The words of the tool around it do not count.
    """
    message = f"Adobe's sign-in service answered HTTP {status}."
    if _status_may_pass(status):
        message += " The cause can be at Adobe, and the credential may be right. Wait a few minutes and try again."
    words = answer.get("error_description") or answer.get("error") or answer.get("message") or ""
    text = adobe_text(str(words), client_id, client_credential)
    if text:
        message += f" Adobe's message: {text}"
    return message


def request_token(credentials: Mapping[str, Any]) -> SignInResult:
    """Ask Adobe's sign-in service for a token and say how it went.

    The request is the one ``cjapy`` makes: a ``client_credentials`` grant with
    the client ID, the secret and the scopes. *credentials* holds the values as
    ``cjapy`` gets them, e.g. from ``api.client._build_cjapy_config_kwargs``.
    """
    client_id = str(credentials.get("client_id") or "")
    client_credential = str(credentials.get("secret") or "")
    scopes = str(credentials.get("scopes") or "")
    fields = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_credential,
        "scope": scopes,
    }
    try:
        status, body = post_token_request(fields)
    except (requests.RequestException, OSError):
        return SignInResult(False, "unreachable", _MESSAGES["unreachable"])

    answer = body if isinstance(body, dict) else {}
    granted = answer.get("access_token")
    if status == 200 and isinstance(granted, str) and granted:
        return SignInResult(True)
    if status == 200:
        # Adobe's sign-in service answers 200 only with a token. Another answer with 200
        # comes from something between, e.g. a proxy or the sign-in page of a network.
        return SignInResult(False, "unreachable", _MESSAGES["unreachable"])

    error = str(answer.get("error") or "")
    description = str(answer.get("error_description") or "")
    if _status_may_pass(status):
        # HTTP 429 or a 5xx says nothing about the credential, whatever the body holds.
        return SignInResult(
            False,
            "sign_in_failed",
            _sign_in_failed_message(answer, status, client_id, client_credential),
        )
    if error == "invalid_client" and "secret" in description:
        return SignInResult(False, "bad_secret", _MESSAGES["bad_secret"])
    if error == "invalid_client":
        return SignInResult(False, "bad_client_id", _MESSAGES["bad_client_id"])
    if error == "invalid_scope":
        return SignInResult(False, "scopes_rejected", _MESSAGES["scopes_rejected"])
    return SignInResult(
        False,
        "sign_in_failed",
        _sign_in_failed_message(answer, status, client_id, client_credential),
    )
