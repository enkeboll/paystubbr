from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.ingestion.parsers import ExtractedW2Data
from app.models.entities import (
    Employment,
    Paystub,
    PaystubLineItem,
    PersonProfile,
    W2Form,
)
from app.services.name_validation import validate_extracted_name


def _split_cents_across_n(total_cents: int, n: int) -> list[int]:
    if n <= 0:
        return []
    base, rem = divmod(total_cents, n)
    return [base + (1 if i >= n - rem else 0) for i in range(n)]


def reconstruct_w2_annual_totals(w2: W2Form) -> dict[str, int]:
    """
    Reconstructs canonical annual Gross, Net, Taxes, Pre-Tax, Post-Tax, and Employer Benefits
    from W-2 Boxes 1-20, Box 12 codes, and Box 14 entries.
    """
    box12_by_code: dict[str, int] = {}
    for entry in w2.box12_items_json or []:
        code = str(entry.get("code", "")).upper().strip()
        amt = int(entry.get("amount_cents", 0))
        box12_by_code[code] = box12_by_code.get(code, 0) + amt

    trad_401k = sum(box12_by_code.get(c, 0) for c in ("D", "E", "G", "S"))
    roth_401k = sum(box12_by_code.get(c, 0) for c in ("AA", "BB", "EE"))
    hsa_w = box12_by_code.get("W", 0)
    total_health_dd = box12_by_code.get("DD", 0)
    nso_income_v = box12_by_code.get("V", 0)

    # Box 5 (Medicare wages) has no cap and includes 401(k) deferrals, excluding Sec 125 health/HSA.
    # If Box 5 > Box 1 + trad_401k, the excess typically reflects NSO/other Medicare-taxable comp;
    # if Box 1 + trad_401k < Box 5 is not true (e.g., Box 5 == Box 1 + trad_401k), Sec 125 deductions
    # reduce both Box 1 and Box 5 equally.
    sec125_estimate = hsa_w
    gross_cents = max(
        w2.box5_medicare_wages_cents + sec125_estimate,
        w2.box1_wages_cents + trad_401k + sec125_estimate,
    )

    state_tax = sum(int(s.get("state_tax_cents", 0)) for s in (w2.state_local_items_json or []))
    local_tax = sum(int(s.get("local_tax_cents", 0)) for s in (w2.state_local_items_json or []))

    sdi_pfml_tax = 0
    after_tax_401k = 0
    espp = 0
    medical_ee = 0
    for b14 in w2.box14_items_json or []:
        amt = int(b14.get("amount_cents", 0))
        ctype = str(b14.get("canonical_type", ""))
        if ctype == "STATE_SDI_PFML":
            sdi_pfml_tax += amt
        elif ctype == "AFTER_TAX_401K":
            after_tax_401k += amt
        elif ctype == "ESPP":
            espp += amt
        elif ctype == "MEDICAL":
            medical_ee += amt
            gross_cents += amt  # Box 14 pre-tax medical wasn't in Box 5

    er_health = max(0, total_health_dd - medical_ee)
    total_taxes = (
        w2.box2_fed_tax_cents + w2.box4_ss_tax_cents + w2.box6_medicare_tax_cents + state_tax + local_tax + sdi_pfml_tax
    )
    pre_tax = trad_401k + hsa_w + medical_ee
    post_tax = roth_401k + after_tax_401k + espp
    net_cents = max(0, gross_cents - total_taxes - pre_tax - post_tax)

    base_earnings = max(0, gross_cents - nso_income_v)
    return {
        "gross_cents": gross_cents,
        "base_earnings_cents": base_earnings,
        "nso_earnings_cents": nso_income_v,
        "fed_tax_cents": w2.box2_fed_tax_cents,
        "ss_tax_cents": w2.box4_ss_tax_cents,
        "medicare_tax_cents": w2.box6_medicare_tax_cents,
        "state_tax_cents": state_tax,
        "local_tax_cents": local_tax,
        "sdi_pfml_tax_cents": sdi_pfml_tax,
        "trad_401k_cents": trad_401k,
        "hsa_ee_cents": hsa_w,
        "medical_ee_cents": medical_ee,
        "roth_401k_cents": roth_401k,
        "after_tax_401k_cents": after_tax_401k,
        "espp_cents": espp,
        "er_health_cents": er_health,
        "total_taxes_cents": total_taxes,
        "pre_tax_cents": pre_tax,
        "post_tax_cents": post_tax,
        "net_cents": net_cents,
    }


def _active_months_for_employment(employment: Employment, tax_year: int) -> list[int]:
    year_start = date(tax_year, 1, 1)
    year_end = date(tax_year, 12, 31)
    eff_start = max(year_start, employment.start_date) if employment.start_date else year_start
    eff_end = min(year_end, employment.end_date) if employment.end_date else year_end
    if eff_start > year_end or eff_end < year_start or eff_start > eff_end:
        return list(range(1, 13))
    return list(range(eff_start.month, eff_end.month + 1))


async def reconcile_w2_record(
    session: AsyncSession,
    *,
    w2: W2Form,
    employment: Employment,
) -> W2Form:
    """
    Idempotently rebuilds `W2_IMPUTED` monthly gap-fill paystubs or audits full-year real stubs.
    """
    await session.execute(delete(Paystub).where(Paystub.w2_source_id == w2.id))
    await session.flush()

    if w2.review_status != "VALID":
        w2.audit_status = "PENDING_REVIEW"
        w2.audit_summary_json = {"message": "W-2 is awaiting identity/field review before imputation runs."}
        await session.flush()
        return w2

    year_start = date(w2.tax_year, 1, 1)
    year_end = date(w2.tax_year, 12, 31)
    real_stubs = (
        await session.scalars(
            select(Paystub)
            .options(selectinload(Paystub.line_items))
            .where(
                Paystub.person_id == w2.person_id,
                Paystub.employment_id == w2.employment_id,
                Paystub.is_imputed.is_(False),
                Paystub.review_status == "VALID",
                Paystub.pay_date >= year_start,
                Paystub.pay_date <= year_end,
            )
        )
    ).all()

    annual = reconstruct_w2_annual_totals(w2)
    active_months = _active_months_for_employment(employment, w2.tax_year)
    covered_months = {s.pay_date.month for s in real_stubs}
    uncovered_months = [m for m in active_months if m not in covered_months]

    real_gross = sum(s.gross_cents for s in real_stubs)
    real_taxes = sum(s.total_taxes_cents for s in real_stubs)
    real_pre = sum(s.pre_tax_deductions_cents for s in real_stubs)
    real_post = sum(s.post_tax_deductions_cents for s in real_stubs)

    def _real_item_sum(category: str, canonical_type: str) -> int:
        return sum(
            li.current_cents
            for s in real_stubs
            for li in s.line_items
            if li.category == category and li.canonical_type == canonical_type
        )

    gross_delta = annual["gross_cents"] - real_gross

    # Case 1: All active months already have real verified paystubs -> Audit Mode!
    if real_stubs and not uncovered_months:
        tolerance_cents = 25_00  # $25 annual tolerance for imputed group-term life / rounding
        if abs(gross_delta) <= tolerance_cents:
            w2.audit_status = "RECONCILED"
            w2.audit_summary_json = {
                "realStubCount": len(real_stubs),
                "w2GrossCents": annual["gross_cents"],
                "realGrossCents": real_gross,
                "deltaCents": gross_delta,
                "imputedMonths": 0,
                "message": (
                    f"All {len(active_months)} active months have verified paystubs matching "
                    f"W-2 totals (difference: ${gross_delta / 100:,.2f})."
                ),
            }
        else:
            direction = "exceeds" if gross_delta > 0 else "is lower than"
            hint = (
                "check for a missing off-cycle RSU vest or bonus paystub"
                if gross_delta > 0
                else "check for duplicate or misdated paystubs"
            )
            w2.audit_status = "DISCREPANCY_ALERT"
            w2.audit_summary_json = {
                "realStubCount": len(real_stubs),
                "w2GrossCents": annual["gross_cents"],
                "realGrossCents": real_gross,
                "deltaCents": gross_delta,
                "imputedMonths": 0,
                "message": (
                    f"W-2 reconstructed gross (${annual['gross_cents'] / 100:,.2f}) {direction} "
                    f"uploaded paystubs (${real_gross / 100:,.2f}) by "
                    f"${abs(gross_delta) / 100:,.2f} — {hint}."
                ),
            }
        await session.flush()
        return w2

    # Case 2: Zero real stubs OR partial-year coverage -> Smart Monthly Gap-Fill!
    target_months = uncovered_months if uncovered_months else active_months
    n_months = len(target_months)

    buckets: list[tuple[str, str, str, int]] = [
        (
            "EARNING",
            "BASE",
            "Imputed Wages (W-2)",
            max(
                0,
                annual["base_earnings_cents"] - max(0, real_gross - _real_item_sum("EARNING", "ISO_NSO_EXERCISE")),
            ),
        ),
        (
            "EARNING",
            "ISO_NSO_EXERCISE",
            "Stock Option Income (W-2 Box 12 V)",
            max(0, annual["nso_earnings_cents"] - _real_item_sum("EARNING", "ISO_NSO_EXERCISE")),
        ),
        (
            "TAX",
            "FED_INCOME",
            "Federal Income Tax (W-2 Box 2)",
            max(0, annual["fed_tax_cents"] - _real_item_sum("TAX", "FED_INCOME")),
        ),
        (
            "TAX",
            "SOCIAL_SECURITY",
            "Social Security Tax (W-2 Box 4)",
            max(0, annual["ss_tax_cents"] - _real_item_sum("TAX", "SOCIAL_SECURITY")),
        ),
        (
            "TAX",
            "MEDICARE",
            "Medicare Tax (W-2 Box 6)",
            max(0, annual["medicare_tax_cents"] - _real_item_sum("TAX", "MEDICARE")),
        ),
        (
            "TAX",
            "STATE_INCOME",
            "State Income Tax (W-2 Box 17)",
            max(0, annual["state_tax_cents"] - _real_item_sum("TAX", "STATE_INCOME")),
        ),
        (
            "TAX",
            "LOCAL_INCOME",
            "Local Income Tax (W-2 Box 19)",
            max(0, annual["local_tax_cents"] - _real_item_sum("TAX", "LOCAL_INCOME")),
        ),
        (
            "TAX",
            "STATE_SDI_PFML",
            "State SDI/PFML (W-2 Box 14)",
            max(0, annual["sdi_pfml_tax_cents"] - _real_item_sum("TAX", "STATE_SDI_PFML")),
        ),
        (
            "PRE_TAX_DEDUCTION",
            "TRADITIONAL_401K",
            "Traditional 401(k) (W-2 Box 12 D)",
            max(
                0,
                annual["trad_401k_cents"] - _real_item_sum("PRE_TAX_DEDUCTION", "TRADITIONAL_401K"),
            ),
        ),
        (
            "PRE_TAX_DEDUCTION",
            "HSA_EE",
            "HSA Contribution (W-2 Box 12 W)",
            max(0, annual["hsa_ee_cents"] - _real_item_sum("PRE_TAX_DEDUCTION", "HSA_EE")),
        ),
        (
            "PRE_TAX_DEDUCTION",
            "MEDICAL",
            "Health Premium (W-2 Box 14)",
            max(0, annual["medical_ee_cents"] - _real_item_sum("PRE_TAX_DEDUCTION", "MEDICAL")),
        ),
        (
            "POST_TAX_DEDUCTION",
            "ROTH_401K",
            "Roth 401(k) (W-2 Box 12 AA)",
            max(0, annual["roth_401k_cents"] - _real_item_sum("POST_TAX_DEDUCTION", "ROTH_401K")),
        ),
        (
            "POST_TAX_DEDUCTION",
            "AFTER_TAX_401K",
            "After-Tax 401(k) (W-2 Box 14)",
            max(
                0,
                annual["after_tax_401k_cents"] - _real_item_sum("POST_TAX_DEDUCTION", "AFTER_TAX_401K"),
            ),
        ),
        (
            "POST_TAX_DEDUCTION",
            "ESPP",
            "ESPP Deduction (W-2 Box 14)",
            max(0, annual["espp_cents"] - _real_item_sum("POST_TAX_DEDUCTION", "ESPP")),
        ),
        (
            "EMPLOYER_CONTRIBUTION",
            "ER_HEALTH_PREMIUM",
            "Employer Health Cost (W-2 Box 12 DD)",
            max(
                0,
                annual["er_health_cents"] - _real_item_sum("EMPLOYER_CONTRIBUTION", "ER_HEALTH_PREMIUM"),
            ),
        ),
    ]

    split_schedules = [
        (cat, ctype, lbl, _split_cents_across_n(rem_total, n_months))
        for (cat, ctype, lbl, rem_total) in buckets
        if rem_total > 0
    ]

    ytd_running: dict[tuple[str, str], int] = {}
    imputed_created = 0
    for m_idx, month_num in enumerate(target_months):
        last_day = calendar.monthrange(w2.tax_year, month_num)[1]
        p_start = date(w2.tax_year, month_num, 1)
        p_end = date(w2.tax_year, month_num, last_day)

        month_earnings = sum(sched[m_idx] for (cat, _, _, sched) in split_schedules if cat == "EARNING")
        month_taxes = sum(sched[m_idx] for (cat, _, _, sched) in split_schedules if cat == "TAX")
        month_pre = sum(sched[m_idx] for (cat, _, _, sched) in split_schedules if cat == "PRE_TAX_DEDUCTION")
        month_post = sum(sched[m_idx] for (cat, _, _, sched) in split_schedules if cat == "POST_TAX_DEDUCTION")
        month_er = sum(sched[m_idx] for (cat, _, _, sched) in split_schedules if cat == "EMPLOYER_CONTRIBUTION")
        if month_earnings == 0 and month_taxes == 0:
            continue

        month_net = max(0, month_earnings - month_taxes - month_pre - month_post)
        stub = Paystub(
            person_id=w2.person_id,
            employment_id=w2.employment_id,
            w2_source_id=w2.id,
            source="W2_IMPUTED",
            pay_date=p_end,
            period_start=p_start,
            period_end=p_end,
            currency=w2.currency,
            country_code=w2.country_code,
            gross_cents=month_earnings,
            net_cents=month_net,
            total_taxes_cents=month_taxes,
            pre_tax_deductions_cents=month_pre,
            post_tax_deductions_cents=month_post,
            employer_benefits_cents=month_er,
            extracted_employer_name=w2.employer_name,
            extracted_employee_name=w2.employee_name_extracted,
            extracted_address_zip=w2.employee_zip_extracted,
            is_imputed=True,
            review_status="VALID",
            validation_notes_json=[
                {
                    "code": "W2_IMPUTED",
                    "severity": "INFO",
                    "message": f"Imputed from {w2.tax_year} Form W-2 ({w2.employer_name}).",
                }
            ],
        )
        session.add(stub)
        await session.flush()

        for sort_idx, (cat, ctype, lbl, sched) in enumerate(split_schedules):
            amt = sched[m_idx]
            if amt <= 0:
                continue
            key = (cat, ctype)
            ytd_running[key] = ytd_running.get(key, 0) + amt
            session.add(
                PaystubLineItem(
                    paystub_id=stub.id,
                    category=cat,
                    canonical_type=ctype,
                    raw_label=lbl,
                    current_cents=amt,
                    ytd_cents=ytd_running[key],
                    sort_order=sort_idx,
                )
            )
        imputed_created += 1

    if not real_stubs:
        w2.audit_status = "IMPUTED_FULL_YEAR"
        msg = f"Generated {imputed_created} monthly imputed paystubs from {w2.tax_year} Form W-2."
    else:
        w2.audit_status = "IMPUTED_PARTIAL_GAP"
        msg = (
            f"Found {len(real_stubs)} verified paystubs (${real_gross / 100:,.2f} gross); "
            f"distributed remaining ${max(0, gross_delta) / 100:,.2f} across "
            f"{imputed_created} uncovered month(s)."
        )

    w2.audit_summary_json = {
        "realStubCount": len(real_stubs),
        "w2GrossCents": annual["gross_cents"],
        "realGrossCents": real_gross,
        "realTaxesCents": real_taxes,
        "realPreTaxCents": real_pre,
        "realPostTaxCents": real_post,
        "deltaCents": gross_delta,
        "imputedMonths": imputed_created,
        "message": msg,
    }
    await session.flush()
    return w2


async def upsert_w2_and_reconcile(
    session: AsyncSession,
    *,
    person: PersonProfile,
    employment: Employment,
    extracted: ExtractedW2Data,
    document_id: str | None = None,
    skip_name_validation: bool = False,
) -> W2Form:
    notes: list[dict[str, Any]] = []
    review_status = "VALID"
    if not skip_name_validation and extracted.employee_name:
        res = validate_extracted_name(
            extracted.employee_name,
            person.legal_names,
            document_date=date(extracted.tax_year, 12, 31),
        )
        if res.severity != "OK":
            notes.append({"code": res.code, "severity": res.severity, "message": res.message})
        if not res.is_valid:
            review_status = "NEEDS_REVIEW"

    existing = await session.scalar(
        select(W2Form).where(
            W2Form.person_id == person.id,
            W2Form.employment_id == employment.id,
            W2Form.tax_year == extracted.tax_year,
        )
    )
    if existing is None:
        w2 = W2Form(
            person_id=person.id,
            employment_id=employment.id,
            document_id=document_id,
            tax_year=extracted.tax_year,
            employer_ein=extracted.employer_ein,
            employer_name=extracted.employer_name,
            employee_name_extracted=extracted.employee_name,
            employee_zip_extracted=extracted.employee_zip,
            box1_wages_cents=extracted.box1_wages_cents,
            box2_fed_tax_cents=extracted.box2_fed_tax_cents,
            box3_ss_wages_cents=extracted.box3_ss_wages_cents,
            box4_ss_tax_cents=extracted.box4_ss_tax_cents,
            box5_medicare_wages_cents=extracted.box5_medicare_wages_cents,
            box6_medicare_tax_cents=extracted.box6_medicare_tax_cents,
            box12_items_json=extracted.box12_items,
            box14_items_json=extracted.box14_items,
            state_local_items_json=extracted.state_local_items,
            review_status=review_status,
            validation_notes_json=notes,
        )
        session.add(w2)
    else:
        w2 = existing
        if document_id:
            w2.document_id = document_id
        w2.employer_ein = extracted.employer_ein or w2.employer_ein
        w2.employer_name = extracted.employer_name
        w2.employee_name_extracted = extracted.employee_name or w2.employee_name_extracted
        w2.employee_zip_extracted = extracted.employee_zip or w2.employee_zip_extracted
        w2.box1_wages_cents = extracted.box1_wages_cents
        w2.box2_fed_tax_cents = extracted.box2_fed_tax_cents
        w2.box3_ss_wages_cents = extracted.box3_ss_wages_cents
        w2.box4_ss_tax_cents = extracted.box4_ss_tax_cents
        w2.box5_medicare_wages_cents = extracted.box5_medicare_wages_cents
        w2.box6_medicare_tax_cents = extracted.box6_medicare_tax_cents
        w2.box12_items_json = extracted.box12_items
        w2.box14_items_json = extracted.box14_items
        w2.state_local_items_json = extracted.state_local_items
        w2.review_status = review_status
        w2.validation_notes_json = notes

    await session.flush()
    return await reconcile_w2_record(session, w2=w2, employment=employment)


async def reconcile_existing_w2_for_year(
    session: AsyncSession, *, person_id: str, employment_id: str, tax_year: int
) -> None:
    w2 = await session.scalar(
        select(W2Form).where(
            W2Form.person_id == person_id,
            W2Form.employment_id == employment_id,
            W2Form.tax_year == tax_year,
        )
    )
    if w2 is None:
        return
    emp = await session.scalar(select(Employment).where(Employment.id == employment_id))
    if emp is not None:
        await reconcile_w2_record(session, w2=w2, employment=emp)
