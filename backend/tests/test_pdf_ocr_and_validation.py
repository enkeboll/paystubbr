from __future__ import annotations

import io

import httpx
import pytest
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfgen import canvas


def _create_digital_pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 780
    for ln in lines:
        c.drawString(48, y, ln)
        y -= 18
    c.save()
    return buf.getvalue()


def _create_scanned_image_only_pdf(lines: list[str]) -> bytes:
    """Renders text onto a raster bitmap and saves as an image-only PDF with zero digital text."""
    img = Image.new("RGB", (1650, 2200), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 34)
    except Exception:
        font = ImageFont.load_default()

    y = 100
    for ln in lines:
        draw.text((90, y), ln, fill="black", font=font)
        y += 56

    pdf_buf = io.BytesIO()
    img.save(pdf_buf, format="PDF", resolution=200.0)
    return pdf_buf.getvalue()


@pytest.mark.asyncio
async def test_scanned_ocr_legal_name_grace_window_and_learned_rules(
    client: httpx.AsyncClient,
) -> None:
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": "taylor@example.com",
            "password": "SuperSecurePassword99!",
            "full_legal_name": "Taylor Chen-Brooks",
            "invite_code": "test-bootstrap-code",
        },
    )
    hdr = {"Authorization": f"Bearer {reg.json()['token']}"}
    client.cookies.clear()
    me = await client.post("/graphql", headers=hdr, json={"query": "{ me { profile { id } } }"})
    person_id = me.json()["data"]["me"]["profile"]["id"]

    # Register birth/maiden name effective through 2026-03-01 (with 90-day payroll lag grace window)
    await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            mutation($pid: String!) {
                addLegalName(
                    personId: $pid,
                    fullName: "Taylor Chen",
                    kind: "BIRTH",
                    effectiveFrom: "1995-01-01",
                    effectiveTo: "2026-03-01",
                    graceDays: 90
                ) { id }
            }
            """,
            "variables": {"pid": person_id},
        },
    )

    # 1. Upload a TRUE SCANNED (image-only) Sequoia paystub dated 2026-04-15 still showing 'Taylor Chen'
    scanned_pdf = _create_scanned_image_only_pdf(
        [
            "SEQUOIA ONE PAY STATEMENT",
            "Company Name: Nimbus Cloud Corp",
            "EIN: 94-7654321",
            "Employee Name: Taylor Chen",
            "Pay Date: 04/15/2026",
            "Pay Period: 04/01/2026 - 04/15/2026",
            "Gross Pay: $10,000.00",
            "Net Pay: $6,500.00",
            "EARNINGS",
            "Regular Salary 10,000.00 40,000.00",
            "TAXES",
            "Federal Income Tax 2,000.00 8,000.00",
            "Social Security Tax 620.00 2,480.00",
            "Medicare Tax 145.00 580.00",
            "PRE-TAX DEDUCTIONS",
            "Traditional 401k 735.00 2,940.00",
        ]
    )
    scan_res = await client.post(
        "/api/documents/upload",
        headers=hdr,
        data={"person_id": person_id, "process_sync": "true"},
        files=[("files", ("scanned_sequoia.pdf", scanned_pdf, "application/pdf"))],
    )
    assert scan_res.status_code == 200
    item0 = scan_res.json()["results"][0]
    assert item0["isScanned"] is True
    assert item0["status"] == "VALID"

    # 2. Upload a digital ADP stub with an UNRECOGNIZED name ('Jordan Wrongperson') -> Quarantined!
    mismatch_pdf = _create_digital_pdf(
        [
            "ADP EARNINGS STATEMENT",
            "Company Name: Nimbus Cloud Corp",
            "EIN: 94-7654321",
            "Employee Name: Jordan Wrongperson",
            "Pay Date: 05/01/2026",
            "Gross Pay: $5,000.00",
            "Net Pay: $3,800.00",
            "EARNINGS",
            "Regular Salary 5,000.00",
            "TAXES",
            "Federal Income Tax 900.00",
            "PRE-TAX DEDUCTIONS",
            "MYSTERY WELLNESS CODE 300.00",
        ]
    )
    quar_res = await client.post(
        "/api/documents/upload",
        headers=hdr,
        data={"person_id": person_id, "process_sync": "true"},
        files=[("files", ("mismatch.pdf", mismatch_pdf, "application/pdf"))],
    )
    quar_stub_id = quar_res.json()["results"][0]["paystubId"]
    assert quar_res.json()["results"][0]["status"] == "NEEDS_REVIEW"

    # Analytics excludes NEEDS_REVIEW quarantined paystubs ($10,000 only, not $15,000)
    an_before = await client.post(
        "/graphql",
        headers=hdr,
        json={"query": "{ compensationAnalytics { grossPayCents } }"},
    )
    assert an_before.json()["data"]["compensationAnalytics"]["grossPayCents"] == 1_000_000

    # Approve review & teach Paystubr that 'MYSTERY WELLNESS CODE' == PRE_TAX_DEDUCTION:HSA_EE
    approve_res = await client.post(
        "/graphql",
        headers=hdr,
        json={
            "query": """
            mutation($id: String!) {
                approvePaystubReview(
                    paystubId: $id,
                    lineItems: [
                        { category: "EARNING", canonicalType: "BASE", rawLabel: "Regular Salary", currentCents: 500000 },
                        { category: "TAX", canonicalType: "FED_INCOME", rawLabel: "Federal Income Tax", currentCents: 90000 },
                        { category: "PRE_TAX_DEDUCTION", canonicalType: "HSA_EE", rawLabel: "MYSTERY WELLNESS CODE", currentCents: 30000 }
                    ],
                    addExtractedNameAsLegal: true,
                    legalNameKind: "ALIAS"
                ) { reviewStatus }
            }
            """,
            "variables": {"id": quar_stub_id},
        },
    )
    assert approve_res.json()["data"]["approvePaystubReview"]["reviewStatus"] == "VALID"

    # Next paystub with 'MYSTERY WELLNESS CODE' & alias name automatically classifies & validates!
    next_pdf = _create_digital_pdf(
        [
            "ADP EARNINGS STATEMENT",
            "Company Name: Nimbus Cloud Corp",
            "EIN: 94-7654321",
            "Employee Name: Jordan Wrongperson",
            "Pay Date: 05/15/2026",
            "Gross Pay: $5,000.00",
            "Net Pay: $3,800.00",
            "EARNINGS",
            "Regular Salary 5,000.00",
            "TAXES",
            "Federal Income Tax 900.00",
            "PRE-TAX DEDUCTIONS",
            "MYSTERY WELLNESS CODE 300.00",
        ]
    )
    next_res = await client.post(
        "/api/documents/upload",
        headers=hdr,
        data={"person_id": person_id, "process_sync": "true"},
        files=[("files", ("next_stub.pdf", next_pdf, "application/pdf"))],
    )
    assert next_res.json()["results"][0]["status"] == "VALID"
