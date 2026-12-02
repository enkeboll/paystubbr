from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag

from app.core.crypto import EnvelopeVaultCrypto
from app.storage.vault import EncryptedDocumentVault, LocalFilesystemStorage


@pytest.mark.asyncio
async def test_envelope_vault_encryption_and_aad_isolation(tmp_path: Path) -> None:
    crypto = EnvelopeVaultCrypto(master_key="unit-test-master-key-32-bytes-long!!")
    storage = LocalFilesystemStorage(tmp_path / "vault")
    vault = EncryptedDocumentVault(backend=storage, crypto=crypto)

    alice_dek = crypto.generate_wrapped_dek("user:alice")
    bob_dek = crypto.generate_wrapped_dek("user:bob")

    raw_pdf = b"%PDF-1.4\nSecret Paystub Content $12,500.00"
    key = await vault.store_user_document(
        user_id="alice",
        wrapped_user_dek=alice_dek,
        document_id="doc-1",
        plaintext=raw_pdf,
    )

    # Raw bytes on disk are encrypted and never contain plaintext
    disk_bytes = await storage.get_object(key)
    assert disk_bytes.startswith(b"PSV1")
    assert b"Secret Paystub Content" not in disk_bytes

    # Owner decrypts cleanly
    decrypted = await vault.read_user_document(
        owner_user_id="alice",
        wrapped_owner_dek=alice_dek,
        document_id="doc-1",
        storage_key=key,
    )
    assert decrypted == raw_pdf

    # Wrong user DEK or wrong document AAD fails cryptographic authentication
    with pytest.raises(InvalidTag):
        await vault.read_user_document(
            owner_user_id="bob",
            wrapped_owner_dek=bob_dek,
            document_id="doc-1",
            storage_key=key,
        )
