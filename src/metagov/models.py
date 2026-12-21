"""Schema model shared by drift detection and PII classification."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class Column:
    name: str
    data_type: str
    nullable: bool = True
    comment: str | None = None


@dataclass
class TableSchema:
    catalog: str
    schema: str
    table: str
    columns: list[Column] = field(default_factory=list)

    @property
    def fqn(self) -> str:
        return f"{self.catalog}.{self.schema}.{self.table}"

    def column(self, name: str) -> Column | None:
        key = name.lower()
        return next((c for c in self.columns if c.name.lower() == key), None)

    @classmethod
    def from_dict(cls, d: dict) -> "TableSchema":
        return cls(
            catalog=d["catalog"],
            schema=d["schema"],
            table=d["table"],
            columns=[Column(**c) for c in d.get("columns", [])],
        )

    def to_dict(self) -> dict:
        return {
            "catalog": self.catalog,
            "schema": self.schema,
            "table": self.table,
            "columns": [asdict(c) for c in self.columns],
        }


def from_information_schema(rows: Iterable[dict]) -> list[TableSchema]:
    """Build schemas from rows of `<catalog>.information_schema.columns`.

    Expects the standard column names: table_catalog, table_schema, table_name,
    column_name, data_type, is_nullable ('YES'/'NO'), comment, ordinal_position.
    """
    tables: dict[tuple[str, str, str], list[tuple[int, Column]]] = {}
    for r in rows:
        key = (r["table_catalog"], r["table_schema"], r["table_name"])
        col = Column(
            name=r["column_name"],
            data_type=str(r["data_type"]).lower(),
            nullable=str(r.get("is_nullable", "YES")).upper() == "YES",
            comment=r.get("comment"),
        )
        tables.setdefault(key, []).append((int(r.get("ordinal_position") or 0), col))
    return [
        TableSchema(c, s, t, [col for _, col in sorted(cols, key=lambda x: x[0])])
        for (c, s, t), cols in sorted(tables.items())
    ]


def load_schemas(path: str | Path) -> list[TableSchema]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [TableSchema.from_dict(t) for t in data["tables"]]


def dump_schemas(schemas: Iterable[TableSchema], path: str | Path) -> None:
    payload = {"tables": [s.to_dict() for s in schemas]}
    Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
