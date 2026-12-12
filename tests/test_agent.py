"""Stage C agent tests: plan protocol, replay guard and pages."""
from __future__ import annotations

from typing import Any

import fixture_model
import pytest
from fastapi.testclient import TestClient

from trademark_search.domain.engine import build_draft, confirm_bundle, run_agent_review
from trademark_search.domain.facts import model_input
from trademark_search.domain.model import ModelOutputError
from trademark_search.domain.plan import PlanError
from trademark_search.iface.web import app


def _decide_factory(case: dict[str, Any]):
    payload = model_input(build_draft(case))

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        if state["step"] == 1:
            return {
                "action": "tool",
                "tool": "trademark_profile",
                "args": {},
                "reason": "先看整体画像",
            }
        if state["step"] == 2:
            return {
                "action": "tool",
                "tool": "candidate_detail",
                "args": {"candidate_id": "C-01"},
                "reason": "核对首个复核候选",
            }
        return {
            "action": "final",
            "output": fixture_model.build_payload(payload),
            "reason": "证据足够，逐候选给出判断与建议",
        }

    return decide


def test_agent_plan_uses_tools_and_returns_gated_model(sample_case: dict[str, Any]) -> None:
    bundle = run_agent_review(sample_case, decide=_decide_factory(sample_case))
    assert bundle["stage"] == "agent"
    assert bundle["plan"]["summary"]["step_count"] == 3
    assert bundle["plan"]["summary"]["tool_calls"] == 2
    assert bundle["capabilities"]["planning"]["step_limit"] == 5
    assert len(bundle["model"]["confusion_notes"]) == len(bundle["model"]["recommendations"])
    assert all(item["level"] in {"高", "中", "低"} for item in bundle["model"]["confusion_notes"])


def test_agent_rejects_final_before_tool(sample_case: dict[str, Any]) -> None:
    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        return {"action": "final", "output": {}, "reason": "跳过工具"}

    with pytest.raises(PlanError):
        run_agent_review(sample_case, decide=decide)


def test_confirm_rejects_tampered_observation(sample_case: dict[str, Any]) -> None:
    bundle = run_agent_review(sample_case, decide=_decide_factory(sample_case))
    bundle["plan"]["trace"][0]["observation"]["candidates_total"] = 99
    with pytest.raises(ModelOutputError):
        confirm_bundle(bundle)


def test_pages_render(sample_case: dict[str, Any]) -> None:
    client = TestClient(app)
    for path in ["/", "/app", "/records", "/assistant", "/settings/ai", "/help"]:
        response = client.get(path)
        assert response.status_code == 200, path
    bundle = run_agent_review(sample_case, decide=_decide_factory(sample_case))
    detail = client.get(f"/records/{bundle['review_id']}")
    assert detail.status_code == 200
    assert bundle["review_id"] in detail.text
