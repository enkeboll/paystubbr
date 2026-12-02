from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pyotp
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorAttachment,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.core.config import get_settings
from app.core.crypto import (
    EnvelopeVaultCrypto,
    generate_opaque_token,
    hash_password,
    hash_token,
    sign_ephemeral_payload,
    verify_ephemeral_payload,
    verify_password,
)
from app.models.entities import (
    AccountShare,
    LegalName,
    PasskeyCredential,
    PersonProfile,
    SignupInvite,
    User,
    UserSession,
    new_id,
    utcnow,
)
from app.services.name_validation import normalize_person_name


class AuthError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


async def register_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    full_legal_name: str,
    invite_code: str | None = None,
) -> tuple[User, str]:
    settings = get_settings()
    clean_email = email.strip().lower()
    if not clean_email or "@" not in clean_email:
        raise AuthError("A valid email address is required.")
    if len(password) < 8:
        raise AuthError("Password must be at least 8 characters long.")
    if not full_legal_name.strip():
        raise AuthError("Your full legal name is required for paystub validation.")

    existing = await session.scalar(select(User).where(User.email == clean_email))
    if existing is not None:
        raise AuthError("An account with this email already exists.")

    signup_invite: SignupInvite | None = None
    if settings.registration_mode == "INVITE_ONLY":
        code = (invite_code or "").strip()
        if not code:
            raise AuthError("Registration is currently invite-only. Please provide an invite code.")
        is_bootstrap = bool(settings.bootstrap_invite_code and code == settings.bootstrap_invite_code)
        if not is_bootstrap:
            code_h = hash_token(code)
            signup_invite = await session.scalar(
                select(SignupInvite).where(
                    SignupInvite.code_hash == code_h,
                    SignupInvite.redeemed_by_user_id.is_(None),
                    SignupInvite.expires_at > utcnow(),
                )
            )
            share_invite = await session.scalar(
                select(AccountShare).where(
                    AccountShare.invite_token_hash == code_h,
                    AccountShare.status == "INVITED",
                    AccountShare.revoked_at.is_(None),
                )
            )
            if signup_invite is None and share_invite is None:
                raise AuthError("Invalid or expired invite code.")

    user_id = new_id()
    vault_crypto = EnvelopeVaultCrypto()
    wrapped_dek = vault_crypto.generate_wrapped_dek(f"user:{user_id}")

    # First registered user becomes admin automatically
    any_user = await session.scalar(select(User.id).limit(1))
    user = User(
        id=user_id,
        email=clean_email,
        password_hash=hash_password(password),
        wrapped_user_dek=wrapped_dek,
        is_admin=any_user is None,
    )
    session.add(user)
    await session.flush()

    profile = PersonProfile(
        user_id=user.id,
        display_name=full_legal_name.strip(),
    )
    session.add(profile)
    await session.flush()

    legal_name = LegalName(
        person_id=profile.id,
        full_name=full_legal_name.strip(),
        normalized_name=normalize_person_name(full_legal_name),
        kind="CURRENT",
    )
    session.add(legal_name)

    if signup_invite is not None:
        signup_invite.redeemed_by_user_id = user.id

    raw_session_token = await create_user_session(session, user_id=user.id)
    return user, raw_session_token


async def login_with_password(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    totp_code: str | None = None,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[User, str]:
    clean_email = email.strip().lower()
    user = await session.scalar(select(User).options(selectinload(User.profile)).where(User.email == clean_email))
    if user is None or not user.password_hash or not verify_password(password, user.password_hash):
        raise AuthError("Invalid email or password.", status_code=401)

    if user.totp_enabled and user.totp_secret_encrypted:
        if not totp_code:
            raise AuthError("MFA_TOTP_REQUIRED", status_code=401)
        vault_crypto = EnvelopeVaultCrypto()
        secret_data = vault_crypto.decrypt_json_secret(
            user.wrapped_user_dek, f"user:{user.id}", user.totp_secret_encrypted
        )
        totp = pyotp.TOTP(secret_data["secret"])
        if not totp.verify(totp_code.strip(), valid_window=1):
            raise AuthError("Invalid two-factor authentication code.", status_code=401)

    raw_token = await create_user_session(session, user_id=user.id, user_agent=user_agent, ip_address=ip_address)
    return user, raw_token


async def create_user_session(
    session: AsyncSession,
    *,
    user_id: str,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> str:
    raw_token = generate_opaque_token(32)
    sess = UserSession(
        user_id=user_id,
        token_hash=hash_token(raw_token),
        user_agent=(user_agent or "")[:512] or None,
        ip_address=(ip_address or "")[:64] or None,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.add(sess)
    await session.flush()
    return raw_token


async def get_user_by_session_token(session: AsyncSession, raw_token: str | None) -> User | None:
    if not raw_token:
        return None
    th = hash_token(raw_token)
    now = utcnow()
    user_sess = await session.scalar(
        select(UserSession).where(UserSession.token_hash == th, UserSession.expires_at > now)
    )
    if user_sess is None:
        return None
    return await session.scalar(select(User).options(selectinload(User.profile)).where(User.id == user_sess.user_id))


async def revoke_session_token(session: AsyncSession, raw_token: str | None) -> None:
    if not raw_token:
        return
    th = hash_token(raw_token)
    user_sess = await session.scalar(select(UserSession).where(UserSession.token_hash == th))
    if user_sess is not None:
        await session.delete(user_sess)


async def generate_totp_Enrollment(session: AsyncSession, user: User) -> tuple[str, str]:
    secret = pyotp.random_base32()
    vault_crypto = EnvelopeVaultCrypto()
    user.totp_secret_encrypted = vault_crypto.encrypt_json_secret(
        user.wrapped_user_dek, f"user:{user.id}", {"secret": secret}
    )
    user.totp_enabled = False
    await session.flush()
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=get_settings().app_name)
    return secret, uri


async def confirm_totp_enrollment(session: AsyncSession, user: User, code: str) -> bool:
    if not user.totp_secret_encrypted:
        raise AuthError("TOTP enrollment has not been started.")
    vault_crypto = EnvelopeVaultCrypto()
    secret_data = vault_crypto.decrypt_json_secret(user.wrapped_user_dek, f"user:{user.id}", user.totp_secret_encrypted)
    if not pyotp.TOTP(secret_data["secret"]).verify(code.strip(), valid_window=1):
        raise AuthError("Verification code did not match. Please try again.")
    user.totp_enabled = True
    await session.flush()
    return True


async def create_signup_invite_link(
    session: AsyncSession, *, creator: User, invited_email: str | None = None
) -> tuple[SignupInvite, str, str]:
    raw_code = generate_opaque_token(24)
    inv = SignupInvite(
        code_hash=hash_token(raw_code),
        created_by_user_id=creator.id,
        invited_email=invited_email.strip().lower() if invited_email else None,
        expires_at=utcnow() + timedelta(days=14),
    )
    session.add(inv)
    await session.flush()
    url = f"{get_settings().public_app_url.rstrip('/')}/register?invite={raw_code}"
    return inv, raw_code, url


# ==============================================================================
# WebAuthn Passkeys (FIDO2 via py_webauthn)
# ==============================================================================


async def build_passkey_registration_options(
    session: AsyncSession, *, user: User, promotion: bool = False
) -> tuple[dict[str, Any], str]:
    settings = get_settings()
    existing = (await session.scalars(select(PasskeyCredential).where(PasskeyCredential.user_id == user.id))).all()

    exclude_descriptors = [PublicKeyCredentialDescriptor(id=base64url_to_bytes(cred.id)) for cred in existing]
    selection = AuthenticatorSelectionCriteria(
        resident_key=ResidentKeyRequirement.REQUIRED,
        require_resident_key=True,
        user_verification=UserVerificationRequirement.PREFERRED,
        authenticator_attachment=(AuthenticatorAttachment.PLATFORM if promotion else None),
    )
    opts = generate_registration_options(
        rp_id=settings.webauthn_rp_id,
        rp_name=settings.webauthn_rp_name,
        user_id=user.id.encode("utf-8"),
        user_name=user.email,
        user_display_name=user.profile.display_name if user.profile else user.email,
        exclude_credentials=exclude_descriptors,
        authenticator_selection=selection,
    )
    opts_dict: dict[str, Any] = json.loads(options_to_json(opts))
    state_token = sign_ephemeral_payload(
        {
            "purpose": "webauthn_register",
            "uid": user.id,
            "challenge": bytes_to_base64url(opts.challenge),
            "uv": "preferred",
        },
        ttl_seconds=300,
    )
    return opts_dict, state_token


async def verify_and_store_passkey(
    session: AsyncSession,
    *,
    user: User,
    state_token: str,
    credential_json: dict[str, Any],
    friendly_name: str = "Passkey",
) -> PasskeyCredential:
    state = verify_ephemeral_payload(state_token)
    if not state or state.get("purpose") != "webauthn_register" or state.get("uid") != user.id:
        raise AuthError("Passkey registration challenge expired or invalid.")

    settings = get_settings()
    verification = verify_registration_response(
        credential=credential_json,
        expected_challenge=base64url_to_bytes(state["challenge"]),
        expected_rp_id=settings.webauthn_rp_id,
        expected_origin=settings.allowed_origins_list + [settings.webauthn_origin],
        require_user_verification=False,  # Matches userVerification="preferred" per WebAuthn guidance
    )
    cred_id = bytes_to_base64url(verification.credential_id)
    pub_key_b64 = base64.urlsafe_b64encode(verification.credential_public_key).decode("ascii")
    transports = credential_json.get("response", {}).get("transports") or []

    stored = PasskeyCredential(
        id=cred_id,
        user_id=user.id,
        credential_public_key=pub_key_b64,
        credential_device_type=str(verification.credential_device_type.value),
        credential_backed_up=bool(verification.credential_backed_up),
        aaguid=str(verification.aaguid or ""),
        name=friendly_name.strip() or "Passkey",
        transports_json=list(transports),
        counter=verification.sign_count,
    )
    session.add(stored)
    await session.flush()
    return stored


def build_passkey_authentication_options() -> tuple[dict[str, Any], str]:
    settings = get_settings()
    opts = generate_authentication_options(
        rp_id=settings.webauthn_rp_id,
        allow_credentials=[],
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    opts_dict: dict[str, Any] = json.loads(options_to_json(opts))
    state_token = sign_ephemeral_payload(
        {
            "purpose": "webauthn_login",
            "challenge": bytes_to_base64url(opts.challenge),
            "uv": "preferred",
        },
        ttl_seconds=300,
    )
    return opts_dict, state_token


async def verify_passkey_login(
    session: AsyncSession,
    *,
    state_token: str,
    credential_json: dict[str, Any],
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[User, str]:
    state = verify_ephemeral_payload(state_token)
    if not state or state.get("purpose") != "webauthn_login":
        raise AuthError("Passkey sign-in session expired.", status_code=400)

    cred_id = str(credential_json.get("id", ""))
    stored = await session.scalar(select(PasskeyCredential).where(PasskeyCredential.id == cred_id))
    if stored is None:
        # Explicit 404 so client triggers PublicKeyCredential.signalUnknownCredential per spec
        raise AuthError("Unknown passkey credential.", status_code=404)

    settings = get_settings()
    pub_key_bytes = base64.urlsafe_b64decode(stored.credential_public_key.encode("ascii"))
    verification = verify_authentication_response(
        credential=credential_json,
        expected_challenge=base64url_to_bytes(state["challenge"]),
        expected_rp_id=settings.webauthn_rp_id,
        expected_origin=settings.allowed_origins_list + [settings.webauthn_origin],
        credential_public_key=pub_key_bytes,
        credential_current_sign_count=stored.counter,
        require_user_verification=False,
    )
    stored.counter = verification.new_sign_count
    stored.last_used_at = utcnow()

    user = await session.scalar(select(User).options(selectinload(User.profile)).where(User.id == stored.user_id))
    if user is None:
        raise AuthError("Account not found.", status_code=404)

    raw_session_token = await create_user_session(
        session, user_id=user.id, user_agent=user_agent, ip_address=ip_address
    )
    return user, raw_session_token
