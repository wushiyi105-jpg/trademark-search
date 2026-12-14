"""TS-R2: one live effective_config for base, agent, settings and probe."""

from __future__ import annotations

import json
from typing import Any

import fixture_model
import pytest
from fastapi.testclient import TestClient

from trademark_search.domain.ai_settings import (
    clear_key,
    effective_config,
    save_settings,
    settings_view,
)
from trademark_search.domain.engine import ModelNotConfigured, build_draft, review_case
from trademark_search.domain.facts import model_input
from trademark_search.domain.model import ModelConfigError, validate_model_output
from trademark_search.iface.web import app


def build_review(case: dict[str, Any]) -> dict[str, Any]:
    draft = build_draft(case)
    return validate_model_output(
        draft["hard_facts"], fixture_model.build_payload(model_input(draft))
    )


def _bare(review: dict[str, Any]) -> dict[str, Any]:
    return {
        "summary": review["summary"],
        "confusion_notes": [
            {
                "candidate_id": item["candidate_id"],
                "level": item["level"],
                "basis": item["basis"],
                "goods_analysis": item["goods_analysis"],
            }
            for item in review["confusion_notes"]
        ],
        "recommendations": [
            {
                "candidate_id": item["candidate_id"],
                "action": item["action"],
                "rationale": item["rationale"],
            }
            for item in review["recommendations"]
        ],
        "wordings": [
            {"channel": item["channel"], "text": item["text"]} for item in review["wordings"]
        ],
    }


def _content(case: dict[str, Any]) -> str:
    return json.dumps(_bare(build_review(case)), ensure_ascii=False)


def test_settings_switches_immediately_and_clear_keeps_env(
    sample_case: dict[str, Any],
    synthetic_servers: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server_a = synthetic_servers(_content(sample_case))
    server_b = synthetic_servers(_content(sample_case))
    for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT"):
        monkeypatch.delenv(key, raising=False)
    view_a = save_settings(server_a.base_url, "synthetic-a", "synthetic-key-a")
    assert view_a["source"] == "database"
    assert view_a["saved_key_masked"].endswith("y-a")
    bundle_a = review_case(sample_case)
    assert bundle_a["model_run"]["model"] == "synthetic-a"
    assert server_a.authorization[-1] == "Bearer synthetic-key-a"

    view_b = save_settings(server_b.base_url, "synthetic-b", "synthetic-key-b")
    assert view_b["saved_base_url"] == server_b.base_url
    bundle_b = review_case(sample_case)
    assert bundle_b["model_run"]["model"] == "synthetic-b"
    assert server_b.authorization[-1] == "Bearer synthetic-key-b"
    assert len(server_a.bodies) == 1

    cleared = clear_key()
    assert cleared["saved_key_masked"] == ""
    with pytest.raises(ModelNotConfigured):
        review_case(sample_case)
    with pytest.raises(ModelConfigError):
        effective_config()
    assert len(server_b.bodies) == 1

    monkeypatch.setenv("LLM_API_KEY", "env-key")
    bundle_env = review_case(sample_case)
    assert bundle_env["model_run"]["model"] == "synthetic-b"
    assert server_b.authorization[-1] == "Bearer env-key"
    assert "LLM_API_KEY" in settings_view()["env_fields"]


def test_env_values_take_precedence_over_saved(
    sample_case: dict[str, Any],
    synthetic_servers: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = synthetic_servers(_content(sample_case))
    env_server = synthetic_servers(_content(sample_case))
    save_settings(saved.base_url, "synthetic-saved", "saved-key")
    monkeypatch.setenv("LLM_BASE_URL", env_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-env")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    view = settings_view()
    assert view["source"] == "environment"
    assert view["saved_base_url"] == saved.base_url
    assert view["effective_model"] == "synthetic-env"
    bundle = review_case(sample_case)
    assert bundle["model_run"]["model"] == "synthetic-env"
    assert env_server.authorization[-1] == "Bearer env-key"


def test_web_save_rejects_empty_fields() -> None:
    client = TestClient(app)
    response = client.post("/settings/ai", json={"base_url": "", "model": "x"})
    assert response.status_code == 422