"""LLM clients. Anything exposing an OpenAI-compatible /chat/completions API works,
including Databricks Model Serving endpoints and the Databricks AI Gateway."""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Protocol


class LLMClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class OpenAICompatibleClient:
    """Minimal stdlib client for `POST {base_url}/chat/completions`.

    Databricks: base_url = https://<workspace-host>/serving-endpoints,
    model = the serving endpoint name, api_key = a PAT or OAuth token.
    """

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @classmethod
    def from_env(cls) -> "OpenAICompatibleClient":
        host = os.environ["DATABRICKS_HOST"].rstrip("/")
        if not host.startswith("http"):
            host = f"https://{host}"
        return cls(
            base_url=os.environ.get("METAGOV_LLM_BASE_URL", f"{host}/serving-endpoints"),
            api_key=os.environ["DATABRICKS_TOKEN"],
            model=os.environ.get("METAGOV_LLM_MODEL", "databricks-meta-llama-3-3-70b-instruct"),
        )

    def complete(self, system: str, user: str) -> str:
        body = json.dumps({
            "model": self.model,
            "temperature": 0,
            "max_tokens": 300,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }).encode()
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            payload = json.load(resp)
        return payload["choices"][0]["message"]["content"]


class MockLLMClient:
    """Deterministic offline stand-in used by the demo and tests.

    Reads the column description out of the prompt and answers from a few
    keyword hints, in the same JSON contract a real model is asked for.
    """

    HINTS = {
        "contact": ("email", 0.7), "msisdn": ("phone", 0.8), "holder": ("person_name", 0.7),
        "beneficiary": ("person_name", 0.7), "residence": ("address", 0.7), "born": ("date_of_birth", 0.75),
        "device_ip": ("ip_address", 0.8), "account_no": ("iban", 0.6),
    }

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        m = re.search(r"Column: (.+)", user)
        text = (m.group(1) if m else user).lower()
        for hint, (cat, conf) in self.HINTS.items():
            if hint in text:
                return json.dumps({"category": cat, "confidence": conf, "reason": f"mock: hint '{hint}'"})
        return json.dumps({"category": None, "confidence": 0.9, "reason": "mock: no PII indicators"})
