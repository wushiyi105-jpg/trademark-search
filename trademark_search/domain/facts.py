"""Input validation, intake draft and the model request payload."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from trademark_search.domain.analysis import analyze
from trademark_search.domain.spec import (
    ARTIFACT_KIND,
    MARK_TYPES,
    MAX_CANDIDATES,
    MODEL_TASK,
    STATUS_LABELS,
)

REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")


class CaseValidationError(ValueError):
    """Raised when an input case misses required facts or sources."""


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} must be a non-empty string")
    return value.strip()


def _classes(raw: Any, field: str) -> list[int]:
    if not isinstance(raw, list) or not raw:
        raise CaseValidationError(f"{field} must be a non-empty array")
    values: list[int] = []
    for index, item in enumerate(raw):
        try:
            number = int(item)
        except (TypeError, ValueError) as exc:
            raise CaseValidationError(f"{field}[{index}] must be an integer class number") from exc
        if not 1 <= number <= 45:
            raise CaseValidationError(f"{field}[{index}] must be within 1..45")
        values.append(number)
    return values


def _goods(raw: Any, field: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CaseValidationError(f"{field} must be an array when provided")
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise CaseValidationError(f"{field}[{index}] must be an object")
        try:
            class_no = int(item.get("class_no"))
        except (TypeError, ValueError) as exc:
            raise CaseValidationError(f"{field}[{index}].class_no must be 1..45") from exc
        if not 1 <= class_no <= 45:
            raise CaseValidationError(f"{field}[{index}].class_no must be within 1..45")
        name = _text(item.get("name"), f"{field}[{index}].name")
        group = item.get("group")
        rows.append(
            {
                "class_no": class_no,
                "group": str(group).strip() if group else "",
                "name": name,
            }
        )
    return rows


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_FIELDS:
        if field not in case:
            raise CaseValidationError(f"missing field: {field}")
    for field in ("case_id", "title", "context"):
        _text(case[field], field)
    facts = case["facts"]
    if not isinstance(facts, dict) or not facts:
        raise CaseValidationError("facts must be a non-empty object")
    if facts.get("synthetic") is not True:
        raise CaseValidationError(
            "facts.synthetic must be true: only synthetic fixtures are accepted"
        )
    applicant = facts.get("applicant")
    if not isinstance(applicant, dict):
        raise CaseValidationError("facts.applicant must be an object")
    _text(applicant.get("name"), "facts.applicant.name")
    query = facts.get("query")
    if not isinstance(query, dict):
        raise CaseValidationError("facts.query must be an object")
    _text(query.get("name"), "facts.query.name")
    _classes(query.get("classes"), "facts.query.classes")
    _goods(query.get("goods"), "facts.query.goods")
    mark_type = _text(query.get("mark_type"), "facts.query.mark_type")
    if mark_type not in MARK_TYPES:
        raise CaseValidationError(f"facts.query.mark_type must be one of {MARK_TYPES}")
    candidates = facts.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise CaseValidationError("facts.candidates must be a non-empty array")
    if len(candidates) > MAX_CANDIDATES:
        raise CaseValidationError(f"facts.candidates must not exceed {MAX_CANDIDATES} entries")
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            raise CaseValidationError(f"facts.candidates[{index}] must be an object")
        _text(candidate.get("name"), f"facts.candidates[{index}].name")
        status = _text(candidate.get("status"), f"facts.candidates[{index}].status")
        if status not in STATUS_LABELS:
            raise CaseValidationError(
                f"facts.candidates[{index}].status must be one of {tuple(STATUS_LABELS)}"
            )
        _classes(candidate.get("classes"), f"facts.candidates[{index}].classes")
        _goods(candidate.get("goods"), f"facts.candidates[{index}].goods")
    sources = case["sources"]
    if not isinstance(sources, list) or not sources:
        raise CaseValidationError("sources must be a non-empty array")
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise CaseValidationError(f"sources[{index}] must be an object")
        _text(source.get("name"), f"sources[{index}].name")
        _text(source.get("version"), f"sources[{index}].version")


def load_case(path: Any) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def canonical_digest(case: dict[str, Any]) -> str:
    payload = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def digest(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def source_refs(case: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"name": str(item["name"]).strip(), "version": str(item["version"]).strip()}
        for item in case["sources"]
    ]


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    """Validate the case and return the intake draft (still model_pending)."""
    validate_case(case)
    hard = analyze(case)
    refs = source_refs(case)
    return {
        "schema_version": "0.2",
        "case_id": str(case["case_id"]).strip(),
        "title": str(case["title"]).strip(),
        "status": "model_pending",
        "stage": "facts_ready",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "hard_facts_sha256": digest(hard),
        "hard_facts": hard,
        "hard_fact_summary": {
            "query": hard["query"]["name"],
            "candidates_total": hard["metrics"]["candidates_total"],
            "flagged_total": hard["metrics"]["flagged_total"],
            "blocking_total": hard["metrics"]["blocking_total"],
            "top_composite": hard["metrics"]["top_composite"],
            "conclusion": hard["conclusion"]["text"],
            "source_count": len(refs),
        },
        "source_refs": refs,
        "notice": (
            "硬事实（音/形/义相似度、尼斯分类关系、分档与结论）已由程序算定；"
            "混淆可能性判断必须由运行时模型基于这些事实生成，并经门禁校验后确认。"
        ),
    }


def model_input(draft: dict[str, Any]) -> dict[str, Any]:
    hard = draft["hard_facts"]
    return {
        "task": MODEL_TASK,
        "artifact": ARTIFACT_KIND,
        "case": {
            "case_id": draft["case_id"],
            "title": draft["title"],
            "context": draft.get("context", ""),
        },
        "query": hard["query"],
        "candidates": hard["candidates"],
        "requirements": hard["requirements"],
        "confusion_evidence": hard["confusion_evidence"],
        "metrics": hard["metrics"],
        "program_conclusion": hard["conclusion"],
        "source_refs": draft["source_refs"],
        "rules": [
            "只允许输出四个键：summary、confusion_notes、recommendations、wordings。",
            "confusion_notes 必须对每个 flagged=true 的候选各给一条，不得新增或遗漏。",
            "level 必须落在该候选的 level_min..level_max 区间内，不得改写相似度分数与分档。",
            "goods_analysis 必须引用候选或查询商品名称中的词，说明商品/服务语义是否重合。",
            "recommendations 每条对应一个复核候选，action 只能取给定枚举。",
            "wordings 3~6 条，channel 只能取给定枚举。",
            "不得出现保证注册成功、包过、零风险、法律意见等表述。",
        ],
    }
