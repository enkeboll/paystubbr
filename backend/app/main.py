from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from strawberry.fastapi import GraphQLRouter
from strawberry.subscriptions import GRAPHQL_TRANSPORT_WS_PROTOCOL, GRAPHQL_WS_PROTOCOL

from app.core.config import get_settings
from app.core.pubsub import event_broker
from app.graphql.schema import schema
from app.ingestion.pipeline import process_document_ingestion, store_uploaded_document
from app.models.db import Base, get_engine, get_rls_session
from app.models.entities import Document, User
from app.services.auth import (
    AuthError,
    build_passkey_authentication_options,
    build_passkey_registration_options,
    get_user_by_session_token,
    login_with_password,
    register_user,
    revoke_session_token,
    verify_and_store_passkey,
    verify_passkey_login,
)
from app.services.economics import ensure_economic_seed_data
from app.services.sharing import require_person_access
from app.storage.vault import EncryptedDocumentVault
from app.workers import tasks as worker_tasks
from app.workers.tasks import procrastinate_app


class RegisterBody(BaseModel):
    email: str
    password: str
    full_legal_name: str
    invite_code: str | None = None


class LoginBody(BaseModel):
    email: str
    password: str
    totp_code: str | None = None


class PasskeyRegOptsBody(BaseModel):
    promotion: bool = False


class PasskeyVerifyBody(BaseModel):
    credential: dict[str, Any]
    name: str = "Passkey"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    engine = get_engine()
    if settings.database_url.startswith("sqlite"):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    try:
        async with get_rls_session(system_bypass=True) as session:
            await ensure_economic_seed_data(session)
    except Exception:
        pass

    await event_broker.start()
    if settings.database_url.startswith("postgresql"):
        try:
            await procrastinate_app.open_async()
            worker_tasks.procrastinate_is_open = True
        except Exception:
            pass
    try:
        yield
    finally:
        if worker_tasks.procrastinate_is_open:
            await procrastinate_app.close_async()
            worker_tasks.procrastinate_is_open = False
        await event_broker.stop()


def _set_session_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        secure=settings.is_secure_cookie,
        samesite="lax",
        path="/",
        max_age=30 * 24 * 3600,
    )


def _extract_session_token(request: Request | None = None, websocket: WebSocket | None = None) -> str | None:
    settings = get_settings()
    cookies = request.cookies if request is not None else (websocket.cookies if websocket else {})
    token = cookies.get(settings.session_cookie_name) or cookies.get("paystubr_session")
    if token:
        return token
    if request is not None:
        auth_hdr = request.headers.get("authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            return auth_hdr[7:].strip()
    return None


async def get_graphql_context(
    request: Request = None,  # type: ignore[assignment]
    websocket: WebSocket = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    # Enforce strict Origin check on WebSocket handshakes to prevent Cross-Site WebSocket Hijacking
    if websocket is not None:
        origin = websocket.headers.get("origin")
        allowed = set(get_settings().allowed_origins_list)
        if origin and allowed and origin not in allowed:
            raise HTTPException(status_code=403, detail="Untrusted WebSocket Origin")

    raw_token = _extract_session_token(request=request, websocket=websocket)
    user: User | None = None
    if raw_token:
        async with get_rls_session(system_bypass=True) as session:
            user = await get_user_by_session_token(session, raw_token)
    return {"request": request, "websocket": websocket, "user": user}


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Paystubr API", version="0.1.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Response:
        resp: Response = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        return resp

    graphql_router = GraphQLRouter(
        schema,
        context_getter=get_graphql_context,
        subscription_protocols=[GRAPHQL_TRANSPORT_WS_PROTOCOL, GRAPHQL_WS_PROTOCOL],
    )
    app.include_router(graphql_router, prefix="/graphql")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "paystubr-api"}

    # --------------------------------------------------------------------------
    # Session & WebAuthn Passkey Endpoints
    # --------------------------------------------------------------------------
    @app.post("/api/auth/register")
    async def api_register(body: RegisterBody, response: Response) -> dict[str, Any]:
        try:
            async with get_rls_session(system_bypass=True) as session:
                user, raw_token = await register_user(
                    session,
                    email=body.email,
                    password=body.password,
                    full_legal_name=body.full_legal_name,
                    invite_code=body.invite_code,
                )
                uid, email = user.id, user.email
        except AuthError as err:
            raise HTTPException(status_code=err.status_code, detail=str(err)) from err

        _set_session_cookie(response, raw_token)
        return {"ok": True, "token": raw_token, "user": {"id": uid, "email": email}}

    @app.post("/api/auth/login")
    async def api_login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
        try:
            async with get_rls_session(system_bypass=True) as session:
                user, raw_token = await login_with_password(
                    session,
                    email=body.email,
                    password=body.password,
                    totp_code=body.totp_code,
                    user_agent=request.headers.get("user-agent"),
                    ip_address=request.client.host if request.client else None,
                )
                uid, email = user.id, user.email
        except AuthError as err:
            raise HTTPException(status_code=err.status_code, detail=str(err)) from err

        _set_session_cookie(response, raw_token)
        return {"ok": True, "token": raw_token, "user": {"id": uid, "email": email}}

    @app.post("/api/auth/logout")
    async def api_logout(request: Request) -> JSONResponse:
        raw_token = _extract_session_token(request=request)
        async with get_rls_session(system_bypass=True) as session:
            await revoke_session_token(session, raw_token)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(settings.session_cookie_name, path="/")
        resp.delete_cookie("paystubr_session", path="/")
        resp.headers["Clear-Site-Data"] = '"cookies", "storage", "cache"'
        return resp

    @app.post("/api/auth/passkey/register/options")
    async def api_passkey_reg_options(body: PasskeyRegOptsBody, request: Request, response: Response) -> dict[str, Any]:
        raw_token = _extract_session_token(request=request)
        async with get_rls_session(system_bypass=True) as session:
            user = await get_user_by_session_token(session, raw_token)
            if user is None:
                raise HTTPException(status_code=401, detail="Authentication required.")
            opts, state_token = await build_passkey_registration_options(session, user=user, promotion=body.promotion)
        response.set_cookie(
            "paystubr_webauthn_state",
            state_token,
            httponly=True,
            secure=settings.is_secure_cookie,
            samesite="lax",
            max_age=300,
            path="/",
        )
        return opts

    @app.post("/api/auth/passkey/register/verify")
    async def api_passkey_reg_verify(body: PasskeyVerifyBody, request: Request, response: Response) -> dict[str, Any]:
        raw_token = _extract_session_token(request=request)
        state_token = request.cookies.get("paystubr_webauthn_state", "")
        try:
            async with get_rls_session(system_bypass=True) as session:
                user = await get_user_by_session_token(session, raw_token)
                if user is None:
                    raise HTTPException(status_code=401, detail="Authentication required.")
                cred = await verify_and_store_passkey(
                    session,
                    user=user,
                    state_token=state_token,
                    credential_json=body.credential,
                    friendly_name=body.name,
                )
                cred_id = cred.id
        except AuthError as err:
            raise HTTPException(status_code=err.status_code, detail=str(err)) from err
        response.delete_cookie("paystubr_webauthn_state", path="/")
        return {"ok": True, "credentialId": cred_id}

    @app.post("/api/auth/passkey/login/options")
    async def api_passkey_login_options(response: Response) -> dict[str, Any]:
        opts, state_token = build_passkey_authentication_options()
        response.set_cookie(
            "paystubr_webauthn_state",
            state_token,
            httponly=True,
            secure=settings.is_secure_cookie,
            samesite="lax",
            max_age=300,
            path="/",
        )
        return opts

    @app.post("/api/auth/passkey/login/verify")
    async def api_passkey_login_verify(body: PasskeyVerifyBody, request: Request, response: Response) -> dict[str, Any]:
        state_token = request.cookies.get("paystubr_webauthn_state", "")
        try:
            async with get_rls_session(system_bypass=True) as session:
                user, raw_session = await verify_passkey_login(
                    session,
                    state_token=state_token,
                    credential_json=body.credential,
                    user_agent=request.headers.get("user-agent"),
                    ip_address=request.client.host if request.client else None,
                )
                uid, email = user.id, user.email
        except AuthError as err:
            raise HTTPException(status_code=err.status_code, detail=str(err)) from err

        response.delete_cookie("paystubr_webauthn_state", path="/")
        _set_session_cookie(response, raw_session)
        return {"ok": True, "user": {"id": uid, "email": email}}

    # --------------------------------------------------------------------------
    # Encrypted PDF Upload & Access-Controlled PDF Viewer Stream
    # --------------------------------------------------------------------------
    @app.post("/api/documents/upload")
    async def api_upload_documents(
        request: Request,
        person_id: str = Form(...),
        process_sync: bool = Form(True),
        files: list[UploadFile] = File(...),
    ) -> dict[str, Any]:
        raw_token = _extract_session_token(request=request)
        async with get_rls_session(system_bypass=True) as auth_sess:
            actor = await get_user_by_session_token(auth_sess, raw_token)
            if actor is None:
                raise HTTPException(status_code=401, detail="Authentication required.")

        results: list[dict[str, Any]] = []
        for f in files:
            pdf_bytes = await f.read()
            if not pdf_bytes.startswith(b"%PDF"):
                results.append({"filename": f.filename or "file", "status": "REJECTED", "error": "Not a PDF"})
                continue

            try:
                async with get_rls_session(actor.id) as session:
                    person = await require_person_access(
                        session, user_id=actor.id, person_id=person_id, min_level="COLLABORATOR"
                    )
                    owner = await session.scalar(select(User).where(User.id == person.user_id))
                    assert owner is not None
                    doc = await store_uploaded_document(
                        session,
                        owner_user=owner,
                        person=person,
                        uploaded_by_user_id=actor.id,
                        filename=f.filename or "paystub.pdf",
                        pdf_bytes=pdf_bytes,
                    )
                    doc_id = doc.id

                if process_sync:
                    async with get_rls_session(system_bypass=True) as proc_sess:
                        doc_out, stub_out, w2_out = await process_document_ingestion(proc_sess, document_id=doc_id)
                        results.append(
                            {
                                "documentId": doc_out.id,
                                "filename": doc_out.filename,
                                "docKind": doc_out.doc_kind,
                                "isScanned": doc_out.is_scanned,
                                "status": (
                                    stub_out.review_status
                                    if stub_out
                                    else (w2_out.review_status if w2_out else "COMPLETED")
                                ),
                                "paystubId": stub_out.id if stub_out else None,
                                "w2Id": w2_out.id if w2_out else None,
                            }
                        )
                else:
                    from app.workers.tasks import dispatch_document_ingestion

                    await dispatch_document_ingestion(doc_id)
                    results.append({"documentId": doc_id, "filename": f.filename, "status": "QUEUED"})
            except Exception as exc:
                results.append({"filename": f.filename or "file", "status": "ERROR", "error": str(exc)})

        return {"results": results}

    @app.get("/api/documents/{document_id}/pdf")
    async def api_stream_document_pdf(document_id: str, request: Request) -> Response:
        raw_token = _extract_session_token(request=request)
        async with get_rls_session(system_bypass=True) as auth_sess:
            actor = await get_user_by_session_token(auth_sess, raw_token)
            if actor is None:
                raise HTTPException(status_code=401, detail="Authentication required.")

        async with get_rls_session(actor.id) as session:
            doc = await session.scalar(select(Document).where(Document.id == document_id))
            if doc is None:
                raise HTTPException(
                    status_code=404,
                    detail="Document not found or current share scope does not allow raw PDF access.",
                )
            # Enforce FULL_READ / COLLABORATOR / OWNER (blocks ANALYTICS_READ from raw PDFs!)
            try:
                await require_person_access(session, user_id=actor.id, person_id=doc.person_id, min_level="FULL_READ")
            except PermissionError as err:
                raise HTTPException(status_code=403, detail=str(err)) from err

            owner = await session.scalar(select(User).where(User.id == doc.owner_user_id))
            assert owner is not None
            vault = EncryptedDocumentVault()
            plaintext = await vault.read_user_document(
                owner_user_id=owner.id,
                wrapped_owner_dek=owner.wrapped_user_dek,
                document_id=doc.id,
                storage_key=doc.storage_key,
            )
            safe_name = doc.filename.replace('"', "")

        return Response(
            content=plaintext,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{safe_name}"',
                "X-Frame-Options": "SAMEORIGIN",
                "Content-Security-Policy": "frame-ancestors 'self'",
            },
        )

    return app


app = create_app()
