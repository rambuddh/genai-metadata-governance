# GenAI Metadata Governance

Schema drift detection and **hybrid PII classification** for Databricks Unity Catalog.
Deterministic rules handle the obvious columns, and an LLM (any OpenAI-compatible endpoint, such as Databricks
Model Serving) is asked only about the ambiguous ones. The output is a drift report, a PII report and
ready-to-run Unity Catalog `SET TAGS` statements.

> **Reference implementation.** This is a from-scratch, open-source rebuild of a pattern I used in production
> for automating schema-change detection and PII tagging. It contains no employer code, schemas or data. All
> examples are synthetic.

## How it works

```mermaid
flowchart LR
    IS[information_schema.columns] --> SNAP[Snapshot<br/>Delta table]
    SNAP --> DRIFT[Drift detector]
    DRIFT --> REP[Report<br/>breaking first]
    IS --> RULES[Rule detector<br/>names + values]
    RULES -- confident --> CLS[Classification]
    RULES -- ambiguous text column --> LLM[LLM<br/>masked samples]
    LLM --> CLS
    CLS --> TAGS[UC SET TAGS SQL]
    CLS --> REP
```

**Drift detection** (`metagov.drift`)
- Detects added and dropped tables and columns, type changes, nullability and comment changes.
- Flags **breaking** changes. These include dropped columns, type *narrowing* (such as `decimal(10,2)` to `decimal(8,2)`), `NULL` to `NOT NULL`, and new `NOT NULL` columns.
- Safe widenings (`int` to `bigint`, decimal precision growth) are reported but not flagged.
- `--fail-on-breaking` exits with code 2, so you can use it as a CI or deployment gate.

**PII classification** (`metagov.pii`)
1. **Rules first.** Column-name tokens (snake and camelCase aware) and sample-value patterns: email, phone (E.164 length), card numbers (Luhn-checked), IBAN, IPv4 (octet-checked), US SSN and UAE Emirates ID.
2. **LLM only when needed.** A column goes to the LLM only if the rules aren't confident *and* it's a text column or has a weak rule hit. On the bundled example that's 4 calls for 20 columns.
3. **Privacy by default.** Samples are *shape-masked* before they leave the workspace (`Ana.K@ex1.io` becomes `Aaa.A@aa9.aa`). Raw samples are opt-in.
4. **Defensive parsing.** Invalid JSON, invented categories or failed calls fall back to the rules result, never to a guess.
5. If the rules and the LLM agree, confidence goes up. If a confident LLM says "not PII" about a name-only hit (such as `email_opt_in`), the hit is cleared.

**Tagging** (`metagov.tags`) emits `ALTER TABLE … ALTER COLUMN … SET TAGS ('pii' = …, 'pii_confidence' = …,
'pii_source' = …)` with properly quoted identifiers. Low-confidence results are left for human review.

## Quickstart

```bash
pip install -e ".[dev]"
pytest -q

metagov drift examples/schemas_v1.json examples/schemas_v2.json --fail-on-breaking
metagov classify examples/schemas_v2.json --samples examples/samples.json --llm mock --sql tags.sql
```

Example output (abridged):

```
## Schema drift: 10 change(s), 3 breaking
| yes | nullability_changed | demo.crm.customers | email          | NULL          | NOT NULL      |
| yes | column_dropped      | demo.crm.customers | legacy_score   | double        |               |
| yes | type_changed        | demo.crm.customers | lifetime_value | decimal(10,2) | decimal(8,2)  |
|     | type_changed        | demo.crm.customers | customer_id    | int           | bigint        |

## PII: 10 of 20 column(s) flagged, 1 need human review
| demo.payments.transactions | card_number    | credit_card | 0.95 | rules |     |
| demo.support.tickets       | account_holder | person_name | 0.70 | llm   | yes |
_LLM calls: 4 for 20 columns_
```

## Running against Databricks

- **CLI:** set `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and optionally `METAGOV_LLM_MODEL` (a serving endpoint name), then run `--llm databricks`.
- **Notebook:** [`notebooks/scan_unity_catalog.py`](notebooks/scan_unity_catalog.py) snapshots `information_schema.columns` into a Delta table, diffs it against the previous snapshot, classifies columns using a Model Serving endpoint, and optionally applies the tags. Schedule it as a Databricks Job for continuous governance.

## Project layout

```
src/metagov/
  models.py          schema model, information_schema loader
  drift.py           snapshot diff + breaking-change rules
  pii/rules.py       name/value detectors (Luhn, E.164, IBAN, …)
  pii/llm.py         OpenAI-compatible client (Databricks Model Serving), offline mock
  pii/classifier.py  hybrid rules → LLM escalation, masking, answer validation
  tags.py            Unity Catalog SET TAGS generation
  report.py, cli.py
notebooks/           Databricks notebook (source format)
examples/            synthetic schemas and sample values
```

## License

MIT
