"""End-to-end flows: CLI, web, confirm, edits and Markdown export."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from trademark_search.domain.engine import (
    apply_recommendation_edits,
    confirm_bundle,
    export_markdown,
    get_review,
    review_case,
)
from trademark_search.domain.model import ModelOutputError
from trademark_search.domain.store import count_reviews
from trademark_search.iface.cli import app as cli_app
from trademark_search.iface.web import app as web_app

runner = CliRunner()
SAMPLE_PATH = Path(__file__).resolve().parents[1] / "examples" / "trademark-search-case.json"


def _case() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def bundle(sample_case: dict[str, Any], synthetic_model: Any) -> dict[str, Any]:
    return review_case(sample_case)


def test_review_bundle_shape(bundle: dict[str, Any]) -> None:
    assert bundle["status"] == "validated"
    assert len(bundle["review_id"]) == 16
    assert bundle["conclusion"]["code"] == "high"
    assert bundle["metrics"]["flagged_total"] == 5
    assert len(bundle["model"]["confusion_notes"]) == 5
    assert bundle["model"]["http_requests"] == 1
    assert bundle["edited"] is False


def test_evidence_file_is_written(
    sample_case: dict[str, Any],
    synthetic_model: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "evidence.json"
    monkeypatch.setenv("TRADEMARK_SEARCH_SYNTHETIC_EVIDENCE", str(target))
    review_case(sample_case)
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["transport"] == "synthetic-http-local"
    assert data["model_run_status"] == "validated"
    assert data["flagged_total"] == 5
    assert data["blocking_total"] == 1
    assert data["high_level_total"] == 1
    assert data["requirements_covered"] == 10


def test_edits_rerun_gates(bundle: dict[str, Any]) -> None:
    edited = apply_recommendation_edits(
        bundle,
        {"C-02": "改：建议先限缩商品范围，再评估是否与在先申请人协商共存，降低直接冲突概率。"},
    )
    assert edited["edited"] is True
    assert edited["edit_count"] == 1
    assert edited["replaces"]["review_id"] == bundle["review_id"]
    assert edited["review_id"] != bundle["review_id"]
    changed = next(
        item for item in edited["model"]["recommendations"]
        if item["candidate_id"] == "C-02"
    )
    assert changed["rationale"].startswith("改：")


def test_edit_with_forbidden_phrase_is_rejected(bundle: dict[str, Any]) -> None:
    with pytest.raises(ModelOutputError, match="禁止表述"):
        apply_recommendation_edits(
            bundle,
            {"C-02": "按此改写即可保证注册成功，后续无需再比对其他候选，直接提交即可。"},
        )


def test_edit_is_retrievable_by_new_id(bundle: dict[str, Any]) -> None:
    edited = apply_recommendation_edits(
        bundle,
        {"C-03": "改：先按餐馆与旅馆两类收缩申请范围，再核对是否存在共存空间后决定是否申请。"},
    )
    stored = get_review(edited["review_id"])
    assert stored is not None, "改写后的复核必须能按新编号读回"
    assert stored["edit_count"] == 1
    assert stored["review_id"] == edited["review_id"]
    assert count_reviews() == 1


def test_edit_of_unknown_candidate_is_rejected(bundle: dict[str, Any]) -> None:
    with pytest.raises(ModelOutputError, match="不存在"):
        apply_recommendation_edits(bundle, {"C-09": "任意理由文本，长度需要满足三十个字符以上。"})


def test_confirm_marks_and_verifies(bundle: dict[str, Any], sample_case: dict[str, Any]) -> None:
    confirmed = confirm_bundle(sample_case, bundle)
    assert confirmed["status"] == "confirmed"
    tampered = json.loads(json.dumps(bundle, ensure_ascii=False))
    tampered["review"]["summary"] += "追加一句未经验证的内容。"
    with pytest.raises(ModelOutputError, match="不一致"):
        confirm_bundle(sample_case, tampered)


def test_markdown_export(bundle: dict[str, Any]) -> None:
    text = export_markdown(bundle)
    assert "## 五、近似候选复核对照" in text
    assert "近似候选复核对照" in text
    assert "云栖小築" in text
    assert "C-01" in text
    assert bundle["final_output_sha256"] in text


def test_cli_intake_and_review(synthetic_model: Any, tmp_path: Path) -> None:
    draft_path = tmp_path / "draft.json"
    result = runner.invoke(
        cli_app, ["intake", "--input", str(SAMPLE_PATH), "--out", str(draft_path)]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(draft_path.read_text(encoding="utf-8"))["status"] == "model_pending"

    bundle_path = tmp_path / "bundle.json"
    result = runner.invoke(
        cli_app, ["review", "--input", str(SAMPLE_PATH), "--out", str(bundle_path)]
    )
    assert result.exit_code == 0, result.output
    stored = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert stored["status"] == "validated"

    md_path = tmp_path / "review.md"
    result = runner.invoke(
        cli_app, ["export", "--bundle", str(bundle_path), "--out", str(md_path), "--format", "md"]
    )
    assert result.exit_code == 0, result.output
    assert "近似候选复核对照" in md_path.read_text(encoding="utf-8")

    result = runner.invoke(cli_app, ["show", stored["review_id"]])
    assert result.exit_code == 0, result.output


def test_cli_review_without_model_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    out = tmp_path / "never.json"
    result = runner.invoke(cli_app, ["review", "--input", str(SAMPLE_PATH), "--out", str(out)])
    assert result.exit_code == 3
    assert not out.exists()


def test_web_intake_and_review(sample_case: dict[str, Any], synthetic_model: Any) -> None:
    client = TestClient(web_app)
    draft = client.post("/api/intake", json=sample_case)
    assert draft.status_code == 200
    assert draft.json()["status"] == "model_pending"
    assert draft.json()["hard_fact_summary"]["flagged_total"] == 5

    reviewed = client.post("/api/review", json={"case": sample_case})
    assert reviewed.status_code == 200, reviewed.text
    bundle = reviewed.json()
    assert bundle["status"] == "validated"

    detail = client.get(f"/api/reviews/{bundle['review_id']}")
    assert detail.status_code == 200
    assert detail.json()["case_id"] == sample_case["case_id"]

    markdown = client.post("/export.md", json={"bundle": bundle})
    assert markdown.status_code == 200
    assert "## 五、近似候选复核对照" in markdown.text

    confirmed = client.post("/api/confirm", json={"case": sample_case, "bundle": bundle})
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"

    missing = client.get("/api/reviews/deadbeefdeadbeef")
    assert missing.status_code == 404


def test_web_review_without_model_returns_503(
    sample_case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    client = TestClient(web_app)
    status = client.get("/api/model-status").json()
    assert status["configured"] is False
    response = client.post("/api/review", json={"case": sample_case})
    assert response.status_code == 503


def test_web_rejects_non_synthetic_case(sample_case: dict[str, Any]) -> None:
    client = TestClient(web_app)
    case = json.loads(json.dumps(sample_case, ensure_ascii=False))
    case["facts"]["synthetic"] = False
    response = client.post("/api/intake", json=case)
    assert response.status_code == 422
    assert "synthetic" in response.json()["detail"]


def test_legacy_intake_rejects_empty_sources(sample_case: dict[str, Any]) -> None:
    client = TestClient(web_app)
    case = json.loads(json.dumps(sample_case, ensure_ascii=False))
    case["sources"] = []
    response = client.post("/api/intake", json=case)
    assert response.status_code == 422
    assert "sources" in response.json()["detail"]
