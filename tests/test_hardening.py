"""TS-R1 hardening: rebuild input, bind the original model draft and the trace."""

from __future__ import annotations

import copy
from typing import Any

import fixture_model
import pytest

from trademark_search.domain.engine import (
    CaseValidationError,
    apply_recommendation_edits,
    build_draft,
    confirm_bundle,
    review_case,
    run_agent_review,
)
from trademark_search.domain.facts import digest, model_input
from trademark_search.domain.model import base_request_sha256, validate_model_output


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


def _agent_bundle(case: dict[str, Any], *, include_failure: bool = False) -> dict[str, Any]:
    review = _bare(build_review(case))

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        if include_failure and state["step"] == 1:
            return {
                "action": "tool",
                "tool": "candidate_detail",
                "args": {"candidate_id": "C-NOT-EXIST"},
                "reason": "先触发可复现的参数失败",
            }
        if state["step"] <= 2:
            return {
                "action": "tool",
                "tool": "trademark_profile" if state["step"] == 1 else "candidate_detail",
                "args": {} if state["step"] == 1 else {"candidate_id": "C-01"},
                "reason": "核对整体画像与首个复核候选",
            }
        return {"action": "final", "output": review, "reason": "证据足够，逐候选给出判断"}

    return run_agent_review(case, decide=decide)


def test_base_confirm_rebuilds_input(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    record = confirm_bundle(sample_case, bundle)
    assert record["status"] == "confirmed"
    assert record["stage"] == "base"
    assert record["input_sha256"] == build_draft(sample_case)["input_sha256"]
    assert record["model_run"]["request_sha256"] == base_request_sha256(
        build_draft(sample_case), record["model_run"]["model"]
    )


def test_only_input_sha_change_is_rejected(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    bundle["input_sha256"] = "0" * 64
    with pytest.raises(CaseValidationError, match="输入哈希"):
        confirm_bundle(sample_case, bundle)


def test_top_level_conclusion_is_rejected(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    bundle["conclusion"]["text"] = "已被改写的结论"
    with pytest.raises(CaseValidationError, match="conclusion"):
        confirm_bundle(sample_case, bundle)


def test_top_level_metrics_and_sources_are_rejected(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    bundle["metrics"]["flagged_total"] = 99
    with pytest.raises(CaseValidationError, match="metrics"):
        confirm_bundle(sample_case, bundle)

    bundle = review_case(sample_case)
    bundle["source_refs"][0]["version"] = "伪造版本"
    with pytest.raises(CaseValidationError, match="source_refs"):
        confirm_bundle(sample_case, bundle)


def test_forged_hard_facts_and_digests_are_rejected(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    forged = copy.deepcopy(bundle)
    forged["hard_facts"]["metrics"]["flagged_total"] = 99
    forged["hard_facts_sha256"] = digest(forged["hard_facts"])
    forged["draft"]["hard_facts"] = copy.deepcopy(forged["hard_facts"])
    forged["draft"]["hard_facts_sha256"] = forged["hard_facts_sha256"]
    with pytest.raises(CaseValidationError):
        confirm_bundle(sample_case, forged)


def test_base_stage_cannot_smuggle_plan(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    bundle["plan"] = {"trace": [], "summary": {}}
    with pytest.raises(CaseValidationError, match="base bundle"):
        confirm_bundle(sample_case, bundle)


def test_agent_stage_requires_agent_run(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    bundle["stage"] = "agent"
    bundle["bundle_version"] = "0.3"
    with pytest.raises(CaseValidationError, match="model_run.stage"):
        confirm_bundle(sample_case, bundle)


def test_agent_plan_binds_original_model_draft(sample_case: dict[str, Any]) -> None:
    bundle = _agent_bundle(sample_case)
    record = confirm_bundle(sample_case, bundle)
    assert record["stage"] == "agent"
    assert len(record["plan"]["trace"]) == 3


def test_final_step_cannot_swap_in_another_legal_output(
    sample_case: dict[str, Any],
) -> None:
    bundle = _agent_bundle(sample_case)
    other = _bare(bundle["review"])
    other["summary"] += "另一份同样通过门禁的合法稿本，用于替换末步输出。"
    bundle["plan"]["trace"][-1]["output"] = other
    with pytest.raises(CaseValidationError, match="final output"):
        confirm_bundle(sample_case, bundle)


def test_capabilities_and_summary_are_recomputed(sample_case: dict[str, Any]) -> None:
    bundle = _agent_bundle(sample_case)
    bundle["capabilities"]["planning"]["tool_calls"] = 99
    with pytest.raises(CaseValidationError, match="capabilities"):
        confirm_bundle(sample_case, bundle)

    bundle = _agent_bundle(sample_case)
    bundle["plan"]["summary"]["tool_calls"] = 99
    with pytest.raises(CaseValidationError, match="plan summary"):
        confirm_bundle(sample_case, bundle)


def test_edit_log_before_must_match_model_draft(sample_case: dict[str, Any]) -> None:
    bundle = _agent_bundle(sample_case)
    first = bundle["model_output"]["recommendations"][0]["candidate_id"]
    edited = apply_recommendation_edits(
        bundle,
        {first: "按当前分档建议先修改标识，再复核商品范围与共存可能性，避免直接冲突。"},
    )
    edited["edit_log"][0]["before"] = "被篡改的原稿理由"
    with pytest.raises(CaseValidationError, match="before"):
        confirm_bundle(sample_case, edited)


def test_legal_edit_keeps_original_draft_and_confirms(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    edited = apply_recommendation_edits(
        bundle,
        {"C-02": "改：建议先限缩商品范围，再评估是否与在先申请人协商共存，降低直接冲突概率。"},
    )
    assert edited["model_output_sha256"] == bundle["model_output_sha256"]
    assert edited["final_output_sha256"] != edited["model_output_sha256"]
    assert edited["edit_log"][0]["before"] == next(
        item["rationale"]
        for item in bundle["model_output"]["recommendations"]
        if item["candidate_id"] == "C-02"
    )
    record = confirm_bundle(sample_case, edited)
    assert record["status"] == "confirmed"
    assert record["edited"] is True
    assert record["edit_log"] == edited["edit_log"]


def test_client_findings_like_fields_are_not_trusted(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    bundle = review_case(sample_case)
    bundle["hard_fact_summary"]["blocking_total"] = 0
    with pytest.raises(CaseValidationError, match="hard_fact_summary"):
        confirm_bundle(sample_case, bundle)

    clean = review_case(sample_case)
    record = confirm_bundle(sample_case, clean)
    assert record["hard_fact_summary"] == build_draft(sample_case)["hard_fact_summary"]
    assert record["metrics"] == build_draft(sample_case)["hard_facts"]["metrics"]