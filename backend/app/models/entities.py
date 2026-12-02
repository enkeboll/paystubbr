from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.db import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(512), nullable=True)
    wrapped_user_dek: Mapped[str] = mapped_column(Text, nullable=False)
    totp_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    preferred_currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    profile: Mapped[PersonProfile] = relationship(
        "PersonProfile", back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PasskeyCredential(Base):
    __tablename__ = "passkey_credentials"

    id: Mapped[str] = mapped_column(String(512), primary_key=True)  # Base64URL credential ID
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    credential_public_key: Mapped[str] = mapped_column(Text, nullable=False)
    credential_device_type: Mapped[str] = mapped_column(String(32), default="multiDevice", nullable=False)
    credential_backed_up: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    aaguid: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="Passkey", nullable=False)
    transports_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    counter: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SignupInvite(Base):
    __tablename__ = "signup_invites"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    invited_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    redeemed_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PersonProfile(Base):
    """Strictly 1:1 with User login (`user_id` unique)."""

    __tablename__ = "person_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    ssn_last4_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_col_msa_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship("User", back_populates="profile")
    legal_names: Mapped[list[LegalName]] = relationship(
        "LegalName", back_populates="person", cascade="all, delete-orphan"
    )
    residence_periods: Mapped[list[ResidencePeriod]] = relationship(
        "ResidencePeriod", back_populates="person", cascade="all, delete-orphan"
    )
    employments: Mapped[list[Employment]] = relationship(
        "Employment", back_populates="person", cascade="all, delete-orphan"
    )


class LegalName(Base):
    __tablename__ = "legal_names"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), default="CURRENT", nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    grace_days: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    person: Mapped[PersonProfile] = relationship("PersonProfile", back_populates="legal_names")


class ResidencePeriod(Base):
    __tablename__ = "residence_periods"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    city: Mapped[str] = mapped_column(String(128), nullable=False)
    state_code: Mapped[str] = mapped_column(String(16), nullable=False)
    postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)
    msa_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    msa_name: Mapped[str] = mapped_column(String(200), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    person: Mapped[PersonProfile] = relationship("PersonProfile", back_populates="residence_periods")


class AccountShare(Base):
    """
    Directional sharing grant from `owner_user_id` to `grantee_user_id`.
    Either owner or grantee may revoke at any time.
    """

    __tablename__ = "account_shares"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    grantee_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    invited_email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    scope: Mapped[str] = mapped_column(
        String(32), default="ANALYTICS_READ", nullable=False
    )  # ANALYTICS_READ | FULL_READ | COLLABORATOR
    status: Mapped[str] = mapped_column(
        String(32), default="INVITED", nullable=False, index=True
    )  # INVITED | ACCEPTED | REVOKED
    invite_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class Employment(Base):
    __tablename__ = "employments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    employer_ein: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    pay_frequency: Mapped[str] = mapped_column(
        String(32), default="SEMIMONTHLY", nullable=False
    )  # WEEKLY | BIWEEKLY | SEMIMONTHLY | MONTHLY | ANNUAL
    work_city: Mapped[str | None] = mapped_column(String(128), nullable=True)
    work_state: Mapped[str | None] = mapped_column(String(16), nullable=True)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    person: Mapped[PersonProfile] = relationship("PersonProfile", back_populates="employments")


class EmployerLabelRule(Base):
    """User-learned mapping from an employer's raw paystub label to canonical category/type."""

    __tablename__ = "employer_label_rules"
    __table_args__ = (UniqueConstraint("employment_id", "raw_label_normalized", name="uq_employer_label_rule"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    employment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("employments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    raw_label_normalized: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    canonical_type: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("person_id", "sha256_hex", name="uq_person_document_sha256"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    uploaded_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), default="application/pdf", nullable=False)
    sha256_hex: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    doc_kind: Mapped[str] = mapped_column(String(32), default="PAYSTUB", nullable=False)
    vendor_detected: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_scanned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(32), default="QUEUED", nullable=False, index=True
    )  # QUEUED | PROCESSING | COMPLETED | FAILED
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Paystub(Base):
    __tablename__ = "paystubs"
    __table_args__ = (Index("ix_paystubs_person_paydate", "person_id", "pay_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("employments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    w2_source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("w2_forms.id", ondelete="CASCADE"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # DIGITAL_PDF | SCANNED_PDF | PROVIDER_SYNC | W2_IMPUTED | MANUAL
    pay_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)
    gross_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    net_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_taxes_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    pre_tax_deductions_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    post_tax_deductions_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    employer_benefits_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    hours_worked: Mapped[float | None] = mapped_column(Float, nullable=True)
    extracted_employee_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    extracted_employer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    extracted_address_zip: Mapped[str | None] = mapped_column(String(20), nullable=True)
    is_imputed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    review_status: Mapped[str] = mapped_column(
        String(32), default="VALID", nullable=False, index=True
    )  # VALID | NEEDS_REVIEW
    validation_notes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    line_items: Mapped[list[PaystubLineItem]] = relationship(
        "PaystubLineItem",
        back_populates="paystub",
        cascade="all, delete-orphan",
        order_by="PaystubLineItem.sort_order",
    )


class PaystubLineItem(Base):
    __tablename__ = "paystub_line_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    paystub_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("paystubs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # EARNING | TAX | PRE_TAX_DEDUCTION | POST_TAX_DEDUCTION | EMPLOYER_CONTRIBUTION
    canonical_type: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_label: Mapped[str] = mapped_column(String(255), nullable=False)
    current_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    ytd_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    paystub: Mapped[Paystub] = relationship("Paystub", back_populates="line_items")


class W2Form(Base):
    __tablename__ = "w2_forms"
    __table_args__ = (UniqueConstraint("person_id", "employment_id", "tax_year", name="uq_person_emp_w2_year"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("employments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    employer_ein: Mapped[str | None] = mapped_column(String(32), nullable=True)
    employer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    employee_name_extracted: Mapped[str | None] = mapped_column(String(255), nullable=True)
    employee_zip_extracted: Mapped[str | None] = mapped_column(String(20), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)

    box1_wages_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    box2_fed_tax_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    box3_ss_wages_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    box4_ss_tax_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    box5_medicare_wages_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    box6_medicare_tax_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    box12_items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    box14_items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    state_local_items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)

    review_status: Mapped[str] = mapped_column(String(32), default="VALID", nullable=False)
    validation_notes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    audit_status: Mapped[str] = mapped_column(
        String(32), default="IMPUTED_FULL_YEAR", nullable=False
    )  # IMPUTED_FULL_YEAR | IMPUTED_PARTIAL_GAP | RECONCILED | DISCREPANCY_ALERT
    audit_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaxYearSettlement(Base):
    """
    Optional year-end Form 1040 / State settlement adjustment:
    - positive `*_settlement_cents` = additional tax owed at filing
    - negative `*_settlement_cents` = tax refund received
    """

    __tablename__ = "tax_year_settlements"
    __table_args__ = (UniqueConstraint("person_id", "tax_year", name="uq_person_tax_settlement"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    filing_status: Mapped[str] = mapped_column(
        String(32), default="SINGLE", nullable=False
    )  # SINGLE | MARRIED_FILING_JOINTLY | MARRIED_FILING_SEPARATELY | HEAD_OF_HOUSEHOLD
    partner_person_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("person_profiles.id", ondelete="SET NULL"), nullable=True
    )
    federal_settlement_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    state_settlement_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    local_settlement_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EconomicCpiMonthly(Base):
    __tablename__ = "economic_cpi_monthly"

    year_month: Mapped[str] = mapped_column(String(7), primary_key=True)  # YYYY-MM
    country_code: Mapped[str] = mapped_column(String(2), primary_key=True, default="US")
    cpi_u_index: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EconomicRegionalRpp(Base):
    __tablename__ = "economic_regional_rpp"
    __table_args__ = (UniqueConstraint("year", "msa_code", name="uq_rpp_year_msa"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    msa_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    msa_name: Mapped[str] = mapped_column(String(200), nullable=False)
    state_code: Mapped[str] = mapped_column(String(16), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)
    rpp_all_items: Mapped[float] = mapped_column(Float, nullable=False)  # US avg = 100.0


class ProviderConnection(Base):
    """Strictly owner-only in RLS — never accessible by shared accounts."""

    __tablename__ = "provider_connections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("employments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider_key: Mapped[str] = mapped_column(String(32), nullable=False)  # ADP | RIPPLING | SEQUOIA
    display_label: Mapped[str] = mapped_column(String(200), nullable=False)
    auth_mode: Mapped[str] = mapped_column(
        String(40), default="CREDENTIALS_TOTP", nullable=False
    )  # CREDENTIALS_TOTP | CREDENTIALS_INTERACTIVE_MFA | SSO_SESSION
    wrapped_connection_dek: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_credentials_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_session_state_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    sync_schedule_cron: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default="IDLE", nullable=False
    )  # IDLE | SYNCING | AWAITING_MFA | AWAITING_SSO | ERROR
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProviderSyncJob(Base):
    __tablename__ = "provider_sync_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("provider_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), default="QUEUED", nullable=False
    )  # QUEUED | RUNNING | AWAITING_MFA | AWAITING_SSO | COMPLETED | FAILED
    mfa_prompt_hint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sso_viewport_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    stubs_downloaded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    w2s_downloaded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    log_messages_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
