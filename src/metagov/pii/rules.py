"""Deterministic PII detection from column names and sample values.

Cheap, explainable and offline. Anything it is confident about never needs an
LLM call; ambiguous columns are escalated by the HybridClassifier.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import Column
from .categories import PIICategory as C


@dataclass(frozen=True)
class PIIFinding:
    column: str
    category: C
    confidence: float
    source: str  # "name" | "values" | "llm"
    reason: str


# Column-name tokens. Matched against snake/camel-case tokens, not substrings,
# so `email_opt_in` is ambiguous (escalated) rather than a false positive.
_NAME_RULES: list[tuple[C, set[str], float]] = [
    (C.EMAIL, {"email", "e_mail", "mail"}, 0.75),
    (C.PHONE, {"phone", "mobile", "msisdn", "telephone", "tel"}, 0.75),
    (C.NATIONAL_ID, {"ssn", "national_id", "nationalid", "emirates_id", "nin", "tax_id"}, 0.85),
    (C.PASSPORT, {"passport", "passport_no", "passport_number"}, 0.85),
    (C.CREDIT_CARD, {"card_number", "pan", "cc_number", "credit_card"}, 0.85),
    (C.IBAN, {"iban"}, 0.9),
    (C.IP_ADDRESS, {"ip", "ip_address", "ipaddr", "client_ip"}, 0.75),
    (C.PERSON_NAME, {"first_name", "last_name", "full_name", "firstname", "lastname", "surname", "given_name"}, 0.8),
    (C.DATE_OF_BIRTH, {"dob", "date_of_birth", "birth_date", "birthdate"}, 0.85),
    (C.ADDRESS, {"address", "street", "address_line1", "address_line_1", "postcode", "zip_code"}, 0.7),
]

_VALUE_PATTERNS: list[tuple[C, re.Pattern[str]]] = [
    (C.EMAIL, re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")),
    (C.PHONE, re.compile(r"^\+?\d[\d\s()-]{6,18}\d$")),
    (C.NATIONAL_ID, re.compile(r"^(\d{3}-\d{2}-\d{4}|784-?\d{4}-?\d{7}-?\d)$")),  # US SSN, UAE Emirates ID
    (C.IBAN, re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")),
    (C.IP_ADDRESS, re.compile(r"^(\d{1,3}\.){3}\d{1,3}$")),
    (C.CREDIT_CARD, re.compile(r"^\d{13,19}$")),
]


def _tokens(name: str) -> list[str]:
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()
    parts = [p for p in re.split(r"[^a-z0-9]+", snake) if p]
    # Include joined bigrams so `first_name` matches as a whole token too.
    return parts + ["_".join(parts[i:i + 2]) for i in range(len(parts) - 1)] + ["_".join(parts)]


def luhn_valid(number: str) -> bool:
    digits = [int(d) for d in number if d.isdigit()]
    if len(digits) < 13:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


class RuleBasedDetector:
    def __init__(self, min_value_match_ratio: float = 0.8):
        self.min_ratio = min_value_match_ratio

    def detect(self, column: Column, samples: list[str] | None = None) -> list[PIIFinding]:
        findings = self._by_name(column) + self._by_values(column, samples or [])
        # Keep the strongest finding per category.
        best: dict[C, PIIFinding] = {}
        for f in findings:
            if f.category not in best or f.confidence > best[f.category].confidence:
                best[f.category] = f
        return sorted(best.values(), key=lambda f: -f.confidence)

    def _by_name(self, column: Column) -> list[PIIFinding]:
        toks = set(_tokens(column.name))
        return [
            PIIFinding(column.name, cat, conf, "name", f"column name matches '{sorted(toks & words)[0]}'")
            for cat, words, conf in _NAME_RULES
            if toks & words
        ]

    def _by_values(self, column: Column, samples: list[str]) -> list[PIIFinding]:
        values = [str(v).strip() for v in samples if v is not None and str(v).strip()]
        if not values:
            return []
        out = []
        for cat, pat in _VALUE_PATTERNS:
            ok = [v for v in values if pat.match(v.replace(" ", "") if cat is C.IBAN else v)]
            if cat is C.CREDIT_CARD:
                ok = [v for v in ok if luhn_valid(v)]
            if cat is C.PHONE:
                # E.164 allows at most 15 digits; long Luhn-valid digit runs are card numbers.
                ok = [v for v in ok if 8 <= sum(ch.isdigit() for ch in v) <= 15
                      and not (v.isdigit() and len(v) >= 13 and luhn_valid(v))]
            if cat is C.IP_ADDRESS:
                ok = [v for v in ok if all(0 <= int(o) <= 255 for o in v.split("."))]
            ratio = len(ok) / len(values)
            if ratio >= self.min_ratio:
                conf = round(0.6 + 0.35 * ratio, 2)
                out.append(PIIFinding(column.name, cat, conf, "values",
                                      f"{len(ok)}/{len(values)} sample values match {cat.value} pattern"))
        return out
