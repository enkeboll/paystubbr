from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from app.models.entities import LegalName

_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v", "esq", "md", "phd"}


def normalize_person_name(raw_name: str) -> str:
    """
    Canonicalizes human names across payroll formatting conventions:
    - Converts 'LAST, FIRST MIDDLE' -> 'first middle last'
    - Preserves Unicode letters, normalizes hyphens to spaces for token comparison
    - Strips honorifics/generational suffixes for base comparison
    """
    cleaned = unicodedata.normalize("NFKC", raw_name or "").strip()
    if not cleaned:
        return ""
    if "," in cleaned:
        parts = [p.strip() for p in cleaned.split(",", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            cleaned = f"{parts[1]} {parts[0]}"
    cleaned = cleaned.lower()
    cleaned = re.sub(r"[.\-_/]+", " ", cleaned)
    cleaned = re.sub(r"[^\w\s]", "", cleaned, flags=re.UNICODE)
    tokens = [t for t in cleaned.split() if t and t not in _SUFFIXES]
    return " ".join(tokens)


def _tokens_match(extracted_norm: str, legal_norm: str) -> bool:
    if not extracted_norm or not legal_norm:
        return False
    if extracted_norm == legal_norm:
        return True
    ext = extracted_norm.split()
    leg = legal_norm.split()
    if len(ext) < 2 or len(leg) < 2:
        return False
    # First and last token must match (or first initial + exact last name, or compound surname overlap)
    first_match = ext[0] == leg[0] or ((len(ext[0]) == 1 or len(leg[0]) == 1) and ext[0][0] == leg[0][0])
    last_match = ext[-1] == leg[-1]
    if not (first_match and last_match):
        return False
    # Optional middle name / middle initial check when both specify middle tokens
    if len(ext) >= 3 and len(leg) >= 3:
        return ext[1] == leg[1] or ext[1][0] == leg[1][0]
    return True


@dataclass(slots=True)
class NameValidationResult:
    is_valid: bool
    severity: str  # OK | INFO | NEEDS_REVIEW
    matched_legal_name: str | None
    code: str
    message: str


def validate_extracted_name(
    extracted_name: str | None,
    legal_names: Sequence[LegalName],
    document_date: date | None = None,
) -> NameValidationResult:
    """
    Validates an extracted paystub/W-2 employee name against the person's LegalName history.
    Accounts for legal name changes (birth/maiden, married, court-ordered) plus a payroll update
    grace window (`grace_days`, default 90 days) after `effective_to`.
    """
    if not extracted_name or not extracted_name.strip():
        return NameValidationResult(
            is_valid=False,
            severity="NEEDS_REVIEW",
            matched_legal_name=None,
            code="NAME_MISSING",
            message="Could not extract an employee name from this document. Please confirm ownership.",
        )

    ext_norm = normalize_person_name(extracted_name)
    if not ext_norm:
        return NameValidationResult(
            is_valid=False,
            severity="NEEDS_REVIEW",
            matched_legal_name=None,
            code="NAME_UNPARSEABLE",
            message=f"Extracted employee name '{extracted_name}' could not be normalized.",
        )

    out_of_window_match: LegalName | None = None

    for ln in legal_names:
        leg_norm = ln.normalized_name or normalize_person_name(ln.full_name)
        if not _tokens_match(ext_norm, leg_norm):
            continue

        if document_date is None:
            return NameValidationResult(
                is_valid=True,
                severity="OK",
                matched_legal_name=ln.full_name,
                code="NAME_MATCHED",
                message=f"Matched legal name '{ln.full_name}'.",
            )

        after_start = ln.effective_from is None or document_date >= ln.effective_from
        before_end = ln.effective_to is None or document_date <= ln.effective_to
        if after_start and before_end:
            return NameValidationResult(
                is_valid=True,
                severity="OK",
                matched_legal_name=ln.full_name,
                code="NAME_MATCHED_ACTIVE",
                message=f"Matched active legal name '{ln.full_name}'.",
            )

        grace_end = ln.effective_to + timedelta(days=ln.grace_days) if ln.effective_to is not None else None
        if after_start and grace_end is not None and document_date <= grace_end:
            return NameValidationResult(
                is_valid=True,
                severity="INFO",
                matched_legal_name=ln.full_name,
                code="NAME_MATCHED_GRACE_WINDOW",
                message=(
                    f"Matched prior legal name '{ln.full_name}' within the "
                    f"{ln.grace_days}-day payroll update grace window."
                ),
            )

        out_of_window_match = ln

    if out_of_window_match is not None:
        return NameValidationResult(
            is_valid=True,
            severity="INFO",
            matched_legal_name=out_of_window_match.full_name,
            code="NAME_MATCHED_HISTORICAL",
            message=(
                f"Matched known legal name '{out_of_window_match.full_name}' "
                f"({out_of_window_match.kind}) outside its primary effective range."
            ),
        )

    return NameValidationResult(
        is_valid=False,
        severity="NEEDS_REVIEW",
        matched_legal_name=None,
        code="IDENTITY_MISMATCH",
        message=(
            f"Extracted employee name '{extracted_name}' does not match any registered legal name. "
            "Confirm or add as a legal name/alias before including in analytics."
        ),
    )
