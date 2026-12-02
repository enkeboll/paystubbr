from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import date
from typing import Any, cast

import strawberry
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload
from strawberry.scalars import JSON
from strawberry.types import Info

from app.connectors.base import create_connection_secrets, submit_mfa_code_for_job
from app.core.config import get_settings
from app.core.pubsub import event_broker
from app.ingestion.parsers import ExtractedLineItem, ExtractedW2Data
from app.ingestion.pipeline import approve_and_update_paystub
from app.models.db import get_rls_session
from app.models.entities import (
    AccountShare,
    Document,
    EconomicCpiMonthly,
    EconomicRegionalRpp,
    Employment,
    LegalName,
    PasskeyCredential,
    Paystub,
    ProviderConnection,
    ProviderSyncJob,
    ResidencePeriod,
    TaxYearSettlement,
    User,
    W2Form,
    new_id,
)
from app.services.analytics import compute_compensation_analytics
from app.services.auth import (
    confirm_totp_enrollment,
    create_signup_invite_link,
    generate_totp_Enrollment,
)
from app.services.economics import ensure_economic_seed_data, resolve_msa_for_location
from app.services.name_validation import normalize_person_name
from app.services.sharing import (
    accept_share_invite,
    create_share_invite,
    list_accessible_persons,
    require_person_access,
    revoke_account_share,
)
from app.services.w2_engine import upsert_w2_and_reconcile
from app.workers.tasks import dispatch_provider_sync


def _require_user(info: Info[dict[str, Any], None]) -> User:
    user: User | None = info.context.get("user")
    if user is None:
        raise PermissionError("Authentication required.")
    return user


# ==============================================================================
# GraphQL Object Types
# ==============================================================================


@strawberry.type
class LegalNameType:
    id: str
    full_name: str
    kind: str
    effective_from: date | None
    effective_to: date | None
    grace_days: int


@strawberry.type
class ResidencePeriodType:
    id: str
    city: str
    state_code: str
    postal_code: str | None
    country_code: str
    msa_code: str
    msa_name: str
    effective_from: date
    effective_to: date | None


@strawberry.type
class EmploymentType:
    id: str
    person_id: str
    employer_name: str
    employer_ein: str | None
    job_title: str | None
    pay_frequency: str
    work_city: str | None
    work_state: str | None
    currency: str
    start_date: date
    end_date: date | None


@strawberry.type
class PersonProfileType:
    id: str
    user_id: str
    display_name: str
    default_col_msa_code: str | None
    legal_names: list[LegalNameType]
    residence_periods: list[ResidencePeriodType]
    employments: list[EmploymentType]


@strawberry.type
class AccessiblePersonType:
    access_role: str
    share_id: str | None
    person: PersonProfileType


@strawberry.type
class PasskeyInfoType:
    id: str
    name: str
    device_type: str
    backed_up: bool
    created_at: str


@strawberry.type
class UserMeType:
    id: str
    email: str
    is_admin: bool
    totp_enabled: bool
    preferred_currency: str
    registration_mode: str
    profile: PersonProfileType
    passkeys: list[PasskeyInfoType]


@strawberry.type
class PaystubLineItemType:
    id: str
    category: str
    canonical_type: str
    raw_label: str
    current_cents: int
    ytd_cents: int | None


@strawberry.type
class PaystubType:
    id: str
    person_id: str
    employment_id: str
    employer_name: str
    document_id: str | None
    source: str
    pay_date: date
    period_start: date | None
    period_end: date | None
    currency: str
    gross_cents: int
    net_cents: int
    total_taxes_cents: int
    pre_tax_deductions_cents: int
    post_tax_deductions_cents: int
    employer_benefits_cents: int
    hours_worked: float | None
    extracted_employee_name: str | None
    is_imputed: bool
    review_status: str
    validation_notes: JSON
    line_items: list[PaystubLineItemType]


@strawberry.type
class W2FormType:
    id: str
    person_id: str
    employment_id: str
    document_id: str | None
    tax_year: int
    employer_ein: str | None
    employer_name: str
    employee_name_extracted: str | None
    currency: str
    box1_wages_cents: int
    box2_fed_tax_cents: int
    box3_ss_wages_cents: int
    box4_ss_tax_cents: int
    box5_medicare_wages_cents: int
    box6_medicare_tax_cents: int
    box12_items: JSON
    box14_items: JSON
    state_local_items: JSON
    review_status: str
    audit_status: str
    audit_summary: JSON


@strawberry.type
class TaxYearSettlementType:
    id: str
    person_id: str
    tax_year: int
    filing_status: str
    partner_person_id: str | None
    federal_settlement_cents: int
    state_settlement_cents: int
    local_settlement_cents: int
    notes: str | None


@strawberry.type
class AccountShareType:
    id: str
    owner_user_id: str
    owner_email: str
    owner_display_name: str
    grantee_user_id: str | None
    grantee_email: str | None
    invited_email: str | None
    scope: str
    status: str
    created_at: str
    accepted_at: str | None
    revoked_at: str | None


@strawberry.type
class InviteLinkPayload:
    id: str
    token: str
    url: str


@strawberry.type
class ProviderSyncJobType:
    id: str
    status: str
    mfa_prompt_hint: str | None
    stubs_downloaded: int
    w2s_downloaded: int
    log_messages: list[str]
    started_at: str
    finished_at: str | None


@strawberry.type
class ProviderConnectionType:
    id: str
    employment_id: str
    employer_name: str
    provider_key: str
    display_label: str
    auth_mode: str
    sync_schedule_cron: str | None
    status: str
    last_synced_at: str | None
    last_error: str | None
    recent_jobs: list[ProviderSyncJobType]


@strawberry.type
class MetroRppType:
    msa_code: str
    msa_name: str
    state_code: str
    rpp_all_items: float


@strawberry.type
class EconomicReferenceType:
    latest_cpi_month: str
    cpi_months: list[str]
    metros: list[MetroRppType]


@strawberry.type
class PeriodCompPointType:
    period: str
    gross_cents: int
    net_cents: int
    base_cents: int
    bonus_cents: int
    equity_cents: int
    other_earnings_cents: int
    taxes_cents: int
    healthcare_ee_cents: int
    retirement_ee_cents: int
    employer_benefits_cents: int
    has_imputed: bool


@strawberry.type
class AnnualTaxSummaryType:
    tax_year: int
    gross_cents: int
    fed_withheld_cents: int
    state_withheld_cents: int
    local_withheld_cents: int
    fica_cents: int
    sdi_pfml_cents: int
    total_withheld_cents: int
    settlement_adjustment_cents: int
    total_settled_tax_cents: int
    withheld_effective_rate_pct: float
    settled_effective_rate_pct: float
    has_settlement: bool


@strawberry.type
class SankeyLinkType:
    source: str
    target: str
    value_cents: int


@strawberry.type
class CompensationAnalyticsType:
    adjustment_mode: str
    target_cpi_month: str
    target_col_msa_code: str
    person_ids: list[str]
    paystub_count: int
    imputed_paystub_count: int
    total_compensation_cents: int
    gross_pay_cents: int
    net_pay_cents: int
    total_taxes_withheld_cents: int
    total_taxes_settled_cents: int
    healthcare_employee_cents: int
    healthcare_employer_cents: int
    retirement_and_savings_cents: int
    employer_match_and_hsa_cents: int
    savings_rate_pct: float
    timeline: list[PeriodCompPointType]
    annual_taxes: list[AnnualTaxSummaryType]
    sankey_links: list[SankeyLinkType]


@strawberry.type
class TotpSetupPayload:
    secret: str
    otpauth_uri: str


@strawberry.type
class LiveEventType:
    event: str
    payload: JSON


# ==============================================================================
# Input Types
# ==============================================================================


@strawberry.input
class LineItemInput:
    category: str
    canonical_type: str
    raw_label: str
    current_cents: int
    ytd_cents: int | None = None


@strawberry.input
class Box12Input:
    code: str
    amount_cents: int


@strawberry.input
class Box14Input:
    label: str
    amount_cents: int
    canonical_type: str = "OTHER_PRE_TAX"


@strawberry.input
class StateW2Input:
    state: str
    state_wages_cents: int
    state_tax_cents: int
    locality: str | None = None
    local_wages_cents: int = 0
    local_tax_cents: int = 0


# ==============================================================================
# Mapping Helpers
# ==============================================================================


def _map_person(p: Any) -> PersonProfileType:
    return PersonProfileType(
        id=p.id,
        user_id=p.user_id,
        display_name=p.display_name,
        default_col_msa_code=p.default_col_msa_code,
        legal_names=[
            LegalNameType(
                id=ln.id,
                full_name=ln.full_name,
                kind=ln.kind,
                effective_from=ln.effective_from,
                effective_to=ln.effective_to,
                grace_days=ln.grace_days,
            )
            for ln in p.legal_names
        ],
        residence_periods=[
            ResidencePeriodType(
                id=rp.id,
                city=rp.city,
                state_code=rp.state_code,
                postal_code=rp.postal_code,
                country_code=rp.country_code,
                msa_code=rp.msa_code,
                msa_name=rp.msa_name,
                effective_from=rp.effective_from,
                effective_to=rp.effective_to,
            )
            for rp in p.residence_periods
        ],
        employments=[
            EmploymentType(
                id=e.id,
                person_id=e.person_id,
                employer_name=e.employer_name,
                employer_ein=e.employer_ein,
                job_title=e.job_title,
                pay_frequency=e.pay_frequency,
                work_city=e.work_city,
                work_state=e.work_state,
                currency=e.currency,
                start_date=e.start_date,
                end_date=e.end_date,
            )
            for e in p.employments
        ],
    )


def _map_paystub(s: Paystub, employer_name: str) -> PaystubType:
    return PaystubType(
        id=s.id,
        person_id=s.person_id,
        employment_id=s.employment_id,
        employer_name=employer_name,
        document_id=s.document_id,
        source=s.source,
        pay_date=s.pay_date,
        period_start=s.period_start,
        period_end=s.period_end,
        currency=s.currency,
        gross_cents=s.gross_cents,
        net_cents=s.net_cents,
        total_taxes_cents=s.total_taxes_cents,
        pre_tax_deductions_cents=s.pre_tax_deductions_cents,
        post_tax_deductions_cents=s.post_tax_deductions_cents,
        employer_benefits_cents=s.employer_benefits_cents,
        hours_worked=s.hours_worked,
        extracted_employee_name=s.extracted_employee_name,
        is_imputed=s.is_imputed,
        review_status=s.review_status,
        validation_notes=cast(JSON, s.validation_notes_json),
        line_items=[
            PaystubLineItemType(
                id=li.id,
                category=li.category,
                canonical_type=li.canonical_type,
                raw_label=li.raw_label,
                current_cents=li.current_cents,
                ytd_cents=li.ytd_cents,
            )
            for li in s.line_items
        ],
    )


def _map_w2(w: W2Form) -> W2FormType:
    return W2FormType(
        id=w.id,
        person_id=w.person_id,
        employment_id=w.employment_id,
        document_id=w.document_id,
        tax_year=w.tax_year,
        employer_ein=w.employer_ein,
        employer_name=w.employer_name,
        employee_name_extracted=w.employee_name_extracted,
        currency=w.currency,
        box1_wages_cents=w.box1_wages_cents,
        box2_fed_tax_cents=w.box2_fed_tax_cents,
        box3_ss_wages_cents=w.box3_ss_wages_cents,
        box4_ss_tax_cents=w.box4_ss_tax_cents,
        box5_medicare_wages_cents=w.box5_medicare_wages_cents,
        box6_medicare_tax_cents=w.box6_medicare_tax_cents,
        box12_items=cast(JSON, w.box12_items_json),
        box14_items=cast(JSON, w.box14_items_json),
        state_local_items=cast(JSON, w.state_local_items_json),
        review_status=w.review_status,
        audit_status=w.audit_status,
        audit_summary=cast(JSON, w.audit_summary_json),
    )


# ==============================================================================
# Root Query
# ==============================================================================


@strawberry.type
class Query:
    @strawberry.field
    async def registration_config(self) -> str:
        return get_settings().registration_mode

    @strawberry.field
    async def me(self, info: Info[dict[str, Any], None]) -> UserMeType | None:
        user: User | None = info.context.get("user")
        if user is None:
            return None
        async with get_rls_session(user.id) as session:
            accessible = await list_accessible_persons(session, user_id=user.id)
            own = next(ap.person for ap in accessible if ap.access_role == "OWNER")
            pks = (await session.scalars(select(PasskeyCredential).where(PasskeyCredential.user_id == user.id))).all()
            return UserMeType(
                id=user.id,
                email=user.email,
                is_admin=user.is_admin,
                totp_enabled=user.totp_enabled,
                preferred_currency=user.preferred_currency,
                registration_mode=get_settings().registration_mode,
                profile=_map_person(own),
                passkeys=[
                    PasskeyInfoType(
                        id=pk.id,
                        name=pk.name,
                        device_type=pk.credential_device_type,
                        backed_up=pk.credential_backed_up,
                        created_at=pk.created_at.isoformat(),
                    )
                    for pk in pks
                ],
            )

    @strawberry.field
    async def accessible_persons(self, info: Info[dict[str, Any], None]) -> list[AccessiblePersonType]:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            items = await list_accessible_persons(session, user_id=user.id)
            return [
                AccessiblePersonType(
                    access_role=ap.access_role,
                    share_id=ap.share_id,
                    person=_map_person(ap.person),
                )
                for ap in items
            ]

    @strawberry.field
    async def paystubs(
        self,
        info: Info[dict[str, Any], None],
        person_ids: list[str] | None = None,
        review_status: str | None = None,
        include_imputed: bool = True,
        year: int | None = None,
    ) -> list[PaystubType]:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            if person_ids:
                for pid in person_ids:
                    await require_person_access(session, user_id=user.id, person_id=pid)
                pids = person_ids
            else:
                aps = await list_accessible_persons(session, user_id=user.id)
                pids = [a.person.id for a in aps]

            stmt = (
                select(Paystub)
                .options(selectinload(Paystub.line_items))
                .where(Paystub.person_id.in_(pids))
                .order_by(Paystub.pay_date.desc())
            )
            if review_status:
                stmt = stmt.where(Paystub.review_status == review_status)
            if not include_imputed:
                stmt = stmt.where(Paystub.is_imputed.is_(False))
            rows = (await session.scalars(stmt)).all()
            if year is not None:
                rows = [r for r in rows if r.pay_date.year == year]

            emp_rows = (await session.scalars(select(Employment).where(Employment.person_id.in_(pids)))).all()
            emp_names = {e.id: e.employer_name for e in emp_rows}
            return [_map_paystub(r, emp_names.get(r.employment_id, r.extracted_employer_name or "Job")) for r in rows]

    @strawberry.field
    async def w2_forms(
        self,
        info: Info[dict[str, Any], None],
        person_ids: list[str] | None = None,
    ) -> list[W2FormType]:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            if person_ids:
                for pid in person_ids:
                    await require_person_access(session, user_id=user.id, person_id=pid)
                pids = person_ids
            else:
                aps = await list_accessible_persons(session, user_id=user.id)
                pids = [a.person.id for a in aps]
            rows = (
                await session.scalars(select(W2Form).where(W2Form.person_id.in_(pids)).order_by(W2Form.tax_year.desc()))
            ).all()
            return [_map_w2(w) for w in rows]

    @strawberry.field
    async def tax_year_settlements(
        self,
        info: Info[dict[str, Any], None],
        person_ids: list[str] | None = None,
    ) -> list[TaxYearSettlementType]:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            if person_ids:
                for pid in person_ids:
                    await require_person_access(session, user_id=user.id, person_id=pid)
                pids = person_ids
            else:
                aps = await list_accessible_persons(session, user_id=user.id)
                pids = [a.person.id for a in aps]
            rows = (
                await session.scalars(
                    select(TaxYearSettlement)
                    .where(TaxYearSettlement.person_id.in_(pids))
                    .order_by(TaxYearSettlement.tax_year.desc())
                )
            ).all()
            return [
                TaxYearSettlementType(
                    id=r.id,
                    person_id=r.person_id,
                    tax_year=r.tax_year,
                    filing_status=r.filing_status,
                    partner_person_id=r.partner_person_id,
                    federal_settlement_cents=r.federal_settlement_cents,
                    state_settlement_cents=r.state_settlement_cents,
                    local_settlement_cents=r.local_settlement_cents,
                    notes=r.notes,
                )
                for r in rows
            ]

    @strawberry.field
    async def account_shares(self, info: Info[dict[str, Any], None]) -> list[AccountShareType]:
        user = _require_user(info)
        async with get_rls_session(system_bypass=True) as session:
            shares = (
                await session.scalars(
                    select(AccountShare)
                    .where(
                        or_(
                            AccountShare.owner_user_id == user.id,
                            AccountShare.grantee_user_id == user.id,
                            AccountShare.invited_email == user.email,
                        )
                    )
                    .order_by(AccountShare.created_at.desc())
                )
            ).all()
            uids = {s.owner_user_id for s in shares} | {s.grantee_user_id for s in shares if s.grantee_user_id}
            users_map: dict[str, User] = {}
            if uids:
                u_rows = (
                    await session.scalars(select(User).options(selectinload(User.profile)).where(User.id.in_(uids)))
                ).all()
                users_map = {u.id: u for u in u_rows}

            result: list[AccountShareType] = []
            for s in shares:
                owner = users_map.get(s.owner_user_id)
                grantee = users_map.get(s.grantee_user_id) if s.grantee_user_id else None
                result.append(
                    AccountShareType(
                        id=s.id,
                        owner_user_id=s.owner_user_id,
                        owner_email=owner.email if owner else "",
                        owner_display_name=(owner.profile.display_name if owner and owner.profile else "Account"),
                        grantee_user_id=s.grantee_user_id,
                        grantee_email=grantee.email if grantee else None,
                        invited_email=s.invited_email,
                        scope=s.scope,
                        status=s.status,
                        created_at=s.created_at.isoformat(),
                        accepted_at=s.accepted_at.isoformat() if s.accepted_at else None,
                        revoked_at=s.revoked_at.isoformat() if s.revoked_at else None,
                    )
                )
            return result

    @strawberry.field
    async def provider_connections(self, info: Info[dict[str, Any], None]) -> list[ProviderConnectionType]:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            conns = (
                await session.scalars(
                    select(ProviderConnection)
                    .where(ProviderConnection.owner_user_id == user.id)
                    .order_by(ProviderConnection.created_at.desc())
                )
            ).all()
            out: list[ProviderConnectionType] = []
            for c in conns:
                emp = await session.scalar(select(Employment).where(Employment.id == c.employment_id))
                jobs = (
                    await session.scalars(
                        select(ProviderSyncJob)
                        .where(ProviderSyncJob.connection_id == c.id)
                        .order_by(ProviderSyncJob.started_at.desc())
                        .limit(5)
                    )
                ).all()
                out.append(
                    ProviderConnectionType(
                        id=c.id,
                        employment_id=c.employment_id,
                        employer_name=emp.employer_name if emp else "Employer",
                        provider_key=c.provider_key,
                        display_label=c.display_label,
                        auth_mode=c.auth_mode,
                        sync_schedule_cron=c.sync_schedule_cron,
                        status=c.status,
                        last_synced_at=c.last_synced_at.isoformat() if c.last_synced_at else None,
                        last_error=c.last_error,
                        recent_jobs=[
                            ProviderSyncJobType(
                                id=j.id,
                                status=j.status,
                                mfa_prompt_hint=j.mfa_prompt_hint,
                                stubs_downloaded=j.stubs_downloaded,
                                w2s_downloaded=j.w2s_downloaded,
                                log_messages=list(j.log_messages_json or []),
                                started_at=j.started_at.isoformat(),
                                finished_at=j.finished_at.isoformat() if j.finished_at else None,
                            )
                            for j in jobs
                        ],
                    )
                )
            return out

    @strawberry.field
    async def economic_reference(self, info: Info[dict[str, Any], None]) -> EconomicReferenceType:
        _require_user(info)
        async with get_rls_session(system_bypass=True) as session:
            await ensure_economic_seed_data(session)
            cpi_months = sorted((await session.scalars(select(EconomicCpiMonthly.year_month))).all())
            metros = (
                await session.scalars(select(EconomicRegionalRpp).order_by(EconomicRegionalRpp.msa_name.asc()))
            ).all()
            return EconomicReferenceType(
                latest_cpi_month=cpi_months[-1] if cpi_months else "2026-12",
                cpi_months=cpi_months,
                metros=[
                    MetroRppType(
                        msa_code=m.msa_code,
                        msa_name=m.msa_name,
                        state_code=m.state_code,
                        rpp_all_items=m.rpp_all_items,
                    )
                    for m in metros
                ],
            )

    @strawberry.field
    async def compensation_analytics(
        self,
        info: Info[dict[str, Any], None],
        person_ids: list[str] | None = None,
        adjustment_mode: str = "NOMINAL",
        target_cpi_month: str | None = None,
        target_col_msa_code: str | None = None,
        include_imputed: bool = True,
        year_filter: int | None = None,
        granularity: str = "MONTHLY",
    ) -> CompensationAnalyticsType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            rep = await compute_compensation_analytics(
                session,
                user_id=user.id,
                person_ids=person_ids,
                adjustment_mode=adjustment_mode,
                target_cpi_month=target_cpi_month,
                target_col_msa_code=target_col_msa_code,
                include_imputed=include_imputed,
                year_filter=year_filter,
                granularity=granularity,
            )
            return CompensationAnalyticsType(
                adjustment_mode=rep.adjustment_mode,
                target_cpi_month=rep.target_cpi_month,
                target_col_msa_code=rep.target_col_msa_code,
                person_ids=rep.person_ids,
                paystub_count=rep.paystub_count,
                imputed_paystub_count=rep.imputed_paystub_count,
                total_compensation_cents=rep.total_compensation_cents,
                gross_pay_cents=rep.gross_pay_cents,
                net_pay_cents=rep.net_pay_cents,
                total_taxes_withheld_cents=rep.total_taxes_withheld_cents,
                total_taxes_settled_cents=rep.total_taxes_settled_cents,
                healthcare_employee_cents=rep.healthcare_employee_cents,
                healthcare_employer_cents=rep.healthcare_employer_cents,
                retirement_and_savings_cents=rep.retirement_and_savings_cents,
                employer_match_and_hsa_cents=rep.employer_match_and_hsa_cents,
                savings_rate_pct=rep.savings_rate_pct,
                timeline=[
                    PeriodCompPointType(
                        period=t.period,
                        gross_cents=t.gross_cents,
                        net_cents=t.net_cents,
                        base_cents=t.base_cents,
                        bonus_cents=t.bonus_cents,
                        equity_cents=t.equity_cents,
                        other_earnings_cents=t.other_earnings_cents,
                        taxes_cents=t.taxes_cents,
                        healthcare_ee_cents=t.healthcare_ee_cents,
                        retirement_ee_cents=t.retirement_ee_cents,
                        employer_benefits_cents=t.employer_benefits_cents,
                        has_imputed=t.has_imputed,
                    )
                    for t in rep.timeline
                ],
                annual_taxes=[
                    AnnualTaxSummaryType(
                        tax_year=a.tax_year,
                        gross_cents=a.gross_cents,
                        fed_withheld_cents=a.fed_withheld_cents,
                        state_withheld_cents=a.state_withheld_cents,
                        local_withheld_cents=a.local_withheld_cents,
                        fica_cents=a.fica_cents,
                        sdi_pfml_cents=a.sdi_pfml_cents,
                        total_withheld_cents=a.total_withheld_cents,
                        settlement_adjustment_cents=a.settlement_adjustment_cents,
                        total_settled_tax_cents=a.total_settled_tax_cents,
                        withheld_effective_rate_pct=a.withheld_effective_rate_pct,
                        settled_effective_rate_pct=a.settled_effective_rate_pct,
                        has_settlement=a.has_settlement,
                    )
                    for a in rep.annual_taxes
                ],
                sankey_links=[
                    SankeyLinkType(source=lnk.source, target=lnk.target, value_cents=lnk.value_cents)
                    for lnk in rep.sankey_links
                ],
            )


# ==============================================================================
# Root Mutation
# ==============================================================================


@strawberry.type
class Mutation:
    @strawberry.mutation
    async def add_legal_name(
        self,
        info: Info[dict[str, Any], None],
        person_id: str,
        full_name: str,
        kind: str = "MARRIED",
        effective_from: date | None = None,
        effective_to: date | None = None,
        grace_days: int = 90,
    ) -> LegalNameType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            await require_person_access(session, user_id=user.id, person_id=person_id, min_level="COLLABORATOR")
            ln = LegalName(
                person_id=person_id,
                full_name=full_name.strip(),
                normalized_name=normalize_person_name(full_name),
                kind=kind,
                effective_from=effective_from,
                effective_to=effective_to,
                grace_days=grace_days,
            )
            session.add(ln)
            await session.flush()
            return LegalNameType(
                id=ln.id,
                full_name=ln.full_name,
                kind=ln.kind,
                effective_from=ln.effective_from,
                effective_to=ln.effective_to,
                grace_days=ln.grace_days,
            )

    @strawberry.mutation
    async def delete_legal_name(self, info: Info[dict[str, Any], None], legal_name_id: str) -> bool:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            ln = await session.scalar(select(LegalName).where(LegalName.id == legal_name_id))
            if ln is None:
                return False
            await require_person_access(session, user_id=user.id, person_id=ln.person_id, min_level="OWNER")
            await session.delete(ln)
            return True

    @strawberry.mutation
    async def add_residence_period(
        self,
        info: Info[dict[str, Any], None],
        person_id: str,
        city: str,
        state_code: str,
        effective_from: date,
        effective_to: date | None = None,
        postal_code: str | None = None,
        msa_code: str | None = None,
    ) -> ResidencePeriodType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            await require_person_access(session, user_id=user.id, person_id=person_id, min_level="COLLABORATOR")
            await ensure_economic_seed_data(session)
            if msa_code:
                rpp_row = await session.scalar(
                    select(EconomicRegionalRpp).where(EconomicRegionalRpp.msa_code == msa_code)
                )
                resolved_code = msa_code
                resolved_name = rpp_row.msa_name if rpp_row else f"{city}, {state_code}"
            else:
                resolved_code, resolved_name = resolve_msa_for_location(
                    postal_code=postal_code, city=city, state_code=state_code
                )
            rp = ResidencePeriod(
                person_id=person_id,
                city=city.strip(),
                state_code=state_code.strip().upper(),
                postal_code=postal_code.strip() if postal_code else None,
                msa_code=resolved_code,
                msa_name=resolved_name,
                effective_from=effective_from,
                effective_to=effective_to,
            )
            session.add(rp)
            await session.flush()
            return ResidencePeriodType(
                id=rp.id,
                city=rp.city,
                state_code=rp.state_code,
                postal_code=rp.postal_code,
                country_code=rp.country_code,
                msa_code=rp.msa_code,
                msa_name=rp.msa_name,
                effective_from=rp.effective_from,
                effective_to=rp.effective_to,
            )

    @strawberry.mutation
    async def upsert_employment(
        self,
        info: Info[dict[str, Any], None],
        person_id: str,
        employer_name: str,
        start_date: date,
        employment_id: str | None = None,
        employer_ein: str | None = None,
        job_title: str | None = None,
        pay_frequency: str = "SEMIMONTHLY",
        work_city: str | None = None,
        work_state: str | None = None,
        end_date: date | None = None,
    ) -> EmploymentType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            await require_person_access(session, user_id=user.id, person_id=person_id, min_level="COLLABORATOR")
            if employment_id:
                emp = await session.scalar(
                    select(Employment).where(Employment.id == employment_id, Employment.person_id == person_id)
                )
                if emp is None:
                    raise ValueError("Employment record not found.")
                emp.employer_name = employer_name.strip()
                emp.employer_ein = employer_ein.strip() if employer_ein else None
                emp.job_title = job_title.strip() if job_title else None
                emp.pay_frequency = pay_frequency
                emp.work_city = work_city
                emp.work_state = work_state
                emp.start_date = start_date
                emp.end_date = end_date
            else:
                emp = Employment(
                    person_id=person_id,
                    employer_name=employer_name.strip(),
                    employer_ein=employer_ein.strip() if employer_ein else None,
                    job_title=job_title.strip() if job_title else None,
                    pay_frequency=pay_frequency,
                    work_city=work_city,
                    work_state=work_state,
                    start_date=start_date,
                    end_date=end_date,
                )
                session.add(emp)
            await session.flush()
            return EmploymentType(
                id=emp.id,
                person_id=emp.person_id,
                employer_name=emp.employer_name,
                employer_ein=emp.employer_ein,
                job_title=emp.job_title,
                pay_frequency=emp.pay_frequency,
                work_city=emp.work_city,
                work_state=emp.work_state,
                currency=emp.currency,
                start_date=emp.start_date,
                end_date=emp.end_date,
            )

    @strawberry.mutation
    async def create_signup_invite(
        self, info: Info[dict[str, Any], None], invited_email: str | None = None
    ) -> InviteLinkPayload:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            inv, raw_code, url = await create_signup_invite_link(session, creator=user, invited_email=invited_email)
            return InviteLinkPayload(id=inv.id, token=raw_code, url=url)

    @strawberry.mutation
    async def create_account_share_invite(
        self,
        info: Info[dict[str, Any], None],
        scope: str = "ANALYTICS_READ",
        invited_email: str | None = None,
    ) -> InviteLinkPayload:
        user = _require_user(info)
        async with get_rls_session(system_bypass=True) as session:
            share, raw_token, url = await create_share_invite(
                session, owner=user, scope=scope, invited_email=invited_email
            )
            return InviteLinkPayload(id=share.id, token=raw_token, url=url)

    @strawberry.mutation
    async def accept_account_share_invite(
        self,
        info: Info[dict[str, Any], None],
        token: str | None = None,
        share_id: str | None = None,
        share_back_scope: str | None = None,
    ) -> bool:
        user = _require_user(info)
        async with get_rls_session(system_bypass=True) as session:
            await accept_share_invite(
                session,
                grantee=user,
                raw_token=token,
                share_id=share_id,
                share_back_scope=share_back_scope,
            )
            return True

    @strawberry.mutation
    async def revoke_account_share(self, info: Info[dict[str, Any], None], share_id: str) -> bool:
        user = _require_user(info)
        async with get_rls_session(system_bypass=True) as session:
            await revoke_account_share(session, actor=user, share_id=share_id)
            return True

    @strawberry.mutation
    async def approve_paystub_review(
        self,
        info: Info[dict[str, Any], None],
        paystub_id: str,
        pay_date: date | None = None,
        gross_cents: int | None = None,
        net_cents: int | None = None,
        line_items: list[LineItemInput] | None = None,
        add_extracted_name_as_legal: bool = False,
        legal_name_kind: str = "ALIAS",
    ) -> PaystubType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            stub = await session.scalar(select(Paystub).where(Paystub.id == paystub_id))
            if stub is None:
                raise ValueError("Paystub not found.")
            await require_person_access(session, user_id=user.id, person_id=stub.person_id, min_level="COLLABORATOR")
            converted_items = (
                [
                    ExtractedLineItem(
                        category=i.category,
                        canonical_type=i.canonical_type,
                        raw_label=i.raw_label,
                        current_cents=i.current_cents,
                        ytd_cents=i.ytd_cents,
                    )
                    for i in line_items
                ]
                if line_items is not None
                else None
            )
            updated = await approve_and_update_paystub(
                session,
                paystub_id=paystub_id,
                pay_date=pay_date,
                gross_cents=gross_cents,
                net_cents=net_cents,
                line_items=converted_items,
                add_extracted_name_as_legal=add_extracted_name_as_legal,
                legal_name_kind=legal_name_kind,
            )
            refreshed = await session.scalar(
                select(Paystub).options(selectinload(Paystub.line_items)).where(Paystub.id == updated.id)
            )
            emp = await session.scalar(select(Employment).where(Employment.id == updated.employment_id))
            assert refreshed is not None
            return _map_paystub(refreshed, emp.employer_name if emp else "Employer")

    @strawberry.mutation
    async def delete_paystub(self, info: Info[dict[str, Any], None], paystub_id: str) -> bool:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            stub = await session.scalar(select(Paystub).where(Paystub.id == paystub_id))
            if stub is None:
                return False
            await require_person_access(session, user_id=user.id, person_id=stub.person_id, min_level="COLLABORATOR")
            person_id, emp_id, yr = stub.person_id, stub.employment_id, stub.pay_date.year
            doc_id = stub.document_id
            await session.delete(stub)
            if doc_id:
                doc = await session.scalar(select(Document).where(Document.id == doc_id))
                if doc:
                    await session.delete(doc)
            await session.flush()
            from app.services.w2_engine import reconcile_existing_w2_for_year

            await reconcile_existing_w2_for_year(session, person_id=person_id, employment_id=emp_id, tax_year=yr)
            return True

    @strawberry.mutation
    async def upsert_manual_w2(
        self,
        info: Info[dict[str, Any], None],
        person_id: str,
        employment_id: str,
        tax_year: int,
        box1_wages_cents: int,
        box2_fed_tax_cents: int,
        box3_ss_wages_cents: int,
        box4_ss_tax_cents: int,
        box5_medicare_wages_cents: int,
        box6_medicare_tax_cents: int,
        box12_items: list[Box12Input] | None = None,
        box14_items: list[Box14Input] | None = None,
        state_local_items: list[StateW2Input] | None = None,
    ) -> W2FormType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            person = await require_person_access(
                session, user_id=user.id, person_id=person_id, min_level="COLLABORATOR"
            )
            emp = await session.scalar(
                select(Employment).where(Employment.id == employment_id, Employment.person_id == person.id)
            )
            if emp is None:
                raise ValueError("Employment not found for this person.")

            extracted = ExtractedW2Data(
                tax_year=tax_year,
                employer_name=emp.employer_name,
                employer_ein=emp.employer_ein,
                employee_name=person.display_name,
                box1_wages_cents=box1_wages_cents,
                box2_fed_tax_cents=box2_fed_tax_cents,
                box3_ss_wages_cents=box3_ss_wages_cents,
                box4_ss_tax_cents=box4_ss_tax_cents,
                box5_medicare_wages_cents=box5_medicare_wages_cents,
                box6_medicare_tax_cents=box6_medicare_tax_cents,
                box12_items=[
                    {"code": b.code.upper().strip(), "amount_cents": b.amount_cents} for b in (box12_items or [])
                ],
                box14_items=[
                    {
                        "label": b.label.strip(),
                        "amount_cents": b.amount_cents,
                        "canonical_type": b.canonical_type,
                    }
                    for b in (box14_items or [])
                ],
                state_local_items=[
                    {
                        "state": s.state.upper().strip(),
                        "state_wages_cents": s.state_wages_cents,
                        "state_tax_cents": s.state_tax_cents,
                        "locality": s.locality,
                        "local_wages_cents": s.local_wages_cents,
                        "local_tax_cents": s.local_tax_cents,
                    }
                    for s in (state_local_items or [])
                ],
            )
            w2 = await upsert_w2_and_reconcile(
                session,
                person=person,
                employment=emp,
                extracted=extracted,
                skip_name_validation=True,
            )
            return _map_w2(w2)

    @strawberry.mutation
    async def upsert_tax_year_settlement(
        self,
        info: Info[dict[str, Any], None],
        person_id: str,
        tax_year: int,
        filing_status: str = "SINGLE",
        partner_person_id: str | None = None,
        federal_settlement_cents: int = 0,
        state_settlement_cents: int = 0,
        local_settlement_cents: int = 0,
        notes: str | None = None,
    ) -> TaxYearSettlementType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            await require_person_access(session, user_id=user.id, person_id=person_id, min_level="COLLABORATOR")
            existing = await session.scalar(
                select(TaxYearSettlement).where(
                    TaxYearSettlement.person_id == person_id,
                    TaxYearSettlement.tax_year == tax_year,
                )
            )
            if existing is None:
                st = TaxYearSettlement(
                    person_id=person_id,
                    tax_year=tax_year,
                    filing_status=filing_status,
                    partner_person_id=partner_person_id,
                    federal_settlement_cents=federal_settlement_cents,
                    state_settlement_cents=state_settlement_cents,
                    local_settlement_cents=local_settlement_cents,
                    notes=notes,
                )
                session.add(st)
            else:
                st = existing
                st.filing_status = filing_status
                st.partner_person_id = partner_person_id
                st.federal_settlement_cents = federal_settlement_cents
                st.state_settlement_cents = state_settlement_cents
                st.local_settlement_cents = local_settlement_cents
                st.notes = notes
            await session.flush()
            return TaxYearSettlementType(
                id=st.id,
                person_id=st.person_id,
                tax_year=st.tax_year,
                filing_status=st.filing_status,
                partner_person_id=st.partner_person_id,
                federal_settlement_cents=st.federal_settlement_cents,
                state_settlement_cents=st.state_settlement_cents,
                local_settlement_cents=st.local_settlement_cents,
                notes=st.notes,
            )

    @strawberry.mutation
    async def create_provider_connection(
        self,
        info: Info[dict[str, Any], None],
        employment_id: str,
        provider_key: str,
        display_label: str,
        auth_mode: str = "CREDENTIALS_TOTP",
        username: str | None = None,
        password: str | None = None,
        totp_secret: str | None = None,
        company_code: str | None = None,
        sync_schedule_cron: str | None = "15 3 * * 1",
    ) -> ProviderConnectionType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            emp = await session.scalar(select(Employment).where(Employment.id == employment_id))
            if emp is None:
                raise ValueError("Employment not found.")
            await require_person_access(session, user_id=user.id, person_id=emp.person_id, min_level="OWNER")
            conn_id = new_id()
            wrapped_dek, enc_creds = create_connection_secrets(
                owner_user_id=user.id,
                connection_id=conn_id,
                username=username,
                password=password,
                totp_secret=totp_secret,
                company_code=company_code,
            )
            conn = ProviderConnection(
                id=conn_id,
                owner_user_id=user.id,
                employment_id=emp.id,
                provider_key=provider_key.upper().strip(),
                display_label=display_label.strip(),
                auth_mode=auth_mode,
                wrapped_connection_dek=wrapped_dek,
                encrypted_credentials_b64=enc_creds,
                sync_schedule_cron=sync_schedule_cron,
            )
            session.add(conn)
            await session.flush()
            return ProviderConnectionType(
                id=conn.id,
                employment_id=conn.employment_id,
                employer_name=emp.employer_name,
                provider_key=conn.provider_key,
                display_label=conn.display_label,
                auth_mode=conn.auth_mode,
                sync_schedule_cron=conn.sync_schedule_cron,
                status=conn.status,
                last_synced_at=None,
                last_error=None,
                recent_jobs=[],
            )

    @strawberry.mutation
    async def delete_provider_connection(self, info: Info[dict[str, Any], None], connection_id: str) -> bool:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            conn = await session.scalar(
                select(ProviderConnection).where(
                    ProviderConnection.id == connection_id,
                    ProviderConnection.owner_user_id == user.id,
                )
            )
            if conn is None:
                return False
            await session.delete(conn)
            return True

    @strawberry.mutation
    async def trigger_provider_sync(self, info: Info[dict[str, Any], None], connection_id: str) -> ProviderSyncJobType:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            conn = await session.scalar(
                select(ProviderConnection).where(
                    ProviderConnection.id == connection_id,
                    ProviderConnection.owner_user_id == user.id,
                )
            )
            if conn is None:
                raise PermissionError("Payroll provider connection not found.")
            job = ProviderSyncJob(
                connection_id=conn.id,
                owner_user_id=user.id,
                status="QUEUED",
                log_messages_json=["Sync job queued on worker-playwright."],
            )
            session.add(job)
            conn.status = "SYNCING"
            await session.flush()
            job_id = job.id
            started_iso = job.started_at.isoformat()

        await dispatch_provider_sync(job_id)
        return ProviderSyncJobType(
            id=job_id,
            status="QUEUED",
            mfa_prompt_hint=None,
            stubs_downloaded=0,
            w2s_downloaded=0,
            log_messages=["Sync job queued on worker-playwright."],
            started_at=started_iso,
            finished_at=None,
        )

    @strawberry.mutation
    async def submit_sync_mfa(self, info: Info[dict[str, Any], None], job_id: str, code: str) -> bool:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            job = await session.scalar(
                select(ProviderSyncJob).where(
                    ProviderSyncJob.id == job_id,
                    ProviderSyncJob.owner_user_id == user.id,
                )
            )
            if job is None:
                raise PermissionError("Sync job not found.")
        await submit_mfa_code_for_job(job_id=job_id, code=code)
        return True

    @strawberry.mutation
    async def begin_totp_enrollment(self, info: Info[dict[str, Any], None]) -> TotpSetupPayload:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            db_user = await session.scalar(select(User).where(User.id == user.id))
            assert db_user is not None
            secret, uri = await generate_totp_Enrollment(session, db_user)
            return TotpSetupPayload(secret=secret, otpauth_uri=uri)

    @strawberry.mutation
    async def confirm_totp_enrollment_code(self, info: Info[dict[str, Any], None], code: str) -> bool:
        user = _require_user(info)
        async with get_rls_session(user.id) as session:
            db_user = await session.scalar(select(User).where(User.id == user.id))
            assert db_user is not None
            return await confirm_totp_enrollment(session, db_user, code)


# ==============================================================================
# Root Subscription (`graphql-ws`)
# ==============================================================================


@strawberry.type
class Subscription:
    @strawberry.subscription
    async def live_events(self, info: Info[dict[str, Any], None]) -> AsyncGenerator[LiveEventType, None]:
        user = _require_user(info)
        async for msg in event_broker.subscribe(f"user:{user.id}"):
            yield LiveEventType(event=str(msg.get("event", "UPDATE")), payload=cast(JSON, msg))


schema = strawberry.Schema(query=Query, mutation=Mutation, subscription=Subscription)
