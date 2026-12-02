from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from app.connectors.base import (
    ConnectorSyncResult,
    HumanChallengeRequiredError,
    PayrollConnector,
    SyncedDocumentPayload,
    generate_totp_code_if_configured,
    request_and_wait_for_mfa_code,
)

_ANTI_BOT_SELECTORS = (
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    "iframe[src*='challenges.cloudflare.com']",
    "[class*='cf-turnstile']",
)


async def _guard_no_captcha_or_bot_gate(page: Any) -> None:
    """
    Behavioral safety guardrail: never solve, click through, wait out, or bypass CAPTCHAs
    or anti-bot challenges. Immediately pause and report back to the user.
    """
    for sel in _ANTI_BOT_SELECTORS:
        if await page.locator(sel).count() > 0:
            raise HumanChallengeRequiredError(
                "Portal presented a human verification challenge. Automated sync paused; "
                "complete interactive sign-in or upload statements directly."
            )
    body_sample = (await page.locator("body").inner_text(timeout=3000)).lower()[:2000]
    if "verify you are human" in body_sample:
        raise HumanChallengeRequiredError("Portal requested human verification. Automated sync paused.")


class BasePlaywrightPortalConnector:
    provider_key: str = "GENERIC"
    portal_login_url: str = ""
    paystubs_url: str = ""
    username_selector: str = "input[type='email'], input[name*='user'], input[id*='user']"
    password_selector: str = "input[type='password']"
    mfa_input_selector: str = "input[autocomplete='one-time-code'], input[name*='otp'], input[name*='code']"
    pdf_link_selector: str = "a[href*='.pdf'], a[href*='statement'], button:has-text('Download')"

    async def sync_documents(
        self,
        *,
        job_id: str,
        owner_user_id: str,
        credentials: dict[str, Any] | None,
        storage_state: dict[str, Any] | None,
    ) -> ConnectorSyncResult:
        from playwright.async_api import async_playwright

        logs: list[str] = [f"Launching isolated Chromium context for {self.provider_key}..."]
        downloaded: list[SyncedDocumentPayload] = []

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                context_kwargs: dict[str, Any] = {"accept_downloads": True}
                if storage_state:
                    context_kwargs["storage_state"] = storage_state
                context = await browser.new_context(**context_kwargs)
                page = await context.new_page()

                await page.goto(self.paystubs_url or self.portal_login_url, wait_until="domcontentloaded")
                await _guard_no_captcha_or_bot_gate(page)

                # Check if session cookie was expired and login form is shown
                if await page.locator(self.username_selector).count() > 0:
                    if not credentials or not credentials.get("username"):
                        raise HumanChallengeRequiredError(
                            f"{self.provider_key} session expired and SSO/interactive login is required."
                        )
                    logs.append(f"Submitting saved {self.provider_key} credentials...")
                    await page.locator(self.username_selector).first.fill(credentials["username"])
                    if await page.locator(self.password_selector).count() == 0:
                        await page.keyboard.press("Enter")
                        await page.wait_for_timeout(1500)
                    await _guard_no_captcha_or_bot_gate(page)

                    if await page.locator(self.password_selector).count() > 0:
                        await page.locator(self.password_selector).first.fill(credentials.get("password", ""))
                        await page.keyboard.press("Enter")
                        await page.wait_for_load_state("domcontentloaded")

                await _guard_no_captcha_or_bot_gate(page)

                # Handle TOTP auto-fill or live interactive MFA handoff
                if await page.locator(self.mfa_input_selector).count() > 0:
                    code = generate_totp_code_if_configured(credentials)
                    if code:
                        logs.append("Generated TOTP code automatically from encrypted vault seed.")
                    else:
                        logs.append("Awaiting interactive MFA code from user over WebSocket...")
                        code = await request_and_wait_for_mfa_code(
                            job_id=job_id,
                            owner_user_id=owner_user_id,
                            prompt_hint=f"Enter the verification code sent by {self.provider_key}",
                        )
                    await page.locator(self.mfa_input_selector).first.fill(code)
                    await page.keyboard.press("Enter")
                    await page.wait_for_load_state("domcontentloaded")

                if self.paystubs_url and page.url != self.paystubs_url:
                    await page.goto(self.paystubs_url, wait_until="domcontentloaded")

                await _guard_no_captcha_or_bot_gate(page)

                links = page.locator(self.pdf_link_selector)
                count = min(await links.count(), 24)
                logs.append(f"Located {count} downloadable statement link(s).")

                with tempfile.TemporaryDirectory() as tmpdir:
                    for idx in range(count):
                        try:
                            async with page.expect_download(timeout=15000) as dl_info:
                                await links.nth(idx).click()
                            dl = await dl_info.value
                            target = Path(tmpdir) / (dl.suggested_filename or f"statement_{idx}.pdf")
                            await dl.save_as(str(target))
                            raw = target.read_bytes()
                            if raw.startswith(b"%PDF"):
                                kind = "W2" if "w2" in target.name.lower() else "PAYSTUB"
                                downloaded.append(
                                    SyncedDocumentPayload(
                                        filename=target.name,
                                        pdf_bytes=raw,
                                        doc_kind_hint=kind,
                                    )
                                )
                        except Exception as exc:
                            logs.append(f"Skipped link #{idx + 1}: {exc}")

                new_state = dict(await context.storage_state())
                await context.close()
                return ConnectorSyncResult(
                    documents=downloaded,
                    updated_storage_state=new_state,
                    logs=logs,
                )
            finally:
                await browser.close()


class AdpConnector(BasePlaywrightPortalConnector):
    provider_key = "ADP"
    portal_login_url = "https://online.adp.com/signin/v1/?APPID=WFNPortal"
    paystubs_url = "https://my.adp.com/static/redbox/"


class RipplingConnector(BasePlaywrightPortalConnector):
    provider_key = "RIPPLING"
    portal_login_url = "https://app.rippling.com/login"
    paystubs_url = "https://app.rippling.com/payroll/paystubs"


class SequoiaConnector(BasePlaywrightPortalConnector):
    provider_key = "SEQUOIA"
    portal_login_url = "https://login.sequoia.com/"
    paystubs_url = "https://px.sequoia.com/pay/paystubs"


CONNECTOR_REGISTRY: dict[str, PayrollConnector] = {
    "ADP": AdpConnector(),
    "RIPPLING": RipplingConnector(),
    "SEQUOIA": SequoiaConnector(),
}


def get_payroll_connector(provider_key: str) -> PayrollConnector:
    key = provider_key.strip().upper()
    if key not in CONNECTOR_REGISTRY:
        raise ValueError(f"Unsupported provider '{provider_key}'. Supported: {sorted(CONNECTOR_REGISTRY)}")
    return CONNECTOR_REGISTRY[key]
