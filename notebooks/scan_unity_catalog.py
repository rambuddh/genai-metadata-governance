# Databricks notebook source
# MAGIC %md
# MAGIC # Scan a Unity Catalog catalog for schema drift and PII
# MAGIC 1. Snapshot `information_schema.columns` into a Delta table.
# MAGIC 2. Diff against the previous snapshot (drift report).
# MAGIC 3. Classify columns (rules first, Model Serving LLM for ambiguous ones).
# MAGIC 4. Optionally apply `pii` tags in Unity Catalog.

# COMMAND ----------

# MAGIC %pip install /Workspace/Repos/<you>/genai-metadata-governance

# COMMAND ----------

dbutils.widgets.text("catalog", "main")
dbutils.widgets.text("snapshot_table", "governance.metagov.schema_snapshots")
dbutils.widgets.text("llm_endpoint", "databricks-meta-llama-3-3-70b-instruct")
dbutils.widgets.dropdown("apply_tags", "false", ["true", "false"])

catalog = dbutils.widgets.get("catalog")
snapshot_table = dbutils.widgets.get("snapshot_table")

# COMMAND ----------

from pyspark.sql import functions as F
from metagov.models import from_information_schema
from metagov.drift import diff_schemas

rows = spark.sql(f"""
    SELECT table_catalog, table_schema, table_name, column_name, data_type,
           is_nullable, comment, ordinal_position
    FROM {catalog}.information_schema.columns
    WHERE table_schema <> 'information_schema'
""")
current = from_information_schema(r.asDict() for r in rows.collect())

spark.sql(f"CREATE TABLE IF NOT EXISTS {snapshot_table} "
          "(snapshot_ts TIMESTAMP, catalog STRING, payload STRING) USING DELTA")
prev = spark.sql(f"""SELECT payload FROM {snapshot_table}
                     WHERE catalog = '{catalog}' ORDER BY snapshot_ts DESC LIMIT 1""").collect()

import json
from metagov.models import TableSchema
previous = [TableSchema.from_dict(t) for t in json.loads(prev[0].payload)] if prev else []
changes = diff_schemas(previous, current) if previous else []
display(spark.createDataFrame([c.__dict__ | {"change_type": c.change_type.value} for c in changes])
        if changes else spark.createDataFrame([], "table string"))

(spark.createDataFrame([(json.dumps([t.to_dict() for t in current]),)], "payload string")
      .select(F.current_timestamp().alias("snapshot_ts"), F.lit(catalog).alias("catalog"), "payload")
      .write.mode("append").saveAsTable(snapshot_table))

# COMMAND ----------

import os
from metagov.pii.classifier import HybridClassifier
from metagov.pii.llm import OpenAICompatibleClient
from metagov.tags import uc_tag_statements

ctx = dbutils.notebook.entry_point.getDbutils().notebook().getContext()
llm = OpenAICompatibleClient(
    base_url=f"https://{spark.conf.get('spark.databricks.workspaceUrl')}/serving-endpoints",
    api_key=ctx.apiToken().get(),
    model=dbutils.widgets.get("llm_endpoint"),
)
clf = HybridClassifier(llm=llm)

results = []
for t in current:
    # Small sample per string column; masked before it reaches the LLM.
    str_cols = [c.name for c in t.columns if c.data_type == "string"]
    sample = {}
    if str_cols:
        rows = spark.table(t.fqn).select(*[F.col(f"`{c}`").cast("string") for c in str_cols]).limit(20).collect()
        sample = {c: [r[i] for r in rows if r[i] is not None] for i, c in enumerate(str_cols)}
    results += clf.classify_table(t, sample)

display(spark.createDataFrame([{**r.__dict__, "category": r.category.value if r.category else None,
                                 "reasons": "; ".join(r.reasons)} for r in results]))

# COMMAND ----------

statements = uc_tag_statements(results)
print("\n".join(statements))
if dbutils.widgets.get("apply_tags") == "true":
    for s in statements:
        spark.sql(s)
