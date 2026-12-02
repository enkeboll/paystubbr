from __future__ import annotations

import asyncio
import io

import httpx
import pytest
from reportlab.pdfgen import canvas

from app.connectors.base import (
    create_connection_secrets,
    decrypt_connection_credentials,
    generate_totp_code_if_configured,
    request_and_wait_for_mfa_code,
    submit_mfa_code_for_job,
)


def _make_pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 780
    for ln in lines:
        c.drawString(48, y, ln)
        y -= 18
    c.save()
    return buf.getvalue()


@pytest.mark.asyncio
async def test_w2_imputation_partial_gap_fill_col_and_1040_settlement(
    client: httpx.AsyncClient,
) -> None:
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": "sam@example.com",
            "password": "SamStrongPassword123!",
            "full_legal_name": "Sam Patel",
            "invite_code": "test-bootstrap-code",
        },
    )
    hdr = {"Authorization": f"Bearer {reg.json()['token']}"}
    client.cookies.clear()
    me = await client.post("/graphql", headers=hdr, json={"query": "{ me { profile { id } } }"})
    person_id = me.json()["data"]["me"]["profile"]["id"]

    # Add Residence Timeline: San Francisco (MSA 41860, RPP 118.2) in 2021
    await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            mutation($pid: String!) {
                addResidencePeriod(
                    personId: $pid,
                    city: "San Francisco",
                    stateCode: "CA",
                    postalCode: "94107",
                    effectiveFrom: "2020-01-01",
                    effectiveTo: "2022-12-31"
                ) { msaCode }
            }
            """,
            "variables": {"pid": person_id},
        },
    )

    # Create Employment for 2021
    emp_res = await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            mutation($pid: String!) {
                upsertEmployment(
                    personId: $pid,
                    employerName: "Orbit Systems",
                    employerEin: "77-1122334",
                    startDate: "2021-01-01",
                    endDate: "2021-12-31"
                ) { id }
            }
            """,
            "variables": {"pid": person_id},
        },
    )
    emp_id = emp_res.json()["data"]["upsertEmployment"]["id"]

    # 1. Enter 2021 Manual W-2 ($120,000 Medicare wages + $6,000 employer health DD, $20k 401k D)
    w2_res = await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            mutation($pid: String!, $empId: String!) {
                upsertManualW2(
                    personId: $pid,
                    employmentId: $empId,
                    taxYear: 2021,
                    box1WagesCents: 10000000,
                    box2FedTaxCents: 1800000,
                    box3SsWagesCents: 12000000,
                    box4SsTaxCents: 744000,
                    box5MedicareWagesCents: 12000000,
                    box6MedicareTaxCents: 174000,
                    box12Items: [
                        { code: "D", amountCents: 2000000 },
                        { code: "DD", amountCents: 600000 }
                    ],
                    stateLocalItems: [
                        { state: "CA", stateWagesCents: 10000000, stateTaxCents: 682000 }
                    ]
                ) { auditStatus auditSummary }
            }
            """,
            "variables": {"pid": person_id, "empId": emp_id},
        },
    )
    assert w2_res.json()["data"]["upsertManualW2"]["auditStatus"] == "IMPUTED_FULL_YEAR"
    assert w2_res.json()["data"]["upsertManualW2"]["auditSummary"]["imputedMonths"] == 12

    nom = await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": '{ compensationAnalytics(adjustmentMode: "NOMINAL") { grossPayCents paystubCount totalTaxesWithheldCents } }'
        },
    )
    nom_data = nom.json()["data"]["compensationAnalytics"]
    assert nom_data["grossPayCents"] == 12_000_000
    assert nom_data["paystubCount"] == 12
    assert nom_data["totalTaxesWithheldCents"] == 3_400_000

    # 2. Upload 1 real paystub in January 2021 ($10,000 gross) -> W-2 re-reconciles to IMPUTED_PARTIAL_GAP
    jan_pdf = _make_pdf(
        [
            "RIPPLING",
            "Company Name: Orbit Systems",
            "EIN: 77-1122334",
            "Employee Name: Sam Patel",
            "Pay Date: 01/31/2021",
            "Gross Pay: $10,000.00",
            "Net Pay: $6,000.00",
            "EARNINGS",
            "Regular Salary 10,000.00",
            "TAXES",
            "Federal Income Tax 2,000.00",
            "PRE-TAX DEDUCTIONS",
            "Traditional 401k 2,000.00",
        ]
    )
    await client.post(
        "/api/documents/upload",
        headers=hdr,
        data={"person_id": person_id, "process_sync": "true"},
        files=[("files", ("jan2021.pdf", jan_pdf, "application/pdf"))],
    )

    w2_check = await client.post(
        "/graphql",
        headers=hdr,
        json={"query": "{ w2Forms { auditStatus auditSummary } }"},
    )
    assert w2_check.json()["data"]["w2Forms"][0]["auditStatus"] == "IMPUTED_PARTIAL_GAP"
    assert w2_check.json()["data"]["w2Forms"][0]["auditSummary"]["imputedMonths"] == 11

    nom_after = await client.post(
        "/graphql",
        headers=hdr,
        json={"query": '{ compensationAnalytics(adjustmentMode: "NOMINAL") { grossPayCents } }'},
    )
    assert nom_after.json()["data"]["compensationAnalytics"]["grossPayCents"] == 12_000_000

    # 3. CPI-U Inflation adjustment (2021 -> 2026) increases real dollars (> $140k)
    cpi_res = await client.post(
        "/graphql",
        headers=hdr,
        json={"query": '{ compensationAnalytics(adjustmentMode: "INFLATION_ONLY") { grossPayCents } }'},
    )
    cpi_gross = cpi_res.json()["data"]["compensationAnalytics"]["grossPayCents"]
    assert cpi_gross > 14_000_000

    # 4. CPI + City COL adjustment normalizing SF (RPP 118.2) to Austin TX (12420, RPP 101.6)
    col_res = await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            {
                compensationAnalytics(
                    adjustmentMode: "INFLATION_AND_COL",
                    targetColMsaCode: "12420"
                ) { grossPayCents }
            }
            """
        },
    )
    col_austin_gross = col_res.json()["data"]["compensationAnalytics"]["grossPayCents"]
    assert col_austin_gross < cpi_gross

    # 5. Record a -$4,000 Federal 1040 tax refund for 2021 -> Settled taxes drop by $4,000!
    await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            mutation($pid: String!) {
                upsertTaxYearSettlement(
                    personId: $pid,
                    taxYear: 2021,
                    filingStatus: "SINGLE",
                    federalSettlementCents: -400000
                ) { id }
            }
            """,
            "variables": {"pid": person_id},
        },
    )
    settled_res = await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            {
                compensationAnalytics(adjustmentMode: "NOMINAL") {
                    totalTaxesWithheldCents
                    totalTaxesSettledCents
                }
            }
            """
        },
    )
    st_data = settled_res.json()["data"]["compensationAnalytics"]
    assert st_data["totalTaxesSettledCents"] == st_data["totalTaxesWithheldCents"] - 400_000

    # 6. Upload an IRS Form W-2 PDF directly via /api/documents/upload for 2024
    w2_pdf = _make_pdf(
        [
            "Form W-2 Wage and Tax Statement 2024",
            "Employer's name: Orbit Systems",
            "EIN: 77-1122334",
            "Employee's name: Sam Patel",
            "Box 1 Wages, tips: $150,000.00",
            "Box 2 Federal income tax: $28,000.00",
            "Box 3 Social security wages: $168,600.00",
            "Box 4 Social security tax: $10,453.20",
            "Box 5 Medicare wages: $172,500.00",
            "Box 6 Medicare tax: $2,501.25",
            "Box 12a: D $22,500.00",
            "Box 12b: DD $7,200.00",
            "Box 15: CA  Box 16: $150,000.00  Box 17: $11,200.00",
        ]
    )
    w2_up = await client.post(
        "/api/documents/upload",
        headers=hdr,
        data={"person_id": person_id, "process_sync": "true"},
        files=[("files", ("w2_2024.pdf", w2_pdf, "application/pdf"))],
    )
    assert w2_up.status_code == 200
    assert w2_up.json()["results"][0]["docKind"] == "W2"
    assert w2_up.json()["results"][0]["status"] == "VALID"


@pytest.mark.asyncio
async def test_playwright_totp_and_live_websocket_mfa_handoff() -> None:
    wrapped_dek, enc = create_connection_secrets(
        owner_user_id="u-1",
        connection_id="c-1",
        username="alex@company.com",
        password="pw",
        totp_secret="JBSWY3DPEHPK3PXP",
    )
    creds = decrypt_connection_credentials(
        owner_user_id="u-1",
        connection_id="c-1",
        wrapped_dek=wrapped_dek,
        encrypted_credentials_b64=enc,
    )
    code = generate_totp_code_if_configured(creds)
    assert code is not None and len(code) == 6 and code.isdigit()

    async def _simulate_user_entering_sms_code() -> None:
        await asyncio.sleep(0.05)
        await submit_mfa_code_for_job(job_id="job-99", code="849201")

    asyncio.create_task(_simulate_user_entering_sms_code())
    received = await request_and_wait_for_mfa_code(
        job_id="job-99",
        owner_user_id="u-1",
        prompt_hint="Enter ADP SMS code",
        timeout_seconds=5.0,
    )
    assert received == "849201"
