"""metagov CLI.

  metagov drift OLD.json NEW.json [--fail-on-breaking]
  metagov classify SCHEMAS.json [--samples SAMPLES.json] [--llm none|mock|databricks] [--sql OUT.sql]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import report
from .drift import diff_schemas
from .models import load_schemas
from .pii.classifier import HybridClassifier
from .pii.llm import MockLLMClient, OpenAICompatibleClient
from .tags import uc_tag_statements


def _cmd_drift(a: argparse.Namespace) -> int:
    changes = diff_schemas(load_schemas(a.old), load_schemas(a.new))
    print(report.render(changes=changes))
    return 2 if a.fail_on_breaking and any(c.breaking for c in changes) else 0


def _cmd_classify(a: argparse.Namespace) -> int:
    llm = {"none": None, "mock": MockLLMClient()}.get(a.llm) if a.llm != "databricks" \
        else OpenAICompatibleClient.from_env()
    clf = HybridClassifier(llm=llm, accept_threshold=a.threshold)
    samples = json.loads(Path(a.samples).read_text(encoding="utf-8")) if a.samples else {}
    results = []
    for table in load_schemas(a.schemas):
        results += clf.classify_table(table, samples.get(table.fqn, {}))
    print(report.render(classifications=results))
    print(f"_LLM calls: {clf.llm_calls} for {len(results)} columns_")
    if a.sql:
        Path(a.sql).write_text("\n".join(uc_tag_statements(results)) + "\n", encoding="utf-8")
        print(f"_Wrote tag statements to {a.sql}_")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="metagov", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("drift", help="diff two schema snapshots")
    d.add_argument("old")
    d.add_argument("new")
    d.add_argument("--fail-on-breaking", action="store_true", help="exit 2 if any change is breaking")
    d.set_defaults(fn=_cmd_drift)
    c = sub.add_parser("classify", help="classify columns for PII")
    c.add_argument("schemas")
    c.add_argument("--samples")
    c.add_argument("--llm", choices=["none", "mock", "databricks"], default="mock")
    c.add_argument("--threshold", type=float, default=0.8)
    c.add_argument("--sql", help="write UC SET TAGS statements to this file")
    c.set_defaults(fn=_cmd_classify)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
