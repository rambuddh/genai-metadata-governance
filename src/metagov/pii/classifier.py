"""Hybrid PII classification: rules first, LLM only for what rules can't settle."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from ..models import Column, TableSchema
from .categories import PIICategory
from .llm import LLMClient
from .rules import PIIFinding, RuleBasedDetector

SYSTEM_PROMPT = """You classify database columns for a data governance catalog.
Decide whether the column holds personally identifiable information (PII).
Allowed categories: {categories}.
Answer with ONLY a JSON object: {{"category": <one allowed category or null>, "confidence": <0..1>, "reason": <short string>}}."""


_TEXT_TYPES = ("string", "varchar", "char", "text")


def _is_text_type(data_type: str) -> bool:
    return data_type.lower().startswith(_TEXT_TYPES)


def mask_value(value: str, max_len: int = 32) -> str:
    """Keep the *shape* of a value without its content: 'Ana.K@x.io' -> 'Aaa.A@a.aa'."""
    v = str(value)[:max_len]
    v = re.sub(r"[A-Z]", "A", v)
    v = re.sub(r"[a-z]", "a", v)
    return re.sub(r"\d", "9", v)


@dataclass
class ColumnClassification:
    table: str
    column: str
    data_type: str
    category: PIICategory | None
    confidence: float
    source: str  # "rules" | "llm" | "rules+llm" | "none"
    reasons: list[str] = field(default_factory=list)

    @property
    def is_pii(self) -> bool:
        return self.category is not None


class HybridClassifier:
    """
    rules confidence >= accept_threshold   -> accept, no LLM call (cheap, explainable)
    rules below threshold, or none at all  -> ask the LLM (if configured)
    LLM agrees with rules                  -> confidence boosted
    LLM answer invalid / call fails        -> fall back to the rules result
    """

    def __init__(self, llm: LLMClient | None = None, accept_threshold: float = 0.8,
                 send_raw_samples: bool = False, max_samples: int = 5):
        self.rules = RuleBasedDetector()
        self.llm = llm
        self.accept_threshold = accept_threshold
        self.send_raw_samples = send_raw_samples
        self.max_samples = max_samples
        self.llm_calls = 0

    def classify_table(self, table: TableSchema, samples: dict[str, list[str]] | None = None
                       ) -> list[ColumnClassification]:
        samples = {k.lower(): v for k, v in (samples or {}).items()}
        return [self.classify_column(table, c, samples.get(c.name.lower(), [])) for c in table.columns]

    def classify_column(self, table: TableSchema, column: Column, samples: list[str]
                        ) -> ColumnClassification:
        findings = self.rules.detect(column, samples)
        top = findings[0] if findings else None
        result = ColumnClassification(
            table.fqn, column.name, column.data_type,
            top.category if top else None, top.confidence if top else 0.0,
            "rules" if top else "none", [f.reason for f in findings],
        )
        if (top and top.confidence >= self.accept_threshold) or self.llm is None:
            return result
        if top is None and not _is_text_type(column.data_type):
            return result  # numeric/temporal/boolean column with no PII signal: not worth a call

        llm_finding = self._ask_llm(table, column, samples)
        if llm_finding is None:
            return result
        if llm_finding.category is None:
            # LLM says "not PII": only override weak, name-only rule hits.
            if top and top.source == "name" and llm_finding.confidence >= 0.8:
                return ColumnClassification(table.fqn, column.name, column.data_type, None,
                                            llm_finding.confidence, "rules+llm",
                                            result.reasons + [f"llm: {llm_finding.reason}"])
            return result
        if top and top.category == llm_finding.category:
            conf = round(min(0.99, max(top.confidence, llm_finding.confidence) + 0.1), 2)
            return ColumnClassification(table.fqn, column.name, column.data_type, top.category, conf,
                                        "rules+llm", result.reasons + [f"llm: {llm_finding.reason}"])
        if top is None or llm_finding.confidence > top.confidence:
            return ColumnClassification(table.fqn, column.name, column.data_type, llm_finding.category,
                                        llm_finding.confidence, "llm",
                                        result.reasons + [f"llm: {llm_finding.reason}"])
        return result

    def _ask_llm(self, table: TableSchema, column: Column, samples: list[str]) -> PIIFinding | None:
        shown = samples[: self.max_samples]
        if not self.send_raw_samples:
            shown = [mask_value(s) for s in shown]
        user = (
            f"Table: {table.fqn}\n"
            f"Column: {column.name} ({column.data_type})"
            + (f" -- {column.comment}" if column.comment else "") + "\n"
            f"Other columns: {', '.join(c.name for c in table.columns if c.name != column.name)}\n"
            f"Sample values{' (masked: letters->a/A, digits->9)' if not self.send_raw_samples else ''}: {shown}"
        )
        system = SYSTEM_PROMPT.format(categories=", ".join(c.value for c in PIICategory))
        self.llm_calls += 1
        try:
            return parse_llm_answer(column.name, self.llm.complete(system, user))  # type: ignore[union-attr]
        except Exception:
            return None


def parse_llm_answer(column: str, raw: str) -> PIIFinding | None:
    """Parse the model's JSON, tolerating code fences and surrounding prose."""
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        conf = float(data.get("confidence", 0))
    except (ValueError, TypeError):
        return None
    if not 0 <= conf <= 1:
        return None
    raw_cat = data.get("category")
    cat = PIICategory.parse(raw_cat)
    if raw_cat not in (None, "", "null", "none") and cat is None:
        return None  # hallucinated category: reject rather than guess
    # category None is represented with a sentinel finding carrying category=None
    return PIIFinding(column, cat, conf, "llm", str(data.get("reason", ""))[:200])  # type: ignore[arg-type]
