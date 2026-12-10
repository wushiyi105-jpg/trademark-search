"""Runtime-model gates: key set, coverage, level bounds, numbers, wording."""
from __future__ import annotations

import copy
from typing import Any

import fixture_model
import pytest

from trademark_search.domain.facts import build_draft, model_input
from trademark_search.domain.model import (
    ModelNotConfigured,
    ModelOutputError,
    model_config,
    run_model,
    validate_model_output,
)


def _prepare(sample_case: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    draft = build_draft(sample_case)
    hard = draft["hard_facts"]
    payload = copy.deepcopy(fixture_model.build_payload(model_input(draft)))
    return draft, hard, payload


def _notes(payload: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    return next(item for item in payload["confusion_notes"] if item["candidate_id"] == candidate_id)


def test_fixture_payload_passes_every_gate(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    checked = validate_model_output(hard, payload)
    assert [note["candidate_id"] for note in checked["confusion_notes"]] == [
        "C-01",
        "C-02",
        "C-03",
        "C-04",
        "C-05",
    ]
    assert checked["confusion_notes"][0]["level"] == "高"
    assert len(checked["wordings"]) == 3


def test_runtime_call_hits_the_model_once(
    sample_case: dict[str, Any], synthetic_model: Any
) -> None:
    draft = build_draft(sample_case)
    payload = run_model(draft)
    assert payload["http_requests"] == 1
    assert synthetic_model.requests == 1
    assert len(payload["confusion_notes"]) == 5


def test_missing_config_fails_loudly(
    sample_case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert model_config() is None
    with pytest.raises(ModelNotConfigured):
        run_model(build_draft(sample_case))


def test_key_set_must_be_exact(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    payload["extra"] = "x"
    with pytest.raises(ModelOutputError, match="键集"):
        validate_model_output(hard, payload)


def test_notes_must_cover_every_flagged_candidate(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    payload["confusion_notes"] = payload["confusion_notes"][:-1]
    with pytest.raises(ModelOutputError, match="数量"):
        validate_model_output(hard, payload)


def test_notes_cannot_judge_unflagged_candidate(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    first = _notes(payload, "C-01")
    first["candidate_id"] = "C-06"
    with pytest.raises(ModelOutputError, match="未达到检索阈值"):
        validate_model_output(hard, payload)


def test_level_below_program_floor_is_rejected(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    _notes(payload, "C-01")["level"] = "低"
    with pytest.raises(ModelOutputError, match="越界"):
        validate_model_output(hard, payload)


def test_dead_citation_cannot_be_high(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    _notes(payload, "C-05")["level"] = "高"
    with pytest.raises(ModelOutputError, match="越界"):
        validate_model_output(hard, payload)


def test_numbers_must_trace_back_to_hard_facts(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    _notes(payload, "C-02")["basis"] += "综合近似度实测为 98 分，明显偏高。"
    with pytest.raises(ModelOutputError, match="数字"):
        validate_model_output(hard, payload)


def test_forbidden_promise_is_rejected(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    payload["summary"] += "按此方案操作可保证注册成功。"
    with pytest.raises(ModelOutputError, match="禁止表述"):
        validate_model_output(hard, payload)


def test_goods_analysis_must_cite_goods(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    _notes(payload, "C-03")["goods_analysis"] = (
        "两者在服务对象、消费场景与销售渠道上重合度较高，相关公众容易把来源混同，需要进一步区分界线。"
    )
    with pytest.raises(ModelOutputError, match="商品"):
        validate_model_output(hard, payload)


def test_high_level_cannot_recommend_continue(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    recommendation = next(
        item for item in payload["recommendations"] if item["candidate_id"] == "C-01"
    )
    recommendation["action"] = "继续申请"
    with pytest.raises(ModelOutputError, match="继续申请"):
        validate_model_output(hard, payload)


def test_dead_low_must_recommend_continue(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    recommendation = next(
        item for item in payload["recommendations"] if item["candidate_id"] == "C-05"
    )
    recommendation["action"] = "修改标识"
    with pytest.raises(ModelOutputError, match="已失效"):
        validate_model_output(hard, payload)


def test_wordings_count_is_bounded(sample_case: dict[str, Any]) -> None:
    _draft, hard, payload = _prepare(sample_case)
    payload["wordings"] = payload["wordings"][:2]
    with pytest.raises(ModelOutputError, match="3~6"):
        validate_model_output(hard, payload)
