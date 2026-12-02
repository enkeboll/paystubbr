from __future__ import annotations

import re

CATEGORIES = {
    "EARNING",
    "TAX",
    "PRE_TAX_DEDUCTION",
    "POST_TAX_DEDUCTION",
    "EMPLOYER_CONTRIBUTION",
}

CANONICAL_TYPES_BY_CATEGORY: dict[str, set[str]] = {
    "EARNING": {
        "BASE",
        "HOURLY",
        "OVERTIME",
        "BONUS",
        "COMMISSION",
        "RSU_VEST",
        "ISO_NSO_EXERCISE",
        "PTO_PAYOUT",
        "GROSS_UP",
        "OTHER_EARNING",
    },
    "TAX": {
        "FED_INCOME",
        "SOCIAL_SECURITY",
        "MEDICARE",
        "ADDITIONAL_MEDICARE",
        "STATE_INCOME",
        "LOCAL_INCOME",
        "STATE_SDI_PFML",
    },
    "PRE_TAX_DEDUCTION": {
        "MEDICAL",
        "DENTAL",
        "VISION",
        "HSA_EE",
        "FSA_HEALTH",
        "FSA_DEPENDENT",
        "TRADITIONAL_401K",
        "COMMUTER",
        "OTHER_PRE_TAX",
    },
    "POST_TAX_DEDUCTION": {
        "ROTH_401K",
        "AFTER_TAX_401K",
        "ESPP",
        "POST_TAX_INSURANCE",
        "OTHER_POST_TAX",
    },
    "EMPLOYER_CONTRIBUTION": {
        "ER_401K_MATCH",
        "ER_HEALTH_PREMIUM",
        "ER_HSA",
        "ER_OTHER",
    },
}


def normalize_label_key(raw_label: str) -> str:
    return re.sub(r"\s+", " ", (raw_label or "").strip().upper())


_RULES: list[tuple[re.Pattern[str], str, str]] = [
    # Employer Contributions (check before generic 401k/medical keywords)
    (re.compile(r"\b(ER|EMPLOYER)\b.*(401K|MATCH)", re.I), "EMPLOYER_CONTRIBUTION", "ER_401K_MATCH"),
    (
        re.compile(r"\b(ER|EMPLOYER)\b.*(MED|HEALTH|HDHP|PPO|HMO|DENTAL|VISION)", re.I),
        "EMPLOYER_CONTRIBUTION",
        "ER_HEALTH_PREMIUM",
    ),
    (re.compile(r"\b(ER|EMPLOYER)\b.*\bHSA\b", re.I), "EMPLOYER_CONTRIBUTION", "ER_HSA"),
    # Taxes
    (re.compile(r"(FED(ERAL)?\s*(INCOME|WITHHOLDING|WH|TAX|FITW)|FIT\b)", re.I), "TAX", "FED_INCOME"),
    (re.compile(r"(OASDI|SOC(IAL)?\s*SEC(URITY)?|FICA\s*SS)", re.I), "TAX", "SOCIAL_SECURITY"),
    (re.compile(r"ADD(ITIONAL|\'L)?\s*MED(ICARE)?", re.I), "TAX", "ADDITIONAL_MEDICARE"),
    (re.compile(r"(MEDICARE|FICA\s*MED|MED\s*TAX)", re.I), "TAX", "MEDICARE"),
    (re.compile(r"(SDI|CASDI|PFML|FLI|SUI|WA\s*CARES|DISABILITY\s*TAX|FAMILY\s*LEAVE)", re.I), "TAX", "STATE_SDI_PFML"),
    (re.compile(r"(LOCAL|CITY|NYC|YONKERS|COUNTY|MUNI)\s*(INCOME|TAX|WH)?", re.I), "TAX", "LOCAL_INCOME"),
    (
        re.compile(
            r"(\bSIT\b|STATE\s*(INCOME|WITHHOLDING|WH|TAX)|[A-Z]{2}\s*STATE\s*TAX|[A-Z]{2}\s*WITHHOLDING)", re.I
        ),
        "TAX",
        "STATE_INCOME",
    ),
    # Post-Tax Deductions
    (re.compile(r"ROTH\s*(401|403)", re.I), "POST_TAX_DEDUCTION", "ROTH_401K"),
    (re.compile(r"(AFTER[\s\-]*TAX\s*401|MEGA\s*BACKDOOR)", re.I), "POST_TAX_DEDUCTION", "AFTER_TAX_401K"),
    (re.compile(r"\bESPP\b|STOCK\s*PURCHASE", re.I), "POST_TAX_DEDUCTION", "ESPP"),
    (
        re.compile(r"(VOL(UNTARY)?\s*LIFE|LTD|AD&D|CRITICAL\s*ILLNESS|LEGAL\s*PLAN)", re.I),
        "POST_TAX_DEDUCTION",
        "POST_TAX_INSURANCE",
    ),
    # Pre-Tax Deductions
    (re.compile(r"(401\(?K\)?|403\(?B\)?|TRAD(ITIONAL)?\s*401)", re.I), "PRE_TAX_DEDUCTION", "TRADITIONAL_401K"),
    (re.compile(r"\bHSA\b|HEALTH\s*SAVINGS", re.I), "PRE_TAX_DEDUCTION", "HSA_EE"),
    (re.compile(r"(DEP(ENDENT)?\s*CARE|DCFSA)", re.I), "PRE_TAX_DEDUCTION", "FSA_DEPENDENT"),
    (re.compile(r"\bFSA\b|FLEX(IBLE)?\s*SPEND", re.I), "PRE_TAX_DEDUCTION", "FSA_HEALTH"),
    (re.compile(r"DENTAL", re.I), "PRE_TAX_DEDUCTION", "DENTAL"),
    (re.compile(r"VISION|VSP", re.I), "PRE_TAX_DEDUCTION", "VISION"),
    (
        re.compile(r"(MEDICAL|HEALTH|PPO|HDHP|HMO|ANTHEM|KAISER|AETNA|CIGNA|UHC|BLUE\s*CROSS)", re.I),
        "PRE_TAX_DEDUCTION",
        "MEDICAL",
    ),
    (re.compile(r"(COMMUTER|TRANSIT|PARKING)", re.I), "PRE_TAX_DEDUCTION", "COMMUTER"),
    # Earnings
    (re.compile(r"\bRSU\b|RESTRICTED\s*STOCK", re.I), "EARNING", "RSU_VEST"),
    (re.compile(r"\b(NSO|ISO|NQSO)\b|STOCK\s*OPTION", re.I), "EARNING", "ISO_NSO_EXERCISE"),
    (re.compile(r"OVERTIME|\bOT\b|DOUBLE\s*TIME", re.I), "EARNING", "OVERTIME"),
    (re.compile(r"BONUS|SPOT\s*AWARD|SIGN[\s\-]*ON", re.I), "EARNING", "BONUS"),
    (re.compile(r"COMMISSION", re.I), "EARNING", "COMMISSION"),
    (re.compile(r"(\bPTO\b|VACATION|HOLIDAY|SICK\s*PAY)", re.I), "EARNING", "PTO_PAYOUT"),
    (re.compile(r"GROSS[\s\-]*UP|TAX\s*OFFSET", re.I), "EARNING", "GROSS_UP"),
    (re.compile(r"HOURLY", re.I), "EARNING", "HOURLY"),
    (re.compile(r"(REGULAR|SALARY|BASE\s*PAY)", re.I), "EARNING", "BASE"),
]


def classify_line_item_label(
    raw_label: str,
    section_hint: str | None = None,
    learned_rules: dict[str, tuple[str, str]] | None = None,
) -> tuple[str, str]:
    key = normalize_label_key(raw_label)
    if learned_rules and key in learned_rules:
        return learned_rules[key]

    for pattern, category, canonical in _RULES:
        if pattern.search(raw_label):
            if section_hint == "EMPLOYER_CONTRIBUTION" and category != "EMPLOYER_CONTRIBUTION":
                if canonical in ("MEDICAL", "DENTAL", "VISION"):
                    return ("EMPLOYER_CONTRIBUTION", "ER_HEALTH_PREMIUM")
                if canonical == "TRADITIONAL_401K":
                    return ("EMPLOYER_CONTRIBUTION", "ER_401K_MATCH")
                if canonical == "HSA_EE":
                    return ("EMPLOYER_CONTRIBUTION", "ER_HSA")
                return ("EMPLOYER_CONTRIBUTION", "ER_OTHER")
            return (category, canonical)

    if section_hint == "TAX":
        return ("TAX", "STATE_INCOME")
    if section_hint == "PRE_TAX_DEDUCTION":
        return ("PRE_TAX_DEDUCTION", "OTHER_PRE_TAX")
    if section_hint == "POST_TAX_DEDUCTION":
        return ("POST_TAX_DEDUCTION", "OTHER_POST_TAX")
    if section_hint == "EMPLOYER_CONTRIBUTION":
        return ("EMPLOYER_CONTRIBUTION", "ER_OTHER")
    return ("EARNING", "OTHER_EARNING")
