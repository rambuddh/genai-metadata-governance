import json

import pytest

from metagov.models import Column, TableSchema
from metagov.pii import HybridClassifier, PIICategory, RuleBasedDetector
from metagov.pii.classifier import mask_value, parse_llm_answer
from metagov.pii.llm import MockLLMClient
from metagov.pii.rules import luhn_valid

T = TableSchema("demo", "crm", "people", [])


def top(column, samples=None):
    f = RuleBasedDetector().detect(column, samples)
    return f[0].category if f else None


@pytest.mark.parametrize("name,cat", [
    ("email", PIICategory.EMAIL), ("customerEmail", PIICategory.EMAIL), ("first_name", PIICategory.PERSON_NAME),
    ("dob", PIICategory.DATE_OF_BIRTH), ("iban", PIICategory.IBAN), ("emirates_id", PIICategory.NATIONAL_ID),
    ("segment", None), ("email_count", PIICategory.EMAIL),
])
def test_name_rules(name, cat):
    assert top(Column(name, "string")) == cat


def test_value_rules_need_majority_match():
    c = Column("misc", "string")
    assert top(c, ["a@x.com", "b@y.org", "c@z.net", "d@w.io", "e@v.co"]) == PIICategory.EMAIL
    assert top(c, ["a@x.com", "hello", "world", "foo", "bar"]) is None


def test_credit_card_requires_luhn():
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")
    c = Column("ref", "string")
    assert top(c, ["4111111111111111"] * 5) == PIICategory.CREDIT_CARD
    assert top(c, ["4111111111111112"] * 5) is None


def test_ip_octets_validated():
    assert top(Column("x", "string"), ["999.1.1.1"] * 5) is None


def test_mask_value_keeps_shape_only():
    assert mask_value("Ana.K@ex1.io") == "Aaa.A@aa9.aa"


def test_confident_rules_skip_llm():
    llm = MockLLMClient()
    clf = HybridClassifier(llm=llm)
    r = clf.classify_column(T, Column("iban", "string"), [])
    assert r.category == PIICategory.IBAN and r.source == "rules"
    assert llm.calls == 0


def test_ambiguous_column_escalates_to_llm():
    llm = MockLLMClient()
    clf = HybridClassifier(llm=llm)
    r = clf.classify_column(T, Column("account_holder", "string", comment="name of the account holder"), [])
    assert r.category == PIICategory.PERSON_NAME and r.source == "llm"
    assert llm.calls == 1


def test_llm_can_clear_weak_name_only_hit():
    class NotPII:
        def complete(self, system, user):
            return '```json\n{"category": null, "confidence": 0.95, "reason": "boolean flag"}\n```'
    r = HybridClassifier(llm=NotPII()).classify_column(T, Column("email_opt_in", "boolean"), [])
    assert r.category is None and r.source == "rules+llm"


def test_llm_agreement_boosts_confidence():
    class Agrees:
        def complete(self, system, user):
            return json.dumps({"category": "email", "confidence": 0.7, "reason": "contact email"})
    r = HybridClassifier(llm=Agrees()).classify_column(T, Column("email", "string"), [])
    assert r.category == PIICategory.EMAIL and r.source == "rules+llm" and r.confidence == 0.85


def test_bad_llm_output_falls_back_to_rules():
    class Broken:
        def complete(self, system, user):
            return "I think it's probably an email?"
    class Raises:
        def complete(self, system, user):
            raise TimeoutError
    for llm in (Broken(), Raises()):
        r = HybridClassifier(llm=llm).classify_column(T, Column("email", "string"), [])
        assert r.category == PIICategory.EMAIL and r.source == "rules"


def test_raw_samples_are_masked_by_default():
    seen = {}
    class Spy:
        def complete(self, system, user):
            seen["user"] = user
            return '{"category": null, "confidence": 0.5, "reason": ""}'
    HybridClassifier(llm=Spy()).classify_column(T, Column("notes", "string"), ["Call Mr Smith 0501234567"])
    assert "Smith" not in seen["user"] and "Aaaa Aa Aaaaa 9999999999" in seen["user"]


@pytest.mark.parametrize("raw,ok", [
    ('{"category": "email", "confidence": 0.9}', True),
    ('{"category": "favourite_colour", "confidence": 0.9}', False),
    ('{"category": "email", "confidence": 7}', False),
    ('{"category": null, "confidence": 0.9}', True),
    ("nope", False),
])
def test_parse_llm_answer(raw, ok):
    assert (parse_llm_answer("c", raw) is not None) == ok


def test_non_text_columns_without_signal_skip_llm():
    llm = MockLLMClient()
    clf = HybridClassifier(llm=llm)
    for c in (Column("amount", "decimal(12,2)"), Column("txn_ts", "timestamp"), Column("is_active", "boolean")):
        assert clf.classify_column(T, c, []).category is None
    assert llm.calls == 0
