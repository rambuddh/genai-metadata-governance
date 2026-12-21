"""Markdown report for drift + classification results."""
from __future__ import annotations

from .drift import SchemaChange
from .pii.classifier import ColumnClassification


def render(changes: list[SchemaChange] | None = None,
           classifications: list[ColumnClassification] | None = None,
           review_below: float = 0.8) -> str:
    lines = ["# Metadata governance report", ""]
    if changes is not None:
        breaking = [c for c in changes if c.breaking]
        lines += [f"## Schema drift: {len(changes)} change(s), {len(breaking)} breaking", ""]
        if changes:
            lines += ["| Breaking | Change | Table | Column | Old | New |", "|---|---|---|---|---|---|"]
            for c in changes:
                lines.append(f"| {'yes' if c.breaking else ''} | {c.change_type.value} | {c.table} | "
                             f"{c.column or ''} | {c.old or ''} | {c.new or ''} |")
        lines.append("")
    if classifications is not None:
        pii = [c for c in classifications if c.is_pii]
        review = [c for c in pii if c.confidence < review_below]
        lines += [f"## PII: {len(pii)} of {len(classifications)} column(s) flagged, "
                  f"{len(review)} need human review", ""]
        if pii:
            lines += ["| Table | Column | Category | Confidence | Source | Review |", "|---|---|---|---|---|---|"]
            for c in sorted(pii, key=lambda c: (c.table, c.column)):
                lines.append(f"| {c.table} | {c.column} | {c.category.value} | {c.confidence:.2f} | "  # type: ignore[union-attr]
                             f"{c.source} | {'yes' if c.confidence < review_below else ''} |")
        lines.append("")
    return "\n".join(lines)
