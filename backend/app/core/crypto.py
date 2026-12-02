from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import get_settings

_password_hasher = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def _derive_master_kek(raw_master_key: str) -> bytes:
    """Derives a uniform 256-bit Key Encryption Key (KEK) from VAULT_MASTER_KEY."""
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"paystubr-vault-kek-v1",
        info=b"envelope-master-key",
    )
    return hkdf.derive(raw_master_key.encode("utf-8"))


class EnvelopeVaultCrypto:
    """
    AES-256-GCM Envelope Encryption:
    - A 256-bit Master KEK wraps per-user or per-connection Data Encryption Keys (DEKs).
    - Each encrypted payload (PDF bytes, credentials, browser cookies) carries a unique 96-bit nonce
      and Associated Authenticated Data (AAD) binding it to its owner/entity context.
    """

    def __init__(self, master_key: str | None = None) -> None:
        secret = master_key or get_settings().vault_master_key
        self._kek = _derive_master_kek(secret)
        self._kek_aes = AESGCM(self._kek)

    def generate_wrapped_dek(self, context_aad: str) -> str:
        dek = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(12)
        ciphertext = self._kek_aes.encrypt(nonce, dek, context_aad.encode("utf-8"))
        blob = b"v1:" + base64.urlsafe_b64encode(nonce + ciphertext)
        return blob.decode("ascii")

    def unwrap_dek(self, wrapped_dek: str, context_aad: str) -> bytes:
        if not wrapped_dek.startswith("v1:"):
            raise ValueError("Unsupported wrapped DEK version")
        raw = base64.urlsafe_b64decode(wrapped_dek[3:].encode("ascii"))
        nonce, ciphertext = raw[:12], raw[12:]
        return self._kek_aes.decrypt(nonce, ciphertext, context_aad.encode("utf-8"))

    @staticmethod
    def encrypt_bytes(dek: bytes, plaintext: bytes, aad: str = "") -> bytes:
        nonce = os.urandom(12)
        aes = AESGCM(dek)
        ct = aes.encrypt(nonce, plaintext, aad.encode("utf-8") if aad else None)
        return b"PSV1" + nonce + ct

    @staticmethod
    def decrypt_bytes(dek: bytes, payload: bytes, aad: str = "") -> bytes:
        if len(payload) < 16 or payload[:4] != b"PSV1":
            raise ValueError("Invalid encrypted vault payload header")
        nonce = payload[4:16]
        ct = payload[16:]
        aes = AESGCM(dek)
        return aes.decrypt(nonce, ct, aad.encode("utf-8") if aad else None)

    def encrypt_json_secret(self, wrapped_dek: str, context_aad: str, data: dict[str, Any]) -> str:
        dek = self.unwrap_dek(wrapped_dek, context_aad)
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        encrypted = self.encrypt_bytes(dek, raw, aad=context_aad)
        return base64.urlsafe_b64encode(encrypted).decode("ascii")

    def decrypt_json_secret(self, wrapped_dek: str, context_aad: str, encrypted_b64: str) -> dict[str, Any]:
        dek = self.unwrap_dek(wrapped_dek, context_aad)
        encrypted = base64.urlsafe_b64decode(encrypted_b64.encode("ascii"))
        raw = self.decrypt_bytes(dek, encrypted, aad=context_aad)
        result: dict[str, Any] = json.loads(raw.decode("utf-8"))
        return result


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sign_ephemeral_payload(payload: dict[str, Any], ttl_seconds: int = 600) -> str:
    body = {**payload, "exp": int(time.time()) + ttl_seconds}
    body_b64 = base64.urlsafe_b64encode(json.dumps(body).encode("utf-8")).decode("ascii")
    sig = hmac.new(
        get_settings().session_secret_key.encode("utf-8"),
        body_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{body_b64}.{sig}"


def verify_ephemeral_payload(token: str) -> dict[str, Any] | None:
    if "." not in token:
        return None
    body_b64, sig = token.rsplit(".", 1)
    expected = hmac.new(
        get_settings().session_secret_key.encode("utf-8"),
        body_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data: dict[str, Any] = json.loads(base64.urlsafe_b64decode(body_b64.encode("ascii")))
    except Exception:
        return None
    if int(data.get("exp", 0)) < int(time.time()):
        return None
    return data
