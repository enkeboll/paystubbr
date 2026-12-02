from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Protocol

from app.core.config import get_settings
from app.core.crypto import EnvelopeVaultCrypto


class StorageBackend(Protocol):
    async def put_object(self, key: str, data: bytes) -> None: ...
    async def get_object(self, key: str) -> bytes: ...
    async def delete_object(self, key: str) -> None: ...


class LocalFilesystemStorage:
    """Stores encrypted vault blobs on local disk / Synology NAS bind-mount."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, key: str) -> Path:
        clean = key.lstrip("/").replace("..", "_")
        target = (self.root_dir / clean).resolve()
        if not str(target).startswith(str(self.root_dir)):
            raise ValueError("Invalid storage key path traversal")
        return target

    async def put_object(self, key: str, data: bytes) -> None:
        target = self._safe_path(key)

        def _write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(target)

        await asyncio.to_thread(_write)

    async def get_object(self, key: str) -> bytes:
        target = self._safe_path(key)
        return await asyncio.to_thread(target.read_bytes)

    async def delete_object(self, key: str) -> None:
        target = self._safe_path(key)
        await asyncio.to_thread(lambda: target.unlink(missing_ok=True))


class S3CompatibleStorage:
    """Stores encrypted vault blobs on AWS S3, Cloudflare R2, or MinIO."""

    def __init__(
        self,
        bucket: str,
        endpoint_url: str | None,
        region: str,
        access_key_id: str,
        secret_access_key: str,
    ) -> None:
        import boto3

        self.bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            region_name=region or "auto",
            aws_access_key_id=access_key_id or None,
            aws_secret_access_key=secret_access_key or None,
        )

    async def put_object(self, key: str, data: bytes) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType="application/octet-stream",
        )

    async def get_object(self, key: str) -> bytes:
        def _read() -> bytes:
            resp = self._client.get_object(Bucket=self.bucket, Key=key)
            body: bytes = resp["Body"].read()
            return body

        return await asyncio.to_thread(_read)

    async def delete_object(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)


class EncryptedDocumentVault:
    """
    High-level service combining per-user AES-256-GCM envelope encryption
    with the pluggable StorageBackend (Local NAS today, S3/R2 ready later).
    """

    def __init__(self, backend: StorageBackend | None = None, crypto: EnvelopeVaultCrypto | None = None) -> None:
        settings = get_settings()
        if backend is not None:
            self.backend = backend
        elif settings.storage_backend == "s3":
            self.backend = S3CompatibleStorage(
                bucket=settings.s3_bucket_name,
                endpoint_url=settings.s3_endpoint_url,
                region=settings.s3_region,
                access_key_id=settings.s3_access_key_id,
                secret_access_key=settings.s3_secret_access_key,
            )
        else:
            self.backend = LocalFilesystemStorage(settings.local_vault_path)
        self.crypto = crypto or EnvelopeVaultCrypto()

    async def store_user_document(
        self,
        *,
        user_id: str,
        wrapped_user_dek: str,
        document_id: str,
        plaintext: bytes,
    ) -> str:
        dek = self.crypto.unwrap_dek(wrapped_user_dek, f"user:{user_id}")
        aad = f"doc:{user_id}:{document_id}"
        ciphertext = self.crypto.encrypt_bytes(dek, plaintext, aad=aad)
        storage_key = f"users/{user_id}/documents/{document_id}.enc"
        await self.backend.put_object(storage_key, ciphertext)
        return storage_key

    async def read_user_document(
        self,
        *,
        owner_user_id: str,
        wrapped_owner_dek: str,
        document_id: str,
        storage_key: str,
    ) -> bytes:
        dek = self.crypto.unwrap_dek(wrapped_owner_dek, f"user:{owner_user_id}")
        aad = f"doc:{owner_user_id}:{document_id}"
        ciphertext = await self.backend.get_object(storage_key)
        return self.crypto.decrypt_bytes(dek, ciphertext, aad=aad)

    async def delete_user_document(self, storage_key: str) -> None:
        await self.backend.delete_object(storage_key)
