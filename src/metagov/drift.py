"""Schema drift detection between two snapshots of a catalog."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from .models import TableSchema


class ChangeType(str, Enum):
    TABLE_ADDED = "table_added"
    TABLE_DROPPED = "table_dropped"
    COLUMN_ADDED = "column_added"
    COLUMN_DROPPED = "column_dropped"
    TYPE_CHANGED = "type_changed"
    NULLABILITY_CHANGED = "nullability_changed"
    COMMENT_CHANGED = "comment_changed"


@dataclass(frozen=True)
class SchemaChange:
    table: str
    change_type: ChangeType
    column: str | None = None
    old: str | None = None
    new: str | None = None
    breaking: bool = False

    def describe(self) -> str:
        target = f"{self.table}.{self.column}" if self.column else self.table
        detail = f" ({self.old} -> {self.new})" if self.old is not None or self.new is not None else ""
        flag = "BREAKING " if self.breaking else ""
        return f"{flag}{self.change_type.value}: {target}{detail}"


# Integer/float widenings that are safe for readers (Delta type widening semantics).
_WIDENING = {
    "tinyint": {"smallint", "int", "bigint", "double"},
    "byte": {"short", "smallint", "int", "integer", "bigint", "long", "double"},
    "smallint": {"int", "bigint", "double"},
    "short": {"int", "integer", "bigint", "long", "double"},
    "int": {"bigint", "double"},
    "integer": {"bigint", "long", "double"},
    "float": {"double"},
    "date": {"timestamp", "timestamp_ntz"},
}
_DECIMAL = re.compile(r"decimal\((\d+),\s*(\d+)\)")


def is_widening(old: str, new: str) -> bool:
    """True if changing a column from `old` to `new` cannot break existing readers."""
    old, new = old.lower().strip(), new.lower().strip()
    if old == new:
        return True
    if new in _WIDENING.get(old, set()):
        return True
    mo, mn = _DECIMAL.fullmatch(old), _DECIMAL.fullmatch(new)
    if mo and mn:
        p1, s1 = map(int, mo.groups())
        p2, s2 = map(int, mn.groups())
        # Scale may grow only if integer digits are preserved too.
        return s2 >= s1 and (p2 - s2) >= (p1 - s1)
    if new == "string" and (old in {"varchar", "char"} or old.startswith(("varchar(", "char("))):
        return True
    return False


def diff_schemas(old: list[TableSchema], new: list[TableSchema]) -> list[SchemaChange]:
    """Compare two snapshots and return every change, breaking ones first."""
    old_by = {t.fqn.lower(): t for t in old}
    new_by = {t.fqn.lower(): t for t in new}
    changes: list[SchemaChange] = []

    for key in sorted(new_by.keys() - old_by.keys()):
        changes.append(SchemaChange(new_by[key].fqn, ChangeType.TABLE_ADDED))
    for key in sorted(old_by.keys() - new_by.keys()):
        changes.append(SchemaChange(old_by[key].fqn, ChangeType.TABLE_DROPPED, breaking=True))

    for key in sorted(old_by.keys() & new_by.keys()):
        changes.extend(_diff_table(old_by[key], new_by[key]))

    return sorted(changes, key=lambda c: (not c.breaking, c.table, c.column or ""))


def _diff_table(old: TableSchema, new: TableSchema) -> list[SchemaChange]:
    out: list[SchemaChange] = []
    old_cols = {c.name.lower(): c for c in old.columns}
    new_cols = {c.name.lower(): c for c in new.columns}
    t = new.fqn

    for name in new_cols.keys() - old_cols.keys():
        c = new_cols[name]
        # A new NOT NULL column breaks existing writers that don't populate it.
        out.append(SchemaChange(t, ChangeType.COLUMN_ADDED, c.name, None, c.data_type, breaking=not c.nullable))
    for name in old_cols.keys() - new_cols.keys():
        c = old_cols[name]
        out.append(SchemaChange(t, ChangeType.COLUMN_DROPPED, c.name, c.data_type, None, breaking=True))

    for name in old_cols.keys() & new_cols.keys():
        a, b = old_cols[name], new_cols[name]
        if a.data_type.lower() != b.data_type.lower():
            out.append(SchemaChange(t, ChangeType.TYPE_CHANGED, b.name, a.data_type, b.data_type,
                                    breaking=not is_widening(a.data_type, b.data_type)))
        if a.nullable != b.nullable:
            # nullable -> NOT NULL can reject existing writes; the reverse is safe.
            out.append(SchemaChange(t, ChangeType.NULLABILITY_CHANGED, b.name,
                                    "NULL" if a.nullable else "NOT NULL",
                                    "NULL" if b.nullable else "NOT NULL",
                                    breaking=a.nullable and not b.nullable))
        if (a.comment or "") != (b.comment or ""):
            out.append(SchemaChange(t, ChangeType.COMMENT_CHANGED, b.name, a.comment, b.comment))
    return out
