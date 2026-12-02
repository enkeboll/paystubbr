from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Protocol

import pyotp

from app.core.crypto import EnvelopeVaultCrypto
from app.core.pubsub import event_broker


@dataclass(slots=True)
class SyncedDocumentPayload:
    filename: str
    pdf_bytes: bytes
    doc_kind_hint: str = "PAYSTUB"  # PAYSTUB | W2


@dataclass(slots=True)
class ConnectorSyncResult:
    documents: list[SyncedDocumentPayload] = field(default_factory=list)
    updated_storage_state: dict[str, Any] | None = None
    logs: list[str] = field(default_factory=list)


class HumanChallengeRequiredError(RuntimeError):
    """Raised when a portal presents SSO or a human verification gate that must not be automated."""


class PayrollConnector(Protocol):
    provider_key: str
    portal_login_url: str

    async def sync_documents(
        self,
        *,
        job_id: str,
        owner_user_id: str,
        credentials: dict[str, Any] | None,
        storage_state: dict[str, Any] | None,
    ) -> ConnectorSyncResult: ...


def create_connection_secrets(
    *,
    owner_user_id: str,
    connection_id: str,
    username: str | None,
    password: str | None,
    totp_secret: str | None = None,
    company_code: str | None = None,
    crypto: EnvelopeVaultCrypto | None = None,
) -> tuple[str, str | None]:
    vault_crypto = crypto or EnvelopeVaultCrypto()
    aad = f"conn:{owner_user_id}:{connection_id}"
    wrapped_dek = vault_crypto.generate_wrapped_dek(aad)
    if not username and not password and not totp_secret:
        return wrapped_dek, None

    clean_totp = (totp_secret or "").replace(" ", "").strip().upper() or None
    payload = {
        "username": (username or "").strip(),
        "password": password or "",
        "totp_secret": clean_totp,
        "company_code": (company_code or "").strip() or None,
    }
    enc_b64 = vault_crypto.encrypt_json_secret(wrapped_dek, aad, payload)
    return wrapped_dek, enc_b64


def decrypt_connection_credentials(
    *,
    owner_user_id: str,
    connection_id: str,
    wrapped_dek: str,
    encrypted_credentials_b64: str | None,
    crypto: EnvelopeVaultCrypto | None = None,
) -> dict[str, Any] | None:
    if not encrypted_credentials_b64:
        return None
    vault_crypto = crypto or EnvelopeVaultCrypto()
    aad = f"conn:{owner_user_id}:{connection_id}"
    return vault_crypto.decrypt_json_secret(wrapped_dek, aad, encrypted_credentials_b64)


def encrypt_browser_storage_state(
    *,
    owner_user_id: str,
    connection_id: str,
    wrapped_dek: str,
    state: dict[str, Any],
    crypto: EnvelopeVaultCrypto | None = None,
) -> str:
    vault_crypto = crypto or EnvelopeVaultCrypto()
    aad = f"conn:{owner_user_id}:{connection_id}"
    return vault_crypto.encrypt_json_secret(wrapped_dek, aad, state)


def decrypt_browser_storage_state(
    *,
    owner_user_id: str,
    connection_id: str,
    wrapped_dek: str,
    encrypted_state_b64: str | None,
    crypto: EnvelopeVaultCrypto | None = None,
) -> dict[str, Any] | None:
    if not encrypted_state_b64:
        return None
    vault_crypto = crypto or EnvelopeVaultCrypto()
    aad = f"conn:{owner_user_id}:{connection_id}"
    return vault_crypto.decrypt_json_secret(wrapped_dek, aad, encrypted_state_b64)


class _PortalTOTP(pyotp.TOTP):
    """Supports both modern 160-bit TOTP seeds and legacy 80-bit (16-char) portal seeds."""

    min_secret_length_bits = 80


def generate_totp_code_if_configured(credentials: dict[str, Any] | None) -> str | None:
    if not credentials:
        return None
    secret = credentials.get("totp_secret")
    if not secret:
        return None
    return _PortalTOTP(str(secret)).now()


async def request_and_wait_for_mfa_code(
    *,
    job_id: str,
    owner_user_id: str,
    prompt_hint: str,
    timeout_seconds: float = 180.0,
) -> str:
    """
    Notifies the account owner via PostgreSQL LISTEN/NOTIFY -> GraphQL WebSocket subscription
    that an interactive MFA code is needed, then awaits submission on `mfa:{job_id}`.
    """
    await event_broker.publish(
        f"user:{owner_user_id}",
        {
            "event": "SYNC_AWAITING_MFA",
            "jobId": job_id,
            "promptHint": prompt_hint,
        },
    )

    async def _wait_one() -> str:
        async for msg in event_broker.subscribe(f"mfa:{job_id}"):
            code = str(msg.get("code", "")).strip()
            if code:
                return code
        raise TimeoutError("MFA channel closed without code.")

    return await asyncio.wait_for(_wait_one(), timeout=timeout_seconds)


async def submit_mfa_code_for_job(*, job_id: str, code: str) -> None:
    await event_broker.publish(f"mfa:{job_id}", {"code": code.strip()})
