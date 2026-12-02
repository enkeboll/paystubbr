from __future__ import annotations

import asyncio
import logging
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import procrastinate
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.connectors.base import (
    HumanChallengeRequiredError,
    decrypt_browser_storage_state,
    decrypt_connection_credentials,
    encrypt_browser_storage_state,
)
from app.connectors.playwright_providers import get_payroll_connector
from app.core.config import get_settings
from app.core.pubsub import event_broker
from app.ingestion.pipeline import process_document_ingestion, store_uploaded_document
from app.models.db import get_rls_session
from app.models.entities import (
    Employment,
    PersonProfile,
    ProviderConnection,
    ProviderSyncJob,
    User,
    utcnow,
)
from app.services.economics import sync_bls_cpi_from_api

logger = logging.getLogger(__name__)


def _build_procrastinate_app() -> procrastinate.App:
    settings = get_settings()
    if settings.database_url.startswith("postgresql"):
        connector: procrastinate.BaseConnector = procrastinate.PsycopgConnector(
            conninfo=settings.procrastinate_database_url
        )
    else:
        connector = InMemoryConnector()
    return procrastinate.App(connector=connector)


procrastinate_app = _build_procrastinate_app()
procrastinate_is_open = False


async def execute_document_ingestion_job(document_id: str) -> None:
    async with get_rls_session(system_bypass=True) as session:
        try:
            await process_document_ingestion(session, document_id=document_id)
        except Exception as exc:
            logger.exception("Document ingestion failed for %s", document_id)
            from app.models.entities import Document

            doc = await session.scalar(select(Document).where(Document.id == document_id))
            if doc is not None:
                doc.processing_status = "FAILED"
                doc.processing_error = str(exc)[:1000]


async def execute_provider_sync_job(sync_job_id: str) -> None:
    async with get_rls_session(system_bypass=True) as session:
        job = await session.scalar(select(ProviderSyncJob).where(ProviderSyncJob.id == sync_job_id))
        if job is None:
            return
        conn = await session.scalar(select(ProviderConnection).where(ProviderConnection.id == job.connection_id))
        if conn is None:
            return
        owner = await session.scalar(
            select(User).options(selectinload(User.profile)).where(User.id == conn.owner_user_id)
        )
        emp = await session.scalar(select(Employment).where(Employment.id == conn.employment_id))
        if owner is None or emp is None:
            return
        person = await session.scalar(select(PersonProfile).where(PersonProfile.id == emp.person_id))
        if person is None:
            return

        job.status = "RUNNING"
        conn.status = "SYNCING"
        conn.last_error = None

        creds = decrypt_connection_credentials(
            owner_user_id=owner.id,
            connection_id=conn.id,
            wrapped_dek=conn.wrapped_connection_dek,
            encrypted_credentials_b64=conn.encrypted_credentials_b64,
        )
        storage_state = decrypt_browser_storage_state(
            owner_user_id=owner.id,
            connection_id=conn.id,
            wrapped_dek=conn.wrapped_connection_dek,
            encrypted_state_b64=conn.encrypted_session_state_b64,
        )
        provider_key = conn.provider_key
        owner_id = owner.id
        conn_id = conn.id

    await event_broker.publish(
        f"user:{owner_id}",
        {"event": "SYNC_STATUS_CHANGED", "jobId": sync_job_id, "status": "RUNNING"},
    )

    connector = get_payroll_connector(provider_key)
    try:
        sync_res = await connector.sync_documents(
            job_id=sync_job_id,
            owner_user_id=owner_id,
            credentials=creds,
            storage_state=storage_state,
        )
    except HumanChallengeRequiredError as challenge_err:
        async with get_rls_session(system_bypass=True) as session:
            job = await session.scalar(select(ProviderSyncJob).where(ProviderSyncJob.id == sync_job_id))
            conn = await session.scalar(select(ProviderConnection).where(ProviderConnection.id == conn_id))
            if job and conn:
                job.status = "AWAITING_SSO"
                job.mfa_prompt_hint = str(challenge_err)
                job.finished_at = utcnow()
                conn.status = "AWAITING_SSO"
                conn.last_error = str(challenge_err)
        await event_broker.publish(
            f"user:{owner_id}",
            {
                "event": "SYNC_STATUS_CHANGED",
                "jobId": sync_job_id,
                "status": "AWAITING_SSO",
                "message": str(challenge_err),
            },
        )
        return
    except Exception as exc:
        logger.exception("Provider sync failed for job %s", sync_job_id)
        async with get_rls_session(system_bypass=True) as session:
            job = await session.scalar(select(ProviderSyncJob).where(ProviderSyncJob.id == sync_job_id))
            conn = await session.scalar(select(ProviderConnection).where(ProviderConnection.id == conn_id))
            if job and conn:
                job.status = "FAILED"
                job.log_messages_json = [f"Sync failed: {exc}"]
                job.finished_at = utcnow()
                conn.status = "ERROR"
                conn.last_error = str(exc)[:500]
        await event_broker.publish(
            f"user:{owner_id}",
            {"event": "SYNC_STATUS_CHANGED", "jobId": sync_job_id, "status": "FAILED"},
        )
        return

    # Persist downloaded PDFs into encrypted vault & run extraction pipeline
    stubs_added = 0
    w2s_added = 0
    async with get_rls_session(system_bypass=True) as session:
        job = await session.scalar(select(ProviderSyncJob).where(ProviderSyncJob.id == sync_job_id))
        conn = await session.scalar(select(ProviderConnection).where(ProviderConnection.id == conn_id))
        owner = await session.scalar(select(User).where(User.id == owner_id))
        emp = await session.scalar(
            select(Employment).where(Employment.id == conn.employment_id) if conn else select(Employment)
        )
        person = await session.scalar(select(PersonProfile).where(PersonProfile.id == emp.person_id)) if emp else None
        if job and conn and owner and person:
            if sync_res.updated_storage_state is not None:
                conn.encrypted_session_state_b64 = encrypt_browser_storage_state(
                    owner_user_id=owner.id,
                    connection_id=conn.id,
                    wrapped_dek=conn.wrapped_connection_dek,
                    state=sync_res.updated_storage_state,
                )

            for doc_payload in sync_res.documents:
                try:
                    stored_doc = await store_uploaded_document(
                        session,
                        owner_user=owner,
                        person=person,
                        uploaded_by_user_id=owner.id,
                        filename=doc_payload.filename,
                        pdf_bytes=doc_payload.pdf_bytes,
                    )
                    _, stub_rec, w2_rec = await process_document_ingestion(
                        session,
                        document_id=stored_doc.id,
                        source_override="PROVIDER_SYNC",
                    )
                    if stub_rec is not None:
                        stubs_added += 1
                    if w2_rec is not None:
                        w2s_added += 1
                except ValueError:
                    # SHA-256 duplicate already archived; skip cleanly
                    continue

            job.stubs_downloaded = stubs_added
            job.w2s_downloaded = w2s_added
            job.log_messages_json = sync_res.logs
            job.status = "COMPLETED"
            job.finished_at = utcnow()
            conn.status = "IDLE"
            conn.last_synced_at = utcnow()
            conn.last_error = None

    await event_broker.publish(
        f"user:{owner_id}",
        {
            "event": "SYNC_STATUS_CHANGED",
            "jobId": sync_job_id,
            "status": "COMPLETED",
            "stubsDownloaded": stubs_added,
            "w2sDownloaded": w2s_added,
        },
    )


@procrastinate_app.task(queue="default", name="paystubr.ingest_document")
async def task_ingest_document(document_id: str) -> None:
    await execute_document_ingestion_job(document_id)


@procrastinate_app.task(queue="playwright", name="paystubr.sync_provider")
async def task_sync_provider(sync_job_id: str) -> None:
    await execute_provider_sync_job(sync_job_id)


@procrastinate_app.periodic(cron="0 4 2 * *")
@procrastinate_app.task(queue="default", name="paystubr.sync_economic_indices")
async def task_sync_economic_indices(timestamp: int) -> None:
    async with get_rls_session(system_bypass=True) as session:
        count = await sync_bls_cpi_from_api(session)
        logger.info("Monthly BLS CPI-U sync updated %d records (ts=%s)", count, timestamp)


@procrastinate_app.periodic(cron="0 3 * * *")
@procrastinate_app.task(queue="default", name="paystubr.nightly_backup")
async def task_nightly_backup(timestamp: int) -> None:
    settings = get_settings()
    if not settings.database_url.startswith("postgresql"):
        return
    backup_dir: Path = settings.backup_dir
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    dump_file = backup_dir / f"paystubr_pg_{stamp}.dump"
    await asyncio.to_thread(
        subprocess.run,
        ["pg_dump", "--format=custom", f"--file={dump_file}", settings.procrastinate_database_url],
        check=True,
    )
    logger.info("Nightly PostgreSQL backup written to %s (ts=%s)", dump_file, timestamp)


async def dispatch_document_ingestion(document_id: str) -> None:
    """Enqueues onto PostgreSQL Procrastinate if open, otherwise schedules non-blocking task."""
    if procrastinate_is_open:
        try:
            await task_ingest_document.defer_async(document_id=document_id)
            return
        except Exception:
            logger.debug("Procrastinate defer fallback to asyncio background task")
    asyncio.create_task(execute_document_ingestion_job(document_id))


async def dispatch_provider_sync(sync_job_id: str) -> None:
    if procrastinate_is_open:
        try:
            await task_sync_provider.defer_async(sync_job_id=sync_job_id)
            return
        except Exception:
            logger.debug("Procrastinate defer fallback to asyncio background task")
    asyncio.create_task(execute_provider_sync_job(sync_job_id))
