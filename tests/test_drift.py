from metagov.drift import ChangeType, diff_schemas, is_widening
from metagov.models import Column, TableSchema, from_information_schema, load_schemas


def t(*cols, name="t"):
    return TableSchema("c", "s", name, list(cols))


def kinds(changes):
    return {(c.change_type, c.column, c.breaking) for c in changes}


def test_no_changes():
    a = t(Column("id", "int"))
    assert diff_schemas([a], [t(Column("id", "int"))]) == []


def test_added_nullable_column_is_not_breaking_but_not_null_is():
    old = t(Column("id", "int"))
    new = t(Column("id", "int"), Column("note", "string"), Column("must", "string", nullable=False))
    assert kinds(diff_schemas([old], [new])) == {
        (ChangeType.COLUMN_ADDED, "note", False),
        (ChangeType.COLUMN_ADDED, "must", True),
    }


def test_dropped_column_and_table_are_breaking():
    changes = diff_schemas([t(Column("id", "int"), Column("x", "int")), t(name="gone")],
                           [t(Column("id", "int"))])
    assert (ChangeType.COLUMN_DROPPED, "x", True) in kinds(changes)
    assert (ChangeType.TABLE_DROPPED, None, True) in kinds(changes)
    assert changes[0].breaking  # breaking changes sorted first


def test_type_widening_vs_narrowing():
    assert is_widening("int", "bigint")
    assert is_widening("decimal(10,2)", "decimal(12,2)")
    assert is_widening("decimal(10,2)", "decimal(11,3)")
    assert not is_widening("decimal(10,2)", "decimal(8,2)")
    assert not is_widening("decimal(10,2)", "decimal(10,3)")  # loses an integer digit
    assert not is_widening("bigint", "int")
    assert not is_widening("string", "int")
    assert is_widening("varchar(20)", "string")


def test_nullability_tightening_is_breaking_loosening_is_not():
    changes = diff_schemas([t(Column("a", "int"), Column("b", "int", nullable=False))],
                           [t(Column("a", "int", nullable=False), Column("b", "int"))])
    assert kinds(changes) == {(ChangeType.NULLABILITY_CHANGED, "a", True),
                              (ChangeType.NULLABILITY_CHANGED, "b", False)}


def test_column_names_are_case_insensitive():
    assert diff_schemas([t(Column("ID", "INT"))], [t(Column("id", "int"))]) == []


def test_from_information_schema_orders_columns():
    rows = [
        {"table_catalog": "c", "table_schema": "s", "table_name": "t", "column_name": "b",
         "data_type": "STRING", "is_nullable": "YES", "ordinal_position": 2},
        {"table_catalog": "c", "table_schema": "s", "table_name": "t", "column_name": "a",
         "data_type": "INT", "is_nullable": "NO", "ordinal_position": 1},
    ]
    [table] = from_information_schema(rows)
    assert [c.name for c in table.columns] == ["a", "b"]
    assert table.columns[0] == Column("a", "int", nullable=False)


def test_example_snapshots(examples):
    changes = diff_schemas(load_schemas(examples / "schemas_v1.json"), load_schemas(examples / "schemas_v2.json"))
    breaking = {(c.change_type, c.column) for c in changes if c.breaking}
    assert breaking == {
        (ChangeType.COLUMN_DROPPED, "legacy_score"),
        (ChangeType.TYPE_CHANGED, "lifetime_value"),
        (ChangeType.NULLABILITY_CHANGED, "email"),
    }
