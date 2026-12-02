from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.crypto import generate_opaque_token, hash_token
from app.models.entities import AccountShare, PersonProfile, User, utcnow

VALID_SCOPES = {"ANALYTICS_READ", "FULL_READ", "COLLABORATOR"}


class PermissionDeniedError(PermissionError):
    pass


@dataclass(slots=True)
class AccessiblePerson:
    person: PersonProfile
    access_role: str  # OWNER | COLLABORATOR | FULL_READ | ANALYTICS_READ
    share_id: str | None = None


async def get_person_access_role(session: AsyncSession, *, user_id: str, person_id: str) -> str | None:
    person = await session.scalar(select(PersonProfile).where(PersonProfile.id == person_id))
    if person is None:
        return None
    if person.user_id == user_id:
        return "OWNER"

    share = await session.scalar(
        select(AccountShare).where(
            AccountShare.owner_user_id == person.user_id,
            AccountShare.grantee_user_id == user_id,
            AccountShare.status == "ACCEPTED",
            AccountShare.revoked_at.is_(None),
        )
    )
    return share.scope if share is not None else None


async def require_person_access(
    session: AsyncSession,
    *,
    user_id: str,
    person_id: str,
    min_level: str = "ANALYTICS_READ",
) -> PersonProfile:
    person = await session.scalar(
        select(PersonProfile)
        .options(
            selectinload(PersonProfile.legal_names),
            selectinload(PersonProfile.residence_periods),
            selectinload(PersonProfile.employments),
        )
        .where(PersonProfile.id == person_id)
    )
    if person is None:
        raise PermissionDeniedError("Profile not found or access denied.")

    role = await get_person_access_role(session, user_id=user_id, person_id=person_id)
    if role is None:
        raise PermissionDeniedError("You do not have access to this profile.")

    rank = {"ANALYTICS_READ": 1, "FULL_READ": 2, "COLLABORATOR": 3, "OWNER": 4}
    if rank.get(role, 0) < rank.get(min_level, 99):
        raise PermissionDeniedError(f"Requires {min_level} permission on this profile.")
    return person


async def list_accessible_persons(session: AsyncSession, *, user_id: str) -> list[AccessiblePerson]:
    results: list[AccessiblePerson] = []
    own = await session.scalar(
        select(PersonProfile)
        .options(
            selectinload(PersonProfile.legal_names),
            selectinload(PersonProfile.residence_periods),
            selectinload(PersonProfile.employments),
        )
        .where(PersonProfile.user_id == user_id)
    )
    if own is not None:
        results.append(AccessiblePerson(person=own, access_role="OWNER"))

    shares = (
        await session.scalars(
            select(AccountShare).where(
                AccountShare.grantee_user_id == user_id,
                AccountShare.status == "ACCEPTED",
                AccountShare.revoked_at.is_(None),
            )
        )
    ).all()
    for sh in shares:
        shared_person = await session.scalar(
            select(PersonProfile)
            .options(
                selectinload(PersonProfile.legal_names),
                selectinload(PersonProfile.residence_periods),
                selectinload(PersonProfile.employments),
            )
            .where(PersonProfile.user_id == sh.owner_user_id)
        )
        if shared_person is not None:
            results.append(AccessiblePerson(person=shared_person, access_role=sh.scope, share_id=sh.id))
    return results


async def create_share_invite(
    session: AsyncSession,
    *,
    owner: User,
    scope: str,
    invited_email: str | None = None,
) -> tuple[AccountShare, str, str]:
    if scope not in VALID_SCOPES:
        raise ValueError(f"Invalid share scope '{scope}'. Must be one of {sorted(VALID_SCOPES)}.")

    raw_token = generate_opaque_token(24)
    clean_email = invited_email.strip().lower() if invited_email else None
    if clean_email == owner.email:
        raise ValueError("Cannot create an account share invite for your own login.")

    target_user_id: str | None = None
    if clean_email:
        existing_target = await session.scalar(select(User).where(User.email == clean_email))
        if existing_target is not None:
            target_user_id = existing_target.id

    share = AccountShare(
        owner_user_id=owner.id,
        grantee_user_id=target_user_id,
        invited_email=clean_email,
        scope=scope,
        status="INVITED",
        invite_token_hash=hash_token(raw_token),
    )
    session.add(share)
    await session.flush()
    invite_url = f"{get_settings().public_app_url.rstrip('/')}/sharing/accept?token={raw_token}"
    return share, raw_token, invite_url


async def accept_share_invite(
    session: AsyncSession,
    *,
    grantee: User,
    raw_token: str | None = None,
    share_id: str | None = None,
    share_back_scope: str | None = None,
) -> tuple[AccountShare, AccountShare | None]:
    """
    Accepts an AccountShare grant. Optionally creates & accepts a reciprocal grant
    ('Accept & Share Mine Back' 1-click household workflow).
    """
    stmt = select(AccountShare).where(AccountShare.status == "INVITED", AccountShare.revoked_at.is_(None))
    if raw_token:
        stmt = stmt.where(AccountShare.invite_token_hash == hash_token(raw_token.strip()))
    elif share_id:
        stmt = stmt.where(
            AccountShare.id == share_id,
            or_(
                AccountShare.grantee_user_id == grantee.id,
                AccountShare.invited_email == grantee.email,
            ),
        )
    else:
        raise ValueError("Provide either an invite token or share ID.")

    share = await session.scalar(stmt)
    if share is None:
        raise PermissionDeniedError("Share invitation is invalid, expired, or already revoked.")
    if share.owner_user_id == grantee.id:
        raise ValueError("You cannot accept your own share invitation.")
    if share.invited_email and share.invited_email != grantee.email:
        raise PermissionDeniedError(f"This invitation was issued specifically for {share.invited_email}.")

    # Supersede any prior active share in the same direction
    existing_active = (
        await session.scalars(
            select(AccountShare).where(
                AccountShare.owner_user_id == share.owner_user_id,
                AccountShare.grantee_user_id == grantee.id,
                AccountShare.status == "ACCEPTED",
                AccountShare.revoked_at.is_(None),
            )
        )
    ).all()
    now = utcnow()
    for prev in existing_active:
        prev.status = "REVOKED"
        prev.revoked_at = now
        prev.revoked_by_user_id = share.owner_user_id

    share.grantee_user_id = grantee.id
    share.status = "ACCEPTED"
    share.accepted_at = now

    reciprocal: AccountShare | None = None
    if share_back_scope:
        if share_back_scope not in VALID_SCOPES:
            raise ValueError(f"Invalid reciprocal scope '{share_back_scope}'.")
        # Supersede any existing reverse share
        prev_rev = (
            await session.scalars(
                select(AccountShare).where(
                    AccountShare.owner_user_id == grantee.id,
                    AccountShare.grantee_user_id == share.owner_user_id,
                    AccountShare.status == "ACCEPTED",
                    AccountShare.revoked_at.is_(None),
                )
            )
        ).all()
        for pr in prev_rev:
            pr.status = "REVOKED"
            pr.revoked_at = now
            pr.revoked_by_user_id = grantee.id

        reciprocal = AccountShare(
            owner_user_id=grantee.id,
            grantee_user_id=share.owner_user_id,
            scope=share_back_scope,
            status="ACCEPTED",
            accepted_at=now,
        )
        session.add(reciprocal)

    await session.flush()
    return share, reciprocal


async def revoke_account_share(session: AsyncSession, *, actor: User, share_id: str) -> AccountShare:
    """Either the owner (granter) or grantee can immediately revoke a share at any time."""
    share = await session.scalar(select(AccountShare).where(AccountShare.id == share_id))
    if share is None:
        raise PermissionDeniedError("Account share not found.")
    if actor.id not in (share.owner_user_id, share.grantee_user_id):
        raise PermissionDeniedError("Only the granter or recipient can revoke this share.")

    share.status = "REVOKED"
    share.revoked_at = utcnow()
    share.revoked_by_user_id = actor.id
    await session.flush()
    return share
