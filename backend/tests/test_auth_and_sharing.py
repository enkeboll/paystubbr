from __future__ import annotations

import io

import httpx
import pytest
from reportlab.pdfgen import canvas


def _make_simple_pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 780
    for ln in lines:
        c.drawString(50, y, ln)
        y -= 18
    c.save()
    return buf.getvalue()


@pytest.mark.asyncio
async def test_invite_gate_sharing_scopes_and_bidirectional_revoke(
    client: httpx.AsyncClient,
) -> None:
    # 1. Registration without invite code fails in INVITE_ONLY mode
    bad_reg = await client.post(
        "/api/auth/register",
        json={
            "email": "alice@example.com",
            "password": "StrongPassword123!",
            "full_legal_name": "Alice Jordan",
        },
    )
    assert bad_reg.status_code == 400

    # 2. Alice registers with bootstrap invite code
    alice_reg = await client.post(
        "/api/auth/register",
        json={
            "email": "alice@example.com",
            "password": "StrongPassword123!",
            "full_legal_name": "Alice Jordan",
            "invite_code": "test-bootstrap-code",
        },
    )
    assert alice_reg.status_code == 200
    alice_hdr = {"Authorization": f"Bearer {alice_reg.json()['token']}"}

    # Fetch Alice's 1:1 PersonProfile & create a signup invite for Bob
    gql_me = await client.post(
        "/graphql",
        headers=alice_hdr,
        json={
            "query": """
            mutation SetupAlice {
                createSignupInvite(invitedEmail: "bob@example.com") { token url }
            }
            """
        },
    )
    bob_signup_token = gql_me.json()["data"]["createSignupInvite"]["token"]

    me_resp = await client.post(
        "/graphql",
        headers=alice_hdr,
        json={"query": "{ me { id profile { id displayName } } }"},
    )
    alice_person_id = me_resp.json()["data"]["me"]["profile"]["id"]

    # Upload a valid paystub PDF for Alice
    pdf_bytes = _make_simple_pdf(
        [
            "RIPPLING",
            "Company Name: Acme Robotics Inc",
            "EIN: 12-3456789",
            "Employee Name: Alice Jordan",
            "Pay Date: 05/15/2026",
            "Pay Period: 05/01/2026 - 05/15/2026",
            "Gross Pay: $8,000.00",
            "Net Pay: $5,400.00",
            "EARNINGS",
            "Regular Salary  8,000.00  40,000.00",
            "TAXES",
            "Federal Income Tax  1,400.00  7,000.00",
            "Social Security Tax  496.00  2,480.00",
            "Medicare Tax  116.00  580.00",
            "CA State Income Tax  388.00  1,940.00",
            "PRE-TAX DEDUCTIONS",
            "Medical PPO  200.00  1,000.00",
        ]
    )
    up_res = await client.post(
        "/api/documents/upload",
        headers=alice_hdr,
        data={"person_id": alice_person_id, "process_sync": "true"},
        files=[("files", ("alice_stub.pdf", pdf_bytes, "application/pdf"))],
    )
    assert up_res.status_code == 200
    doc_id = up_res.json()["results"][0]["documentId"]
    assert up_res.json()["results"][0]["status"] == "VALID"

    # Alice configures a private Rippling ProviderConnection
    emp_q = await client.post(
        "/graphql",
        headers=alice_hdr,
        json={"query": "{ me { profile { employments { id } } } }"},
    )
    alice_emp_id = emp_q.json()["data"]["me"]["profile"]["employments"][0]["id"]
    await client.post(
        "/graphql",
        headers=alice_hdr,
        json={
            "query": """
            mutation($empId: String!) {
                createProviderConnection(
                    employmentId: $empId,
                    providerKey: "RIPPLING",
                    displayLabel: "Alice Private Rippling",
                    username: "alice@acme.io",
                    password: "secret"
                ) { id }
            }
            """,
            "variables": {"empId": alice_emp_id},
        },
    )

    # 3. Bob registers his own distinct login using Alice's signup invite
    client.cookies.clear()
    bob_reg = await client.post(
        "/api/auth/register",
        json={
            "email": "bob@example.com",
            "password": "BobStrongPassword123!",
            "full_legal_name": "Bob Rivera",
            "invite_code": bob_signup_token,
        },
    )
    assert bob_reg.status_code == 200
    bob_hdr = {"Authorization": f"Bearer {bob_reg.json()['token']}"}
    client.cookies.clear()

    # Before sharing, Bob cannot read Alice's PDF
    unauth_pdf = await client.get(f"/api/documents/{doc_id}/pdf", headers=bob_hdr)
    assert unauth_pdf.status_code in (403, 404)

    # 4. Alice invites Bob with ANALYTICS_READ scope
    share_res = await client.post(
        "/graphql",
        headers=alice_hdr,
        json={
            "query": """
            mutation {
                createAccountShareInvite(scope: "ANALYTICS_READ", invitedEmail: "bob@example.com") {
                    id token
                }
            }
            """
        },
    )
    share_id = share_res.json()["data"]["createAccountShareInvite"]["id"]
    share_token = share_res.json()["data"]["createAccountShareInvite"]["token"]

    # Bob accepts AND shares his own profile back in 1 click ('FULL_READ')
    accept_res = await client.post(
        "/graphql",
        headers=bob_hdr,
        json={
            "query": """
            mutation($token: String!) {
                acceptAccountShareInvite(token: $token, shareBackScope: "FULL_READ")
            }
            """,
            "variables": {"token": share_token},
        },
    )
    assert accept_res.json()["data"]["acceptAccountShareInvite"] is True

    # Bob can now run combined household analytics including Alice ($8,000 gross)!
    comb_res = await client.post(
        "/graphql",
        headers=bob_hdr,
        json={"query": "{ compensationAnalytics { grossPayCents personIds } }"},
    )
    assert comb_res.json()["data"]["compensationAnalytics"]["grossPayCents"] == 800_000
    assert len(comb_res.json()["data"]["compensationAnalytics"]["personIds"]) == 2

    # ANALYTICS_READ strictly blocks Bob from downloading Alice's raw source PDF!
    pdf_blocked = await client.get(f"/api/documents/{doc_id}/pdf", headers=bob_hdr)
    assert pdf_blocked.status_code == 403

    # And Alice's payroll credentials/connections are NEVER exposed to Bob!
    bob_conns = await client.post(
        "/graphql",
        headers=bob_hdr,
        json={"query": "{ providerConnections { id displayLabel } }"},
    )
    assert bob_conns.json()["data"]["providerConnections"] == []

    # 5. Bob (the grantee!) revokes Alice's share; access immediately drops back to Bob alone
    rev_res = await client.post(
        "/graphql",
        headers=bob_hdr,
        json={
            "query": "mutation($id: String!) { revokeAccountShare(shareId: $id) }",
            "variables": {"id": share_id},
        },
    )
    assert rev_res.json()["data"]["revokeAccountShare"] is True

    after_rev = await client.post(
        "/graphql",
        headers=bob_hdr,
        json={"query": "{ compensationAnalytics { grossPayCents personIds } }"},
    )
    assert after_rev.json()["data"]["compensationAnalytics"]["grossPayCents"] == 0
    assert len(after_rev.json()["data"]["compensationAnalytics"]["personIds"]) == 1
