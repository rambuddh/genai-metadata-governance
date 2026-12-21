from metagov.cli import main
from metagov.pii import PIICategory
from metagov.pii.classifier import ColumnClassification
from metagov.tags import uc_tag_statements


def cc(col, cat, conf, table="c.s.t"):
    return ColumnClassification(table, col, "string", cat, conf, "rules")


def test_tag_sql_quotes_identifiers_and_filters_low_confidence():
    stmts = uc_tag_statements([cc("e`vil", PIICategory.EMAIL, 0.9), cc("weak", PIICategory.PHONE, 0.5),
                               cc("none", None, 0.9)])
    assert stmts == ["ALTER TABLE `c`.`s`.`t` ALTER COLUMN `e``vil` SET TAGS ('pii' = 'email', "
                     "'pii_confidence' = '0.90', 'pii_source' = 'rules');"]


def test_cli_drift_fails_on_breaking(examples, capsys):
    assert main(["drift", str(examples / "schemas_v1.json"), str(examples / "schemas_v2.json"),
                 "--fail-on-breaking"]) == 2
    assert "3 breaking" in capsys.readouterr().out


def test_cli_classify_end_to_end(examples, tmp_path, capsys):
    sql = tmp_path / "tags.sql"
    assert main(["classify", str(examples / "schemas_v2.json"), "--samples", str(examples / "samples.json"),
                 "--llm", "mock", "--sql", str(sql)]) == 0
    out = capsys.readouterr().out
    assert "| demo.support.tickets | account_holder | person_name" in out
    assert "| demo.crm.customers | contact_value | phone" in out
    text = sql.read_text()
    assert "`card_number` SET TAGS ('pii' = 'credit_card'" in text
    assert "`segment`" not in text and "`email_opt_in`" not in text
