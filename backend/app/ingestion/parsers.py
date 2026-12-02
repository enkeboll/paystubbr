from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.ingestion.taxonomy import classify_line_item_label


class ExtractedLineItem(BaseModel):
    category: str
    canonical_type: str
    raw_label: str
    current_cents: int
    ytd_cents: int | None = None


class ExtractedPaystubData(BaseModel):
    vendor: str = "GENERIC"
    employer_name: str | None = None
    employer_ein: str | None = None
    employee_name: str | None = None
    employee_zip: str | None = None
    pay_date: date | None = None
    period_start: date | None = None
    period_end: date | None = None
    gross_cents: int = 0
    net_cents: int = 0
    hours_worked: float | None = None
    line_items: list[ExtractedLineItem] = Field(default_factory=list)


class ExtractedW2Data(BaseModel):
    tax_year: int
    employer_name: str
    employer_ein: str | None = None
    employee_name: str | None = None
    employee_zip: str | None = None
    box1_wages_cents: int = 0
    box2_fed_tax_cents: int = 0
    box3_ss_wages_cents: int = 0
    box4_ss_tax_cents: int = 0
    box5_medicare_wages_cents: int = 0
    box6_medicare_tax_cents: int = 0
    box12_items: list[dict[str, Any]] = Field(default_factory=list)
    box14_items: list[dict[str, Any]] = Field(default_factory=list)
    state_local_items: list[dict[str, Any]] = Field(default_factory=list)


_MONEY_TOKEN_RE = re.compile(r"\(?-?\$?\d{1,3}(?:,\d{3})*\.\d{2}\)?|-?\$?\d+\.\d{2}")
_DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%b %d, %Y", "%B %d, %Y")


def parse_money_to_cents(raw: str) -> int:
    s = raw.strip()
    negative = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    cleaned = re.sub(r"[^0-9.]", "", s)
    if not cleaned:
        return 0
    try:
        dec = (Decimal(cleaned) * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        cents = int(dec)
        return -cents if negative else cents
    except InvalidOperation:
        return 0


def parse_flexible_date(raw: str) -> date | None:
    candidate = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(candidate, fmt).date()
        except ValueError:
            continue
    return None


def detect_document_kind_and_vendor(text: str) -> tuple[str, str]:
    upper = text.upper()
    if "FORM W-2" in upper or "WAGE AND TAX STATEMENT" in upper:
        return ("W2", "IRS_W2")
    if "RIPPLING" in upper:
        return ("PAYSTUB", "RIPPLING")
    if "SEQUOIA" in upper:
        return ("PAYSTUB", "SEQUOIA")
    if "ADP" in upper or "EARNINGS STATEMENT" in upper:
        return ("PAYSTUB", "ADP")
    return ("PAYSTUB", "GENERIC")


def _extract_common_header_fields(text: str) -> dict[str, Any]:
    info: dict[str, Any] = {
        "employer_name": None,
        "employer_ein": None,
        "employee_name": None,
        "employee_zip": None,
        "pay_date": None,
        "period_start": None,
        "period_end": None,
        "gross_cents": 0,
        "net_cents": 0,
        "hours_worked": None,
    }

    ein_m = re.search(r"\b(\d{2}-\d{7})\b", text)
    if ein_m:
        info["employer_ein"] = ein_m.group(1)

    emp_name_m = re.search(
        r"(?:Employee(?:\s*Name)?|Pay\s*To)\s*[:\-]\s*([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ ,.'\-]{2,60})",
        text,
        re.I,
    )
    if not emp_name_m:
        emp_name_m = re.search(
            r"^\s*Name\s*[:\-]\s*([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ ,.'\-]{2,60})",
            text,
            re.I | re.M,
        )
    if emp_name_m:
        info["employee_name"] = emp_name_m.group(1).splitlines()[0].strip()

    co_m = re.search(
        r"(?:Company(?:\s*Name)?|Employer(?:\s*Name)?)\s*[:\-]\s*([^\n\r]{2,80})",
        text,
        re.I,
    )
    if co_m:
        info["employer_name"] = co_m.group(1).strip()

    zip_m = re.search(r",\s*[A-Z]{2}\s+(\d{5})(?:-\d{4})?\b", text)
    if zip_m:
        info["employee_zip"] = zip_m.group(1)

    pay_date_m = re.search(
        r"(?:Pay\s*Date|Check\s*Date|Advice\s*Date)\s*[:\-]?\s*"
        r"(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2}|[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})",
        text,
        re.I,
    )
    if pay_date_m:
        info["pay_date"] = parse_flexible_date(pay_date_m.group(1))

    period_range_m = re.search(
        r"(?:Pay\s*Period|Period)\s*[:\-]?\s*"
        r"(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})\s*(?:-|to|–|through)\s*"
        r"(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})",
        text,
        re.I,
    )
    if period_range_m:
        info["period_start"] = parse_flexible_date(period_range_m.group(1))
        info["period_end"] = parse_flexible_date(period_range_m.group(2))
    else:
        ps_m = re.search(
            r"Period\s*(?:Beginning|Start)\s*[:\-]?\s*(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})",
            text,
            re.I,
        )
        pe_m = re.search(
            r"Period\s*(?:Ending|End)\s*[:\-]?\s*(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})",
            text,
            re.I,
        )
        if ps_m:
            info["period_start"] = parse_flexible_date(ps_m.group(1))
        if pe_m:
            info["period_end"] = parse_flexible_date(pe_m.group(1))

    gross_m = re.search(
        r"(?:Gross\s*Pay|Total\s*Gross(?:\s*Earnings)?|Current\s*Gross)\s*[:\-]?\s*"
        r"(\$?\d{1,3}(?:,\d{3})*\.\d{2}|\$?\d+\.\d{2})",
        text,
        re.I,
    )
    if gross_m:
        info["gross_cents"] = parse_money_to_cents(gross_m.group(1))

    net_m = re.search(
        r"(?:Net\s*Pay|Take\s*Home(?:\s*Pay)?|Total\s*Net(?:\s*Pay)?)\s*[:\-]?\s*"
        r"(\$?\d{1,3}(?:,\d{3})*\.\d{2}|\$?\d+\.\d{2})",
        text,
        re.I,
    )
    if net_m:
        info["net_cents"] = parse_money_to_cents(net_m.group(1))

    hrs_m = re.search(r"(?:Total\s*Hours|Hours\s*Worked)\s*[:\-]?\s*(\d+(?:\.\d{1,2})?)", text, re.I)
    if hrs_m:
        info["hours_worked"] = float(hrs_m.group(1))

    return info


_SECTION_HEADER_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\s*(EARNINGS|GROSS\s*EARNINGS|COMPENSATION)\b", re.I), "EARNING"),
    (re.compile(r"^\s*(EMPLOYEE\s*TAXES|STATUTORY\s*DEDUCTIONS|TAXES|TAX\s*WITHHOLDINGS)\b", re.I), "TAX"),
    (re.compile(r"^\s*(PRE[\s\-]*TAX\s*DEDUCTIONS|BEFORE[\s\-]*TAX\s*DEDUCTIONS)\b", re.I), "PRE_TAX_DEDUCTION"),
    (re.compile(r"^\s*(POST[\s\-]*TAX\s*DEDUCTIONS|AFTER[\s\-]*TAX\s*DEDUCTIONS)\b", re.I), "POST_TAX_DEDUCTION"),
    (
        re.compile(r"^\s*(EMPLOYER\s*(?:PAID\s*)?(?:BENEFITS|CONTRIBUTIONS)|MEMO\s*ITEMS)\b", re.I),
        "EMPLOYER_CONTRIBUTION",
    ),
    (re.compile(r"^\s*DEDUCTIONS\b", re.I), "PRE_TAX_DEDUCTION"),
]

_SUMMARY_SKIP_RE = re.compile(
    r"^\s*(TOTAL|SUBTOTAL|GROSS\s*PAY|NET\s*PAY|TAKE\s*HOME|DIRECT\s*DEPOSIT|CHECKING|SAVINGS|"
    r"PAY\s*SUMMARY|SUMMARY|FEDERAL\s*TAXABLE\s*WAGES)\b",
    re.I,
)


def parse_paystub_deterministic(
    text: str,
    vendor: str,
    learned_rules: dict[str, tuple[str, str]] | None = None,
) -> ExtractedPaystubData:
    """
    Deterministic parser handling ADP, Rippling, Sequoia, and structured tabular paystubs.
    """
    hdr = _extract_common_header_fields(text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # Fallback employer name from top non-generic banner line for ADP / Rippling / Sequoia
    if not hdr["employer_name"] and lines:
        for top_line in lines[:5]:
            up = top_line.upper()
            if (
                not any(k in up for k in ("EARNINGS STATEMENT", "PAYSLIP", "PAY STUB", "RIPPLING", "SEQUOIA", "ADP"))
                and len(top_line) >= 3
            ):
                hdr["employer_name"] = top_line
                break

    current_section: str | None = None
    items: list[ExtractedLineItem] = []

    for line in lines:
        matched_section = False
        for sec_re, sec_name in _SECTION_HEADER_PATTERNS:
            if sec_re.search(line) and not _MONEY_TOKEN_RE.search(line):
                current_section = sec_name
                matched_section = True
                break
        if matched_section or _SUMMARY_SKIP_RE.search(line):
            continue

        money_matches = list(_MONEY_TOKEN_RE.finditer(line))
        if not money_matches:
            continue

        first_money_idx = money_matches[0].start()
        label_part = line[:first_money_idx].strip(" :-|\t")
        # Strip trailing rate/hours columns (e.g., "Regular Salary  80.00  62.50")
        label_part = re.sub(r"(?:\s+\d+(?:\.\d{1,4})?){1,2}\s*$", "", label_part).strip()
        if len(label_part) < 2 or re.fullmatch(r"[\d\s/.\-]+", label_part):
            continue
        if any(
            skip in label_part.upper() for skip in ("PAY DATE", "CHECK DATE", "PAY PERIOD", "PERIOD END", "ACCOUNT")
        ):
            continue

        # In ADP / Rippling / Sequoia tables:
        # - 1 money token: current_cents
        # - 2 money tokens: (current_cents, ytd_cents)
        # - 3+ money tokens (e.g. Rate, Current, YTD): last two are (current_cents, ytd_cents)
        amounts = [abs(parse_money_to_cents(m.group(0))) for m in money_matches]
        if len(amounts) == 1:
            curr_cents, ytd_cents = amounts[0], None
        elif len(amounts) == 2:
            curr_cents, ytd_cents = amounts[0], amounts[1]
        else:
            curr_cents, ytd_cents = amounts[-2], amounts[-1]

        category, canonical = classify_line_item_label(
            label_part, section_hint=current_section, learned_rules=learned_rules
        )
        items.append(
            ExtractedLineItem(
                category=category,
                canonical_type=canonical,
                raw_label=label_part,
                current_cents=curr_cents,
                ytd_cents=ytd_cents,
            )
        )

    gross_cents = hdr["gross_cents"]
    if gross_cents == 0:
        gross_cents = sum(i.current_cents for i in items if i.category == "EARNING")

    net_cents = hdr["net_cents"]
    if net_cents == 0 and gross_cents > 0:
        ded = sum(i.current_cents for i in items if i.category in ("TAX", "PRE_TAX_DEDUCTION", "POST_TAX_DEDUCTION"))
        if gross_cents >= ded:
            net_cents = gross_cents - ded

    return ExtractedPaystubData(
        vendor=vendor,
        employer_name=hdr["employer_name"],
        employer_ein=hdr["employer_ein"],
        employee_name=hdr["employee_name"],
        employee_zip=hdr["employee_zip"],
        pay_date=hdr["pay_date"],
        period_start=hdr["period_start"],
        period_end=hdr["period_end"],
        gross_cents=gross_cents,
        net_cents=net_cents,
        hours_worked=hdr["hours_worked"],
        line_items=items,
    )


def parse_w2_deterministic(text: str) -> ExtractedW2Data:
    """Parses IRS Form W-2 PDF text into structured Boxes 1-20, Box 12, and Box 14."""
    year_m = re.search(r"(?:Tax\s*Year|Form\s*W-2\s*|Statement\s+)(20\d{2}|19\d{2})\b", text, re.I)
    if not year_m:
        year_m = re.search(r"\b(20[0-3]\d)\b", text)
    tax_year = int(year_m.group(1)) if year_m else date.today().year - 1

    ein_m = re.search(r"\b(\d{2}-\d{7})\b", text)
    employer_ein = ein_m.group(1) if ein_m else None

    emp_m = re.search(r"Employer(?:'s)?\s*name[^\n:]*[:\-]\s*([^\n]+)", text, re.I)
    employer_name = emp_m.group(1).strip() if emp_m else "Unknown Employer"

    ee_m = re.search(r"Employee(?:'s)?\s*name[^\n:]*[:\-]\s*([^\n]+)", text, re.I)
    employee_name = ee_m.group(1).strip() if ee_m else None

    zip_m = re.search(r",\s*[A-Z]{2}\s+(\d{5})(?:-\d{4})?\b", text)
    employee_zip = zip_m.group(1) if zip_m else None

    def _box(patterns: list[str]) -> int:
        for pat in patterns:
            m = re.search(pat, text, re.I)
            if m:
                return abs(parse_money_to_cents(m.group(1)))
        return 0

    money_cap = r"(\$?\d{1,3}(?:,\d{3})*\.\d{2}|\$?\d+\.\d{2})"
    box1 = _box([rf"Box\s*1\b[^\n\d$]*{money_cap}", rf"1\s+Wages,\s*tips[^\n\d$]*{money_cap}"])
    box2 = _box([rf"Box\s*2\b[^\n\d$]*{money_cap}", rf"2\s+Federal\s+income\s+tax[^\n\d$]*{money_cap}"])
    box3 = _box([rf"Box\s*3\b[^\n\d$]*{money_cap}", rf"3\s+Social\s+security\s+wages[^\n\d$]*{money_cap}"])
    box4 = _box([rf"Box\s*4\b[^\n\d$]*{money_cap}", rf"4\s+Social\s+security\s+tax[^\n\d$]*{money_cap}"])
    box5 = _box([rf"Box\s*5\b[^\n\d$]*{money_cap}", rf"5\s+Medicare\s+wages[^\n\d$]*{money_cap}"])
    box6 = _box([rf"Box\s*6\b[^\n\d$]*{money_cap}", rf"6\s+Medicare\s+tax[^\n\d$]*{money_cap}"])

    box12_items: list[dict[str, Any]] = []
    for m12 in re.finditer(rf"Box\s*12[a-d]?\s*[:\-]?\s*([A-Z]{{1,2}})\s+{money_cap}", text, re.I):
        box12_items.append({"code": m12.group(1).upper(), "amount_cents": abs(parse_money_to_cents(m12.group(2)))})

    box14_items: list[dict[str, Any]] = []
    for m14 in re.finditer(rf"Box\s*14\s*[:\-]?\s*([A-Za-z0-9 /\-]+?)\s+{money_cap}", text, re.I):
        lbl = m14.group(1).strip()
        _, canonical = classify_line_item_label(lbl)
        box14_items.append(
            {
                "label": lbl,
                "amount_cents": abs(parse_money_to_cents(m14.group(2))),
                "canonical_type": canonical,
            }
        )

    state_items: list[dict[str, Any]] = []
    for mst in re.finditer(
        rf"(?:Box\s*15|State)\s*[:\-]?\s*([A-Z]{{2}})[^\n]*?(?:Box\s*16|Wages)?\s*[:\-]?\s*{money_cap}"
        rf"[^\n]*?(?:Box\s*17|Tax)?\s*[:\-]?\s*{money_cap}",
        text,
        re.I,
    ):
        state_items.append(
            {
                "state": mst.group(1).upper(),
                "state_wages_cents": abs(parse_money_to_cents(mst.group(2))),
                "state_tax_cents": abs(parse_money_to_cents(mst.group(3))),
                "locality": None,
                "local_wages_cents": 0,
                "local_tax_cents": 0,
            }
        )

    return ExtractedW2Data(
        tax_year=tax_year,
        employer_name=employer_name,
        employer_ein=employer_ein,
        employee_name=employee_name,
        employee_zip=employee_zip,
        box1_wages_cents=box1,
        box2_fed_tax_cents=box2,
        box3_ss_wages_cents=box3,
        box4_ss_tax_cents=box4,
        box5_medicare_wages_cents=box5,
        box6_medicare_tax_cents=box6,
        box12_items=box12_items,
        box14_items=box14_items,
        state_local_items=state_items,
    )


async def extract_paystub_with_ai_fallback(raw_text: str) -> ExtractedPaystubData | None:
    """
    Pluggable AI structured-extraction fallback (Gemini, OpenAI, or local Ollama).
    Strictly disabled unless AI_EXTRACTOR_PROVIDER is explicitly enabled in config.
    """
    settings = get_settings()
    if settings.ai_extractor_provider == "disabled":
        return None

    schema_prompt = (
        "Extract paystub fields from the text below into JSON matching keys: "
        "employer_name, employer_ein, employee_name, employee_zip, pay_date (YYYY-MM-DD), "
        "period_start (YYYY-MM-DD), period_end (YYYY-MM-DD), gross_cents (integer cents), "
        "net_cents (integer cents), hours_worked (number|null), and line_items "
        "[{category: EARNING|TAX|PRE_TAX_DEDUCTION|POST_TAX_DEDUCTION|EMPLOYER_CONTRIBUTION, "
        "canonical_type, raw_label, current_cents, ytd_cents}].\n\nTEXT:\n" + raw_text[:12000]
    )

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            if settings.ai_extractor_provider == "ollama":
                resp = await client.post(
                    f"{settings.ollama_base_url.rstrip('/')}/api/generate",
                    json={
                        "model": settings.ai_extractor_model,
                        "prompt": schema_prompt,
                        "format": "json",
                        "stream": False,
                    },
                )
                resp.raise_for_status()
                payload = json.loads(resp.json()["response"])
            elif settings.ai_extractor_provider == "openai" and settings.ai_extractor_api_key:
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {settings.ai_extractor_api_key}"},
                    json={
                        "model": settings.ai_extractor_model,
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "user", "content": schema_prompt}],
                    },
                )
                resp.raise_for_status()
                payload = json.loads(resp.json()["choices"][0]["message"]["content"])
            elif settings.ai_extractor_provider == "gemini" and settings.ai_extractor_api_key:
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{settings.ai_extractor_model}:generateContent"
                )
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": settings.ai_extractor_api_key},
                    json={
                        "contents": [{"parts": [{"text": schema_prompt}]}],
                        "generationConfig": {"responseMimeType": "application/json"},
                    },
                )
                resp.raise_for_status()
                text_out = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                payload = json.loads(text_out)
            else:
                return None

        payload["vendor"] = f"AI_{settings.ai_extractor_provider.upper()}"
        return ExtractedPaystubData.model_validate(payload)
    except Exception:
        return None
