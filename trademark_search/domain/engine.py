"""Review orchestration: hard facts -> runtime model -> gates -> confirm -> export."""
from __future__ import annotations

import copy
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from trademark_search.domain import store
from trademark_search.domain.facts import (
    CaseValidationError,
    build_draft,
    canonical_digest,
    digest,
    load_case,
    model_input,
)
from trademark_search.domain.model import (
    ModelCallError,
    ModelNotConfigured,
    ModelOutputError,
    base_request_sha256,
    chat_json,
    planner_messages,
    resolve_config,
    run_model,
    validate_model_output,
    validate_recommendation_edits,
)
from trademark_search.domain.plan import (
    explain_trace,
    plan_summary,
    planner_request_sha256,
    run_plan,
    validate_plan,
)
from trademark_search.domain.render import render_markdown
from trademark_search.domain.spec import ARTIFACT_KIND, MODEL_TASK
from trademark_search.domain.tools import TOOL_STEP_LIMIT, TOOL_VERSION

__all__ = [
    "ARTIFACT_KIND",
    "MODEL_TASK",
    "CaseValidationError",
    "ModelCallError",
    "ModelNotConfigured",
    "ModelOutputError",
    "apply_recommendation_edits",
    "build_draft",
    "canonical_digest",
    "confirm_bundle",
    "export_markdown",
    "export_json",
    "get_review",
    "load_bundle",
    "load_case",
    "model_input",
    "review_case",
    "run_agent_review",
    "write_evidence",
]


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _final_digest(hard: dict[str, Any], model: dict[str, Any]) -> str:
    return digest({"hard_facts": hard, "model": model})


def _review_view(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "summary": payload["summary"],
        "confusion_notes": copy.deepcopy(payload["confusion_notes"]),
        "recommendations": copy.deepcopy(payload["recommendations"]),
        "wordings": copy.deepcopy(payload["wordings"]),
    }


def _bare_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "summary": payload["summary"],
        "confusion_notes": [
            {
                "candidate_id": note["candidate_id"],
                "level": note["level"],
                "basis": note["basis"],
                "goods_analysis": note["goods_analysis"],
            }
            for note in payload["confusion_notes"]
        ],
        "recommendations": [
            {
                "candidate_id": item["candidate_id"],
                "action": item["action"],
                "rationale": item["rationale"],
            }
            for item in payload["recommendations"]
        ],
        "wordings": [
            {"channel": item["channel"], "text": item["text"]} for item in payload["wordings"]
        ],
    }


def _stored_output(payload: dict[str, Any]) -> dict[str, Any]:
    """The exact gate payload kept as the model's original draft."""
    return _bare_payload(payload)


def _model_view(review: dict[str, Any], http_requests: int) -> dict[str, Any]:
    return {**_review_view(review), "http_requests": http_requests}


def _bundle(
    case: dict[str, Any],
    draft: dict[str, Any],
    model_payload: dict[str, Any],
    run: dict[str, Any],
    *,
    review: dict[str, Any] | None = None,
    edit_log: list[dict[str, Any]] | None = None,
    stage: str = "base",
    status: str = "validated",
) -> dict[str, Any]:
    hard = draft["hard_facts"]
    original = copy.deepcopy(_stored_output(model_payload))
    final_review = _review_view(review or model_payload)
    http_requests = int(model_payload.get("http_requests", 1))
    final = _final_digest(hard, _model_view(final_review, http_requests))
    return {
        "schema_version": "0.2",
        "bundle_version": "0.3" if stage == "agent" else "0.2",
        "stage": stage,
        "review_id": final[:16],
        "case_id": draft["case_id"],
        "title": draft["title"],
        "status": status,
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "created_at": _now(),
        "edited": bool(edit_log),
        "edit_count": len(edit_log or []),
        "edit_log": copy.deepcopy(edit_log or []),
        "input_sha256": draft["input_sha256"],
        "hard_facts_sha256": draft["hard_facts_sha256"],
        "model_output_sha256": digest(original),
        "final_output_sha256": final,
        "case": copy.deepcopy(case),
        "draft": copy.deepcopy(draft),
        "model_output": original,
        "review": final_review,
        "model": _model_view(final_review, http_requests),
        "hard_facts": hard,
        "hard_fact_summary": draft["hard_fact_summary"],
        "conclusion": hard["conclusion"],
        "metrics": hard["metrics"],
        "source_refs": draft["source_refs"],
        "model_run": run,
    }


def _validate_model_run(run: Any) -> dict[str, Any]:
    if not isinstance(run, dict):
        raise ModelOutputError("model_run 必须是对象")
    for field in ("run_id", "provider", "model", "request_sha256", "output_sha256", "status"):
        if not isinstance(run.get(field), str) or not run[field].strip():
            raise ModelOutputError(f"model_run.{field} 必须是非空字符串")
    if run["status"] != "validated":
        raise ModelOutputError("model_run.status 必须是 validated")
    return run


def _apply_edit_log(
    model_review: dict[str, Any], log: Any, hard: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(log, list):
        raise CaseValidationError("edit_log 必须是数组")
    reconstructed = copy.deepcopy(model_review)
    recs = {str(item["candidate_id"]): item for item in reconstructed["recommendations"]}
    for index, entry in enumerate(log):
        if not isinstance(entry, dict) or set(entry) != {"candidate_id", "before", "after"}:
            raise CaseValidationError(
                f"edit_log[{index}] 字段必须只有 candidate_id/before/after"
            )
        candidate_id = entry["candidate_id"]
        if not isinstance(candidate_id, str) or candidate_id not in recs:
            raise CaseValidationError(f"edit_log[{index}] 引用了未知候选 {candidate_id}")
        if recs[candidate_id]["rationale"] != entry["before"]:
            raise CaseValidationError(f"edit_log[{index}] before 与模型原稿不一致")
        if not isinstance(entry["after"], str) or not entry["after"].strip():
            raise CaseValidationError(f"edit_log[{index}] after 必须是非空字符串")
        recs[candidate_id]["rationale"] = entry["after"]
    return validate_model_output(hard, _bare_payload(reconstructed))


def review_case(
    case: dict[str, Any],
    config: dict[str, Any] | None = None,
    edits: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Full run: hard facts, one runtime-model call, all gates, persist."""
    draft = build_draft(case)
    cfg = config or resolve_config()
    payload = run_model(draft, cfg)
    original = _review_view(payload)
    log: list[dict[str, Any]] = []
    final_payload = payload
    if edits:
        final_payload = validate_recommendation_edits(draft["hard_facts"], payload, edits)
        before = {item["candidate_id"]: item["rationale"] for item in original["recommendations"]}
        after = {
            item["candidate_id"]: item["rationale"]
            for item in final_payload["recommendations"]
        }
        for candidate_id in edits:
            log.append(
                {
                    "candidate_id": candidate_id,
                    "before": before[candidate_id],
                    "after": after[candidate_id],
                }
            )
    run = {
        "run_id": str(uuid.uuid4()),
        "provider": "openai-compatible",
        "model": cfg["model"],
        "host": request_host(cfg),
        "temperature": 0,
        "response_format": "json_object",
        "created_at": _now(),
        "request_sha256": base_request_sha256(draft, cfg["model"]),
        "output_sha256": digest(_stored_output(payload)),
        "status": "validated",
        "stage": "base",
    }
    bundle = _bundle(
        case, draft, payload, run, review=final_payload, edit_log=log, stage="base"
    )
    store.save_review(bundle)
    write_evidence(bundle, final_payload)
    return bundle


def request_host(config: dict[str, Any]) -> str:
    from urllib.parse import urlparse

    return urlparse(config["base_url"]).netloc


def _agent_capabilities(
    review: dict[str, Any], trace: list[dict[str, Any]], summary: dict[str, Any]
) -> dict[str, Any]:
    return {
        "judgement": {
            "where": "confusion_notes 覆盖全部复核候选，level 在程序允许区间",
            "evidence": "candidates + flagged + scores",
        },
        "explanation": {
            "where": "explanation 逐步说明查了什么、看到什么",
            "step_count": len(trace),
        },
        "generation": {
            "where": "summary + confusion_notes + recommendations + wordings 中文成文",
            "points": len(review["recommendations"]),
            "channels": sorted({item["channel"] for item in review["wordings"]}),
        },
        "planning": {
            "where": "run_plan 的 tool-or-final 协议",
            "tool_version": TOOL_VERSION,
            "step_limit": TOOL_STEP_LIMIT,
            "tool_calls": summary["tool_calls"],
        },
    }


def run_agent_review(case: dict[str, Any], decide: Any = None) -> dict[str, Any]:
    """运行时模型先查只读工具，再写混淆判断与应对建议。"""
    draft = build_draft(case)
    if decide is None:
        config = resolve_config()

        def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
            return chat_json(planner_messages(draft, state), config=config)

    else:
        config = {
            "model": "synthetic",
            "base_url": "http://127.0.0.1",
            "api_key": "",
            "timeout": 10,
        }
    review, trace = run_plan(draft, case, decide)
    summary = plan_summary(trace)
    summary["output_sha256"] = digest(_stored_output(review))
    capabilities = _agent_capabilities(review, trace, summary)
    model_run = {
        "run_id": str(uuid.uuid4()),
        "provider": "openai-compatible",
        "model": config["model"],
        "host": request_host(config),
        "temperature": 0,
        "response_format": "json_object",
        "created_at": _now(),
        "request_sha256": planner_request_sha256(draft, case),
        "output_sha256": summary["output_sha256"],
        "status": "validated",
        "stage": "agent",
        "decisions": len(trace),
    }
    payload = {**_review_view(review), "http_requests": 1}
    bundle = _bundle(case, draft, payload, model_run, stage="agent", status="review_ready")
    bundle.update(
        {
            "explanation": explain_trace(trace),
            "plan": {"trace": trace, "summary": summary},
            "capabilities": capabilities,
            "notice": (
                "这是待确认的混淆判断与应对建议；措辞可按代理口径微调，"
                "仍需通过候选覆盖、等级区间、行动与数字门禁后才能确认保存。"
            ),
        }
    )
    store.save_review(bundle)
    return copy.deepcopy(bundle)


def apply_recommendation_edits(
    bundle: dict[str, Any],
    edits: dict[str, str],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Rewrite recommendation rationales, keep the original model draft, re-run gates."""
    if bundle.get("status") not in {"reviewed", "validated", "review_ready"}:
        raise CaseValidationError("只有已复核的对照单才能改写建议")
    draft = bundle.get("draft")
    if not isinstance(draft, dict):
        raise CaseValidationError("bundle 缺少可信 draft，不能改写建议")
    model_output = bundle.get("model_output")
    if not isinstance(model_output, dict):
        raise CaseValidationError("bundle 缺少模型原稿，不能改写建议")
    original = validate_model_output(draft["hard_facts"], _bare_payload(model_output))
    if bundle.get("stage") == "agent" and isinstance(bundle.get("plan"), dict):
        validate_plan(
            bundle["plan"].get("trace"),
            _bare_payload(original),
            draft,
            bundle.get("case"),
        )
    updated = validate_recommendation_edits(draft["hard_facts"], original, edits)
    log = copy.deepcopy(bundle.get("edit_log") or bundle.get("action_edit_log") or [])
    before = {item["candidate_id"]: item["rationale"] for item in original["recommendations"]}
    after = {item["candidate_id"]: item["rationale"] for item in updated["recommendations"]}
    for candidate_id in edits:
        log.append(
            {
                "candidate_id": candidate_id,
                "before": before[candidate_id],
                "after": after[candidate_id],
            }
        )
    final_review = _apply_edit_log(_review_view(original), log, draft["hard_facts"])
    patched = copy.deepcopy(bundle)
    patched["review"] = _review_view(final_review)
    patched["model"] = _model_view(final_review, int(model_output.get("http_requests", 1)))
    patched["edited"] = True
    patched["edit_count"] = len(log)
    patched["edit_log"] = log
    final = _final_digest(
        draft["hard_facts"], _model_view(final_review, int(model_output.get("http_requests", 1)))
    )
    patched["final_output_sha256"] = final
    patched["review_id"] = final[:16]
    patched["replaces"] = {
        "review_id": bundle["review_id"],
        "final_output_sha256": bundle["final_output_sha256"],
    }
    patched["status"] = "validated" if bundle.get("stage") == "base" else "review_ready"
    store.save_review(patched)
    write_evidence(patched, final_review)
    return patched


def confirm_bundle(
    case: dict[str, Any],
    bundle: dict[str, Any],
    store_obj: Any = None,
) -> dict[str, Any]:
    """Rebuild the input from the case, bind the original model draft, then confirm."""
    if not isinstance(bundle, dict):
        raise CaseValidationError("bundle 必须是对象")
    if bundle.get("status") not in {"reviewed", "validated", "review_ready"}:
        raise CaseValidationError("bundle 尚未复核，不能确认")
    draft = build_draft(case)
    if draft["input_sha256"] != bundle.get("input_sha256"):
        raise CaseValidationError("输入哈希不一致，案件材料在测算后被修改")
    if draft["hard_facts_sha256"] != bundle.get("hard_facts_sha256"):
        raise CaseValidationError("硬事实哈希不一致，证据或结论基线被修改")
    if bundle.get("draft") != draft:
        raise CaseValidationError("bundle draft 与重建 draft 不一致")
    if bundle.get("artifact_kind") != ARTIFACT_KIND or bundle.get("model_task") != MODEL_TASK:
        raise CaseValidationError("artifact_kind 或 model_task 不一致")
    if bundle.get("case") != case:
        raise CaseValidationError("bundle case 与确认输入不一致")
    if bundle.get("hard_fact_summary") != draft["hard_fact_summary"]:
        raise CaseValidationError("hard_fact_summary 与重建值不一致")
    if bundle.get("conclusion") != draft["hard_facts"]["conclusion"]:
        raise CaseValidationError("conclusion 与重建硬事实不一致")
    if bundle.get("metrics") != draft["hard_facts"]["metrics"]:
        raise CaseValidationError("metrics 与重建硬事实不一致")
    if bundle.get("source_refs") != draft["source_refs"]:
        raise CaseValidationError("source_refs 与案件来源不一致")

    run = _validate_model_run(bundle.get("model_run"))
    model_output = bundle.get("model_output")
    if not isinstance(model_output, dict):
        raise ModelOutputError("缺少模型原始输出，不能确认")
    model_review = validate_model_output(draft["hard_facts"], _bare_payload(model_output))
    model_sha = digest(_bare_payload(model_review))
    if run["output_sha256"] != model_sha:
        raise ModelOutputError("模型输出哈希与调用记录不一致")
    if bundle.get("model_output_sha256") not in (None, model_sha):
        raise ModelOutputError("bundle.model_output_sha256 与模型输出不一致")

    stage = bundle.get("stage")
    version = bundle.get("bundle_version")
    if stage is None:
        stage = "agent" if "plan" in bundle else "base"
        version = "0.3" if stage == "agent" else "0.2"
    run_stage = run.get("stage")
    plan_doc = None
    if stage == "base":
        if version != "0.2":
            raise CaseValidationError("base bundle bundle_version must be 0.2")
        if run_stage not in (None, "base"):
            raise CaseValidationError("base bundle must not carry agent model_run")
        for field in ("plan", "capabilities", "explanation"):
            if field in bundle:
                raise CaseValidationError(f"base bundle must not carry {field}")
        if run["request_sha256"] != base_request_sha256(draft, run["model"]):
            raise CaseValidationError("model_run.request_sha256 does not match base request")
    elif stage == "agent":
        if version != "0.3":
            raise CaseValidationError("agent bundle bundle_version must be 0.3")
        if run_stage != "agent":
            raise CaseValidationError("agent bundle model_run.stage must be agent")
        plan_doc = bundle.get("plan")
        if not isinstance(plan_doc, dict) or not isinstance(plan_doc.get("trace"), list):
            raise CaseValidationError("agent bundle must carry plan.trace")
        try:
            validate_plan(plan_doc["trace"], _bare_payload(model_review), draft, case)
        except Exception as exc:  # noqa: BLE001
            raise CaseValidationError(f"plan validation failed: {exc}") from exc
        expected_summary = plan_summary(plan_doc["trace"])
        expected_summary["output_sha256"] = model_sha
        if plan_doc.get("summary") != expected_summary:
            raise CaseValidationError("plan summary does not match the trusted trace")
        expected_capabilities = _agent_capabilities(
            model_review, plan_doc["trace"], expected_summary
        )
        if bundle.get("capabilities") != expected_capabilities:
            raise CaseValidationError("capabilities do not match the trusted trace")
        if bundle.get("explanation") != explain_trace(plan_doc["trace"]):
            raise CaseValidationError("explanation does not match the trusted trace")
        if run.get("decisions") != len(plan_doc["trace"]):
            raise CaseValidationError("model_run.decisions does not match trace length")
        if run["request_sha256"] != planner_request_sha256(draft, case):
            raise CaseValidationError("model_run.request_sha256 does not match planner request")
    else:
        raise CaseValidationError("bundle.stage must be base or agent")

    log = bundle.get("edit_log") or bundle.get("action_edit_log") or []
    edited = bool(bundle.get("edited"))
    if edited != bool(log):
        raise CaseValidationError("edited 与 edit_log 不一致")
    final_review = _apply_edit_log(model_review, log, draft["hard_facts"]) if log else model_review
    http_requests = int(model_output.get("http_requests", 1))
    final_sha = _final_digest(draft["hard_facts"], _model_view(final_review, http_requests))
    if bundle.get("final_output_sha256") != final_sha:
        raise ModelOutputError("确认版本哈希与内容不一致")
    if not isinstance(bundle.get("review"), dict) or (
        digest(bundle["review"]) != digest(final_review)
    ):
        raise ModelOutputError("bundle.review 与确认版本不一致")

    record = copy.deepcopy(bundle)
    record.update(
        {
            "status": "confirmed",
            "confirmed_at": _now(),
            "review": final_review,
            "model": _model_view(final_review, http_requests),
            "final_output_sha256": final_sha,
            "edit_log": log,
            "edit_count": len(log),
            "edited": edited,
            "hard_facts": draft["hard_facts"],
            "hard_fact_summary": draft["hard_fact_summary"],
            "conclusion": draft["hard_facts"]["conclusion"],
            "metrics": draft["hard_facts"]["metrics"],
            "source_refs": draft["source_refs"],
        }
    )
    store.update_status(bundle["review_id"], "confirmed", record)
    return record


def export_markdown(bundle: dict[str, Any]) -> str:
    return render_markdown(bundle)


def export_json(bundle: dict[str, Any]) -> str:
    return json.dumps(bundle, ensure_ascii=False, indent=2) + "\n"


def load_bundle(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("bundle root must be a JSON object")
    return data


def get_review(review_id: str) -> dict[str, Any] | None:
    return store.get_review(review_id)


def write_evidence(bundle: dict[str, Any], payload: dict[str, Any]) -> Path | None:
    """Write the synthetic HTTP evidence file when CI asks for it."""
    target = os.environ.get("TRADEMARK_SEARCH_SYNTHETIC_EVIDENCE")
    if not target:
        return None
    model = bundle["model"]
    levels = [note["level"] for note in model["confusion_notes"]]
    evidence = {
        "tool": "trademark_search",
        "transport": "synthetic-http-local",
        "model": bundle.get("model_run", {}).get("model", "synthetic-gate-model"),
        "model_run_status": bundle["status"],
        "stage": bundle.get("stage", "base"),
        "http_requests": payload.get("http_requests", 1),
        "input_sha256": bundle["input_sha256"],
        "hard_facts_sha256": bundle["hard_facts_sha256"],
        "model_output_sha256": bundle["model_output_sha256"],
        "final_output_sha256": bundle["final_output_sha256"],
        "edited": bundle["edited"],
        "edit_count": bundle["edit_count"],
        "conclusion": bundle["conclusion"]["text"],
        "candidates_total": bundle["metrics"]["candidates_total"],
        "flagged_total": bundle["metrics"]["flagged_total"],
        "blocking_total": bundle["metrics"]["blocking_total"],
        "top_composite": bundle["metrics"]["top_composite"],
        "high_level_total": levels.count("高"),
        "medium_level_total": levels.count("中"),
        "low_level_total": levels.count("低"),
        "requirements_total": bundle["metrics"]["requirements_total"],
        "requirements_covered": bundle["metrics"]["requirements_covered"],
        "recommendations_total": len(model["recommendations"]),
        "wordings_total": len(model["wordings"]),
    }
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path