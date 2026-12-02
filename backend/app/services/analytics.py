from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.entities import (
    Paystub,
    PersonProfile,
    TaxYearSettlement,
)
from app.services.economics import load_economic_normalizer
from app.services.sharing import list_accessible_persons, require_person_access


@dataclass(slots=True)
class PeriodCompPoint:
    period: str  # YYYY-MM or YYYY
    gross_cents: int = 0
    net_cents: int = 0
    base_cents: int = 0
    bonus_cents: int = 0
    equity_cents: int = 0
    other_earnings_cents: int = 0
    taxes_cents: int = 0
    healthcare_ee_cents: int = 0
    retirement_ee_cents: int = 0
    employer_benefits_cents: int = 0
    has_imputed: bool = False


@dataclass(slots=True)
class AnnualTaxSummary:
    tax_year: int
    gross_cents: int = 0
    fed_withheld_cents: int = 0
    state_withheld_cents: int = 0
    local_withheld_cents: int = 0
    fica_cents: int = 0
    sdi_pfml_cents: int = 0
    settlement_adjustment_cents: int = 0
    has_settlement: bool = False

    @property
    def total_withheld_cents(self) -> int:
        return (
            self.fed_withheld_cents
            + self.state_withheld_cents
            + self.local_withheld_cents
            + self.fica_cents
            + self.sdi_pfml_cents
        )

    @property
    def total_settled_tax_cents(self) -> int:
        return self.total_withheld_cents + self.settlement_adjustment_cents

    @property
    def withheld_effective_rate_pct(self) -> float:
        if self.gross_cents <= 0:
            return 0.0
        return round((self.total_withheld_cents / self.gross_cents) * 100.0, 2)

    @property
    def settled_effective_rate_pct(self) -> float:
        if self.gross_cents <= 0:
            return 0.0
        return round((self.total_settled_tax_cents / self.gross_cents) * 100.0, 2)


@dataclass(slots=True)
class SankeyLinkItem:
    source: str
    target: str
    value_cents: int


@dataclass(slots=True)
class CompensationAnalyticsReport:
    adjustment_mode: str
    target_cpi_month: str
    target_col_msa_code: str
    person_ids: list[str]
    paystub_count: int = 0
    imputed_paystub_count: int = 0
    total_compensation_cents: int = 0
    gross_pay_cents: int = 0
    net_pay_cents: int = 0
    total_taxes_withheld_cents: int = 0
    total_taxes_settled_cents: int = 0
    healthcare_employee_cents: int = 0
    healthcare_employer_cents: int = 0
    retirement_and_savings_cents: int = 0
    employer_match_and_hsa_cents: int = 0
    savings_rate_pct: float = 0.0
    timeline: list[PeriodCompPoint] = field(default_factory=list)
    annual_taxes: list[AnnualTaxSummary] = field(default_factory=list)
    sankey_links: list[SankeyLinkItem] = field(default_factory=list)


async def compute_compensation_analytics(
    session: AsyncSession,
    *,
    user_id: str,
    person_ids: list[str] | None = None,
    adjustment_mode: str = "NOMINAL",  # NOMINAL | INFLATION_ONLY | INFLATION_AND_COL
    target_cpi_month: str | None = None,
    target_col_msa_code: str | None = None,
    include_imputed: bool = True,
    year_filter: int | None = None,
    granularity: str = "MONTHLY",  # MONTHLY | ANNUAL
) -> CompensationAnalyticsReport:
    if person_ids:
        persons: list[PersonProfile] = []
        for pid in person_ids:
            p = await require_person_access(session, user_id=user_id, person_id=pid, min_level="ANALYTICS_READ")
            persons.append(p)
    else:
        accessible = await list_accessible_persons(session, user_id=user_id)
        persons = [ap.person for ap in accessible]

    normalizer = await load_economic_normalizer(session)
    eff_cpi_ym = target_cpi_month or normalizer.latest_ym
    eff_col_msa = target_col_msa_code or (
        persons[0].default_col_msa_code if persons and persons[0].default_col_msa_code else "US_AVG"
    )

    person_map = {p.id: p for p in persons}
    target_pids = list(person_map.keys())
    if not target_pids:
        return CompensationAnalyticsReport(
            adjustment_mode=adjustment_mode,
            target_cpi_month=eff_cpi_ym,
            target_col_msa_code=eff_col_msa,
            person_ids=[],
        )

    stmt = (
        select(Paystub)
        .options(selectinload(Paystub.line_items))
        .where(Paystub.person_id.in_(target_pids), Paystub.review_status == "VALID")
        .order_by(Paystub.pay_date.asc())
    )
    if not include_imputed:
        stmt = stmt.where(Paystub.is_imputed.is_(False))

    stubs = (await session.scalars(stmt)).all()
    if year_filter is not None:
        stubs = [s for s in stubs if s.pay_date.year == year_filter]

    settlements = (
        await session.scalars(select(TaxYearSettlement).where(TaxYearSettlement.person_id.in_(target_pids)))
    ).all()

    report = CompensationAnalyticsReport(
        adjustment_mode=adjustment_mode,
        target_cpi_month=eff_cpi_ym,
        target_col_msa_code=eff_col_msa,
        person_ids=target_pids,
    )

    buckets: dict[str, PeriodCompPoint] = {}
    tax_by_year: dict[int, AnnualTaxSummary] = {}

    # Totals for Sankey waterfall
    sankey_base = 0
    sankey_bonus = 0
    sankey_equity = 0
    sankey_other_earn = 0
    sankey_er_benefits = 0
    sankey_taxes = 0
    sankey_health_ee = 0
    sankey_retire_pre = 0
    sankey_other_pre = 0
    sankey_post_savings = 0
    sankey_other_post = 0
    sankey_net = 0

    for stub in stubs:
        person = person_map[stub.person_id]
        src_msa = normalizer.resolve_person_msa_on_date(
            list(person.residence_periods),
            stub.pay_date,
            extracted_zip=stub.extracted_address_zip,
            default_msa=person.default_col_msa_code,
        )
        mult = normalizer.multiplier(
            pay_date=stub.pay_date,
            source_msa=src_msa,
            mode=adjustment_mode,
            target_ym=eff_cpi_ym,
            target_msa=eff_col_msa,
        )

        def adj(val_cents: int, _m: float = mult) -> int:
            return int(round(val_cents * _m))

        g = adj(stub.gross_cents)
        n = adj(stub.net_cents)
        t_wh = adj(stub.total_taxes_cents)
        er_b = adj(stub.employer_benefits_cents)

        report.paystub_count += 1
        if stub.is_imputed:
            report.imputed_paystub_count += 1
        report.gross_pay_cents += g
        report.net_pay_cents += n
        report.total_taxes_withheld_cents += t_wh
        report.total_compensation_cents += g + er_b
        sankey_er_benefits += er_b
        sankey_taxes += t_wh
        sankey_net += n

        pkey = (
            f"{stub.pay_date.year:04d}"
            if granularity == "ANNUAL"
            else f"{stub.pay_date.year:04d}-{stub.pay_date.month:02d}"
        )
        pt = buckets.setdefault(pkey, PeriodCompPoint(period=pkey))
        pt.gross_cents += g
        pt.net_cents += n
        pt.taxes_cents += t_wh
        pt.employer_benefits_cents += er_b
        if stub.is_imputed:
            pt.has_imputed = True

        yr = stub.pay_date.year
        ts = tax_by_year.setdefault(yr, AnnualTaxSummary(tax_year=yr))
        ts.gross_cents += g

        if not stub.line_items:
            pt.base_cents += g
            sankey_base += g
            continue

        for li in stub.line_items:
            amt = adj(li.current_cents)
            cat = li.category
            ct = li.canonical_type
            if cat == "EARNING":
                if ct in ("BASE", "HOURLY", "OVERTIME", "PTO_PAYOUT"):
                    pt.base_cents += amt
                    sankey_base += amt
                elif ct in ("BONUS", "COMMISSION"):
                    pt.bonus_cents += amt
                    sankey_bonus += amt
                elif ct in ("RSU_VEST", "ISO_NSO_EXERCISE"):
                    pt.equity_cents += amt
                    sankey_equity += amt
                else:
                    pt.other_earnings_cents += amt
                    sankey_other_earn += amt
            elif cat == "TAX":
                if ct == "FED_INCOME":
                    ts.fed_withheld_cents += amt
                elif ct in ("SOCIAL_SECURITY", "MEDICARE", "ADDITIONAL_MEDICARE"):
                    ts.fica_cents += amt
                elif ct == "STATE_INCOME":
                    ts.state_withheld_cents += amt
                elif ct == "LOCAL_INCOME":
                    ts.local_withheld_cents += amt
                elif ct == "STATE_SDI_PFML":
                    ts.sdi_pfml_cents += amt
            elif cat == "PRE_TAX_DEDUCTION":
                if ct in ("MEDICAL", "DENTAL", "VISION", "FSA_HEALTH"):
                    report.healthcare_employee_cents += amt
                    pt.healthcare_ee_cents += amt
                    sankey_health_ee += amt
                elif ct in ("TRADITIONAL_401K", "HSA_EE"):
                    report.retirement_and_savings_cents += amt
                    pt.retirement_ee_cents += amt
                    sankey_retire_pre += amt
                else:
                    sankey_other_pre += amt
            elif cat == "POST_TAX_DEDUCTION":
                if ct in ("ROTH_401K", "AFTER_TAX_401K", "ESPP"):
                    report.retirement_and_savings_cents += amt
                    pt.retirement_ee_cents += amt
                    sankey_post_savings += amt
                else:
                    sankey_other_post += amt
            elif cat == "EMPLOYER_CONTRIBUTION":
                if ct == "ER_HEALTH_PREMIUM":
                    report.healthcare_employer_cents += amt
                elif ct in ("ER_401K_MATCH", "ER_HSA"):
                    report.employer_match_and_hsa_cents += amt
                    report.retirement_and_savings_cents += amt

    # Apply annual 1040 / State settlement adjustments (adjusted for Dec of that tax year)
    seen_joint_settlements: set[tuple[int, frozenset[str]]] = set()
    settlement_delta_total = 0
    for st in settlements:
        if year_filter is not None and st.tax_year != year_filter:
            continue
        # Deduplicate joint returns when both linked partners are selected in a household query
        if st.filing_status == "MARRIED_FILING_JOINTLY" and st.partner_person_id:
            pair = frozenset({st.person_id, st.partner_person_id})
            if (st.tax_year, pair) in seen_joint_settlements:
                continue
            seen_joint_settlements.add((st.tax_year, pair))

        person = person_map[st.person_id]
        from datetime import date as _date

        dec_dt = _date(st.tax_year, 12, 31)
        src_msa = normalizer.resolve_person_msa_on_date(
            list(person.residence_periods), dec_dt, default_msa=person.default_col_msa_code
        )
        mult = normalizer.multiplier(
            pay_date=dec_dt,
            source_msa=src_msa,
            mode=adjustment_mode,
            target_ym=eff_cpi_ym,
            target_msa=eff_col_msa,
        )
        raw_delta = st.federal_settlement_cents + st.state_settlement_cents + st.local_settlement_cents
        adj_delta = int(round(raw_delta * mult))
        ts = tax_by_year.setdefault(st.tax_year, AnnualTaxSummary(tax_year=st.tax_year))
        ts.settlement_adjustment_cents += adj_delta
        ts.has_settlement = True
        settlement_delta_total += adj_delta

    report.total_taxes_settled_cents = report.total_taxes_withheld_cents + settlement_delta_total
    if report.gross_pay_cents > 0:
        report.savings_rate_pct = round((report.retirement_and_savings_cents / report.gross_pay_cents) * 100.0, 2)

    report.timeline = [buckets[k] for k in sorted(buckets.keys())]
    report.annual_taxes = [tax_by_year[y] for y in sorted(tax_by_year.keys())]

    # Construct Paycheck Waterfall (Sankey) links
    raw_links = [
        ("Base & Hourly", "Gross Pay", sankey_base),
        ("Bonuses & Commission", "Gross Pay", sankey_bonus),
        ("RSUs & Equity", "Gross Pay", sankey_equity),
        ("Other Earnings", "Gross Pay", sankey_other_earn),
        ("Employer Benefits", "Total Compensation", sankey_er_benefits),
        ("Gross Pay", "Total Compensation", report.gross_pay_cents),
        ("Gross Pay", "Taxes Withheld", sankey_taxes),
        ("Gross Pay", "Healthcare Premiums", sankey_health_ee),
        ("Gross Pay", "Pre-Tax 401(k) & HSA", sankey_retire_pre),
        ("Gross Pay", "Other Pre-Tax", sankey_other_pre),
        ("Gross Pay", "Roth, Mega Backdoor & ESPP", sankey_post_savings),
        ("Gross Pay", "Other Post-Tax", sankey_other_post),
        ("Gross Pay", "Net Take-Home Pay", sankey_net),
    ]
    report.sankey_links = [SankeyLinkItem(source=s, target=t, value_cents=v) for (s, t, v) in raw_links if v > 0]
    return report
