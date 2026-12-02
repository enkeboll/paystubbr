from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.crypto import sha256_hex
from app.core.pubsub import event_broker
from app.ingestion.parsers import (
    ExtractedLineItem,
    detect_document_kind_and_vendor,
    extract_paystub_with_ai_fallback,
    parse_paystub_deterministic,
    parse_w2_deterministic,
)
from app.ingestion.pdf_triage import extract_text_from_pdf
from app.ingestion.taxonomy import normalize_label_key
from app.models.entities import (
    Document,
    EmployerLabelRule,
    Employment,
    LegalName,
    Paystub,
    PaystubLineItem,
    PersonProfile,
    User,
    new_id,
)
from app.services.name_validation import normalize_person_name, validate_extracted_name
from app.storage.vault import EncryptedDocumentVault

MATH_TOLERANCE_CENTS = 2


def validate_paystub_accounting(
    gross_cents: int,
    net_cents: int,
    items: list[ExtractedLineItem],
) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    earnings_sum = sum(i.current_cents for i in items if i.category == "EARNING")
    taxes_sum = sum(i.current_cents for i in items if i.category == "TAX")
    pre_sum = sum(i.current_cents for i in items if i.category == "PRE_TAX_DEDUCTION")
    post_sum = sum(i.current_cents for i in items if i.category == "POST_TAX_DEDUCTION")

    if gross_cents <= 0:
        notes.append(
            {
                "code": "MISSING_GROSS_PAY",
                "severity": "NEEDS_REVIEW",
                "message": "Gross pay was $0.00 or could not be extracted.",
            }
        )
    elif earnings_sum > 0 and abs(earnings_sum - gross_cents) > MATH_TOLERANCE_CENTS:
        notes.append(
            {
                "code": "EARNINGS_MISMATCH",
                "severity": "NEEDS_REVIEW",
                "message": (
                    f"Sum of earnings (${earnings_sum / 100:,.2f}) does not equal "
                    f"Gross Pay (${gross_cents / 100:,.2f})."
                ),
            }
        )

    expected_net = gross_cents - taxes_sum - pre_sum - post_sum
    if items and abs(expected_net - net_cents) > MATH_TOLERANCE_CENTS:
        notes.append(
            {
                "code": "NET_PAY_CHECKSUM_MISMATCH",
                "severity": "NEEDS_REVIEW",
                "message": (
                    f"Gross minus taxes & deductions (${expected_net / 100:,.2f}) "
                    f"differs from Net Pay (${net_cents / 100:,.2f})."
                ),
            }
        )
    return notes


async def _resolve_or_create_employment(
    session: AsyncSession,
    *,
    person_id: str,
    employer_name: str | None,
    employer_ein: str | None,
    ref_date: date,
) -> Employment:
    if employer_ein:
        by_ein = await session.scalar(
            select(Employment).where(Employment.person_id == person_id, Employment.employer_ein == employer_ein)
        )
        if by_ein is not None:
            return by_ein

    clean_name = (employer_name or "Unspecified Employer").strip()
    existing_all = (await session.scalars(select(Employment).where(Employment.person_id == person_id))).all()
    for emp in existing_all:
        if emp.employer_name.strip().lower() == clean_name.lower():
            if employer_ein and not emp.employer_ein:
                emp.employer_ein = employer_ein
            return emp

    emp = Employment(
        person_id=person_id,
        employer_name=clean_name,
        employer_ein=employer_ein,
        start_date=ref_date,
    )
    session.add(emp)
    await session.flush()
    return emp


async def store_uploaded_document(
    session: AsyncSession,
    *,
    owner_user: User,
    person: PersonProfile,
    uploaded_by_user_id: str,
    filename: str,
    pdf_bytes: bytes,
    vault: EncryptedDocumentVault | None = None,
) -> Document:
    digest = sha256_hex(pdf_bytes)
    existing = await session.scalar(
        select(Document).where(
            Document.person_id == person.id,
            Document.sha256_hex == digest,
        )
    )
    if existing is not None:
        raise ValueError(f"Duplicate document: '{filename}' has already been uploaded.")

    doc_id = new_id()
    vault_svc = vault or EncryptedDocumentVault()
    storage_key = await vault_svc.store_user_document(
        user_id=owner_user.id,
        wrapped_user_dek=owner_user.wrapped_user_dek,
        document_id=doc_id,
        plaintext=pdf_bytes,
    )

    doc = Document(
        id=doc_id,
        owner_user_id=owner_user.id,
        person_id=person.id,
        uploaded_by_user_id=uploaded_by_user_id,
        filename=filename,
        mime_type="application/pdf",
        sha256_hex=digest,
        byte_size=len(pdf_bytes),
        storage_key=storage_key,
        processing_status="QUEUED",
    )
    session.add(doc)
    await session.flush()
    return doc


async def process_document_ingestion(
    session: AsyncSession,
    *,
    document_id: str,
    vault: EncryptedDocumentVault | None = None,
    source_override: str | None = None,
) -> tuple[Document, Paystub | None, Any | None]:
    """
    Executes the hybrid PDF/OCR extraction, accounting validation, legal-name validation,
    and either creates a Paystub or delegates to the W-2 ingestion & gap-fill engine.
    """
    from app.services.w2_engine import upsert_w2_and_reconcile

    doc = await session.scalar(select(Document).where(Document.id == document_id))
    if doc is None:
        raise ValueError(f"Document {document_id} not found")

    owner = await session.scalar(select(User).where(User.id == doc.owner_user_id))
    person = await session.scalar(
        select(PersonProfile).options(selectinload(PersonProfile.legal_names)).where(PersonProfile.id == doc.person_id)
    )
    if owner is None or person is None:
        raise ValueError("Document owner or profile missing")

    doc.processing_status = "PROCESSING"
    await session.flush()

    vault_svc = vault or EncryptedDocumentVault()
    pdf_bytes = await vault_svc.read_user_document(
        owner_user_id=owner.id,
        wrapped_owner_dek=owner.wrapped_user_dek,
        document_id=doc.id,
        storage_key=doc.storage_key,
    )

    extraction = await extract_text_from_pdf(pdf_bytes)
    doc.is_scanned = extraction.is_scanned
    doc.ocr_confidence = extraction.ocr_confidence

    doc_kind, vendor = detect_document_kind_and_vendor(extraction.text)
    doc.doc_kind = doc_kind
    doc.vendor_detected = vendor

    if doc_kind == "W2":
        w2_parsed = parse_w2_deterministic(extraction.text)
        emp = await _resolve_or_create_employment(
            session,
            person_id=person.id,
            employer_name=w2_parsed.employer_name,
            employer_ein=w2_parsed.employer_ein,
            ref_date=date(w2_parsed.tax_year, 1, 1),
        )
        w2_record = await upsert_w2_and_reconcile(
            session,
            person=person,
            employment=emp,
            extracted=w2_parsed,
            document_id=doc.id,
        )
        doc.processing_status = "COMPLETED"
        await event_broker.publish(
            f"user:{owner.id}",
            {
                "event": "DOCUMENT_PROCESSED",
                "documentId": doc.id,
                "docKind": "W2",
                "status": w2_record.review_status,
            },
        )
        return doc, None, w2_record

    # Paystub flow: load any learned employer rules if employer matches
    prelim = parse_paystub_deterministic(extraction.text, vendor=vendor)
    if not prelim.line_items or prelim.gross_cents == 0:
        ai_extracted = await extract_paystub_with_ai_fallback(extraction.text)
        if ai_extracted is not None:
            prelim = ai_extracted

    pay_dt = prelim.pay_date or prelim.period_end or date.today()
    emp = await _resolve_or_create_employment(
        session,
        person_id=person.id,
        employer_name=prelim.employer_name,
        employer_ein=prelim.employer_ein,
        ref_date=prelim.period_start or pay_dt,
    )

    # Re-apply learned employer rules if any exist for this employment
    rules_rows = (
        await session.scalars(select(EmployerLabelRule).where(EmployerLabelRule.employment_id == emp.id))
    ).all()
    if rules_rows:
        learned_map = {r.raw_label_normalized: (r.category, r.canonical_type) for r in rules_rows}
        for item in prelim.line_items:
            key = normalize_label_key(item.raw_label)
            if key in learned_map:
                item.category, item.canonical_type = learned_map[key]

    notes = validate_paystub_accounting(prelim.gross_cents, prelim.net_cents, prelim.line_items)
    name_check = validate_extracted_name(prelim.employee_name, person.legal_names, document_date=pay_dt)
    if name_check.severity != "OK":
        notes.append(
            {
                "code": name_check.code,
                "severity": name_check.severity,
                "message": name_check.message,
            }
        )

    needs_review = any(n["severity"] == "NEEDS_REVIEW" for n in notes) or prelim.pay_date is None
    if prelim.pay_date is None:
        notes.append(
            {
                "code": "PAY_DATE_MISSING",
                "severity": "NEEDS_REVIEW",
                "message": "Pay date could not be reliably extracted; defaulted to period/upload date.",
            }
        )

    taxes_sum = sum(i.current_cents for i in prelim.line_items if i.category == "TAX")
    pre_sum = sum(i.current_cents for i in prelim.line_items if i.category == "PRE_TAX_DEDUCTION")
    post_sum = sum(i.current_cents for i in prelim.line_items if i.category == "POST_TAX_DEDUCTION")
    er_sum = sum(i.current_cents for i in prelim.line_items if i.category == "EMPLOYER_CONTRIBUTION")

    source_kind = source_override or ("SCANNED_PDF" if extraction.is_scanned else "DIGITAL_PDF")
    stub = Paystub(
        person_id=person.id,
        employment_id=emp.id,
        document_id=doc.id,
        source=source_kind,
        pay_date=pay_dt,
        period_start=prelim.period_start,
        period_end=prelim.period_end,
        gross_cents=prelim.gross_cents,
        net_cents=prelim.net_cents,
        total_taxes_cents=taxes_sum,
        pre_tax_deductions_cents=pre_sum,
        post_tax_deductions_cents=post_sum,
        employer_benefits_cents=er_sum,
        hours_worked=prelim.hours_worked,
        extracted_employee_name=prelim.employee_name,
        extracted_employer_name=prelim.employer_name,
        extracted_address_zip=prelim.employee_zip,
        is_imputed=False,
        review_status="NEEDS_REVIEW" if needs_review else "VALID",
        validation_notes_json=notes,
    )
    session.add(stub)
    await session.flush()

    for idx, li in enumerate(prelim.line_items):
        session.add(
            PaystubLineItem(
                paystub_id=stub.id,
                category=li.category,
                canonical_type=li.canonical_type,
                raw_label=li.raw_label,
                current_cents=li.current_cents,
                ytd_cents=li.ytd_cents,
                sort_order=idx,
            )
        )

    doc.processing_status = "COMPLETED"
    await session.flush()

    # If a W-2 already exists for this job & year and stub is VALID, re-reconcile W-2 gap-fill!
    if stub.review_status == "VALID":
        from app.services.w2_engine import reconcile_existing_w2_for_year

        await reconcile_existing_w2_for_year(session, person_id=person.id, employment_id=emp.id, tax_year=pay_dt.year)

    await event_broker.publish(
        f"user:{owner.id}",
        {
            "event": "DOCUMENT_PROCESSED",
            "documentId": doc.id,
            "docKind": "PAYSTUB",
            "paystubId": stub.id,
            "status": stub.review_status,
        },
    )
    return doc, stub, None


async def approve_and_update_paystub(
    session: AsyncSession,
    *,
    paystub_id: str,
    pay_date: date | None = None,
    gross_cents: int | None = None,
    net_cents: int | None = None,
    line_items: list[ExtractedLineItem] | None = None,
    add_extracted_name_as_legal: bool = False,
    legal_name_kind: str = "ALIAS",
    learn_employer_labels: bool = True,
) -> Paystub:
    """
    Resolves a quarantined `NEEDS_REVIEW` paystub (or edits an existing paystub),
    optionally registering the extracted employee name in `legal_names` and saving
    line-item classifications to `employer_label_rules`.
    """
    stub = await session.scalar(
        select(Paystub).options(selectinload(Paystub.line_items)).where(Paystub.id == paystub_id)
    )
    if stub is None:
        raise ValueError("Paystub not found.")

    if pay_date is not None:
        stub.pay_date = pay_date
    if gross_cents is not None:
        stub.gross_cents = gross_cents
    if net_cents is not None:
        stub.net_cents = net_cents

    if line_items is not None:
        for old in list(stub.line_items):
            await session.delete(old)
        await session.flush()

        new_models: list[PaystubLineItem] = []
        for idx, item in enumerate(line_items):
            li_model = PaystubLineItem(
                paystub_id=stub.id,
                category=item.category,
                canonical_type=item.canonical_type,
                raw_label=item.raw_label,
                current_cents=item.current_cents,
                ytd_cents=item.ytd_cents,
                sort_order=idx,
            )
            session.add(li_model)
            new_models.append(li_model)

            if learn_employer_labels:
                norm_key = normalize_label_key(item.raw_label)
                existing_rule = await session.scalar(
                    select(EmployerLabelRule).where(
                        EmployerLabelRule.employment_id == stub.employment_id,
                        EmployerLabelRule.raw_label_normalized == norm_key,
                    )
                )
                if existing_rule:
                    existing_rule.category = item.category
                    existing_rule.canonical_type = item.canonical_type
                else:
                    session.add(
                        EmployerLabelRule(
                            employment_id=stub.employment_id,
                            raw_label_normalized=norm_key,
                            category=item.category,
                            canonical_type=item.canonical_type,
                        )
                    )

        stub.total_taxes_cents = sum(i.current_cents for i in line_items if i.category == "TAX")
        stub.pre_tax_deductions_cents = sum(i.current_cents for i in line_items if i.category == "PRE_TAX_DEDUCTION")
        stub.post_tax_deductions_cents = sum(i.current_cents for i in line_items if i.category == "POST_TAX_DEDUCTION")
        stub.employer_benefits_cents = sum(i.current_cents for i in line_items if i.category == "EMPLOYER_CONTRIBUTION")

    if add_extracted_name_as_legal and stub.extracted_employee_name:
        session.add(
            LegalName(
                person_id=stub.person_id,
                full_name=stub.extracted_employee_name.strip(),
                normalized_name=normalize_person_name(stub.extracted_employee_name),
                kind=legal_name_kind,
            )
        )

    stub.review_status = "VALID"
    stub.validation_notes_json = [{"code": "REVIEW_APPROVED", "severity": "INFO", "message": "Verified by user."}]
    await session.flush()

    from app.services.w2_engine import reconcile_existing_w2_for_year

    await reconcile_existing_w2_for_year(
        session,
        person_id=stub.person_id,
        employment_id=stub.employment_id,
        tax_year=stub.pay_date.year,
    )
    return stub
