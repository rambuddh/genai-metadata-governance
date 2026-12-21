"""Turn classifications into Unity Catalog tag statements."""
from __future__ import annotations

from .pii.classifier import ColumnClassification


def quote_ident(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def quote_fqn(fqn: str) -> str:
    return ".".join(quote_ident(p) for p in fqn.split("."))


def quote_str(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def uc_tag_statements(classifications: list[ColumnClassification], min_confidence: float = 0.7,
                      tag_key: str = "pii") -> list[str]:
    """`ALTER TABLE ... ALTER COLUMN ... SET TAGS` for every confident PII column."""
    stmts = []
    for c in classifications:
        if not c.is_pii or c.confidence < min_confidence:
            continue
        stmts.append(
            f"ALTER TABLE {quote_fqn(c.table)} ALTER COLUMN {quote_ident(c.column)} "
            f"SET TAGS ({quote_str(tag_key)} = {quote_str(c.category.value)}, "  # type: ignore[union-attr]
            f"{quote_str(tag_key + '_confidence')} = {quote_str(f'{c.confidence:.2f}')}, "
            f"{quote_str(tag_key + '_source')} = {quote_str(c.source)});"
        )
    return stmts
