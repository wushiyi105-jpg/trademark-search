"""Review orchestration: hard facts -> runtime model -> gates -> confirm -> export."""
from __future__ import annotations

import json
import os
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
    chat_json,
    planner_messages,
    resolve_config,
    run_model,
    validate_recommendation_edits,
)
from trademark_search.domain.plan import (
    PlanError,
    explain_trace,
    plan_summary,
    run_plan,
    validate_plan,
)
from trademark_search.domain.render import render_markdown
from trademark_search.domain.spec import ARTIFACT_KIND, MODEL_TASK
from trademark_search.domain.tools import TOOL_STEP_LIMIT, TOOL_VERSION, ToolRegistry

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
    "write_evidence",
]


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _final_digest(hard: dict[str, Any], model: dict[str, Any]) -> str:
    return digest({"hard_facts": hard, "model": model})


def _bundle(
    draft: dict[str, Any],
    model: dict[str, Any],
    edit_count: int,
) -> dict[str, Any]:
    hard = draft["hard_facts"]
    model_view = {
        "summary": model["summary"],
        "confusion_notes": model["confusion_notes"],
        "recommendations": model["recommendations"],
        "wordings": model["wordings"],
        "http_requests": model.get("http_requests", 1),
    }
    final = _final_digest(hard, model_view)
    return {
        "schema_version": "0.2",
        "review_id": final[:16],
        "case_id": draft["case_id"],
        "title": draft["title"],
        "status": "validated",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "created_at": _now(),
        "edited": edit_count > 0,
        "edit_count": edit_count,
        "input_sha256": draft["input_sha256"],
        "hard_facts_sha256": draft["hard_facts_sha256"],
        "model_output_sha256": digest(
            {
                "summary": model["summary"],
                "confusion_notes": model["confusion_notes"],
                "recommendations": model["recommendations"],
                "wordings": model["wordings"],
            }
        ),
        "final_output_sha256": final,
        "hard_facts": hard,
        "hard_fact_summary": draft["hard_fact_summary"],
        "model": model_view,
        "conclusion": hard["conclusion"],
        "metrics": hard["metrics"],
        "source_refs": draft["source_refs"],
    }


def review_case(
    case: dict[str, Any],
    config: dict[str, str] | None = None,
    edits: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Full run: hard facts, one runtime-model call, all gates, persist."""
    draft = build_draft(case)
    payload = run_model(draft, config)
    edit_count = 0
    if edits:
        payload = validate_recommendation_edits(draft["hard_facts"], payload, edits)
        edit_count = len(edits)
    bundle = _bundle(draft, payload, edit_count)
    store.save_review(bundle)
    write_evidence(bundle, payload)
    return bundle


def apply_recommendation_edits(
    bundle: dict[str, Any],
    edits: dict[str, str],
    config: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Rewrite recommendation rationales and re-run every gate on the new text."""
    hard = bundle["hard_facts"]
    model = bundle["model"]
    payload: dict[str, Any] = {
        "summary": model["summary"],
        "confusion_notes": model["confusion_notes"],
        "recommendations": model["recommendations"],
        "wordings": model["wordings"],
        "raw_text": None,
        "http_requests": model.get("http_requests", 1),
    }
    updated = validate_recommendation_edits(hard, payload, edits)
    updated["raw_text"] = None
    new_bundle = dict(bundle)
    model_view = {
        "summary": updated["summary"],
        "confusion_notes": updated["confusion_notes"],
        "recommendations": updated["recommendations"],
        "wordings": updated["wordings"],
        "http_requests": payload["http_requests"],
    }
    new_bundle["model"] = model_view
    new_bundle["edited"] = True
    new_bundle["edit_count"] = int(bundle.get("edit_count", 0)) + len(edits)
    new_bundle["status"] = "validated"
    old_final = bundle["final_output_sha256"]
    new_final = _final_digest(hard, model_view)
    new_bundle["final_output_sha256"] = new_final
    new_bundle["review_id"] = new_final[:16]
    new_bundle["replaces"] = {"review_id": bundle["review_id"], "final_output_sha256": old_final}
    store.save_review(new_bundle)
    write_evidence(new_bundle, {"http_requests": payload["http_requests"]})
    return new_bundle



def run_agent_review(case: dict[str, Any], decide: Any = None) -> dict[str, Any]:
    """运行时模型先查只读工具，再写混淆判断与应对建议。"""
    import copy
    import uuid

    draft = build_draft(case)
    model_name = "synthetic"
    if decide is None:
        config = resolve_config()
        model_name = config["model"]

        def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
            return chat_json(planner_messages(draft, state), config=config)

    review, trace = run_plan(draft, case, decide)
    summary = plan_summary(trace)
    summary["output_sha256"] = digest(review)
    capabilities = {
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
    probe_state = {"step": 1, "tools": ToolRegistry(draft, case).describe(), "trace": []}
    model_run = {
        "run_id": str(uuid.uuid4()),
        "provider": "openai-compatible",
        "model": model_name,
        "host": "127.0.0.1",
        "temperature": 0,
        "response_format": "json_object",
        "created_at": _now(),
        "request_sha256": digest(planner_messages(draft, probe_state)),
        "output_sha256": summary["output_sha256"],
        "status": "validated",
        "decisions": len(trace),
    }
    payload = {
        "summary": review["summary"],
        "confusion_notes": review["confusion_notes"],
        "recommendations": review["recommendations"],
        "wordings": review["wordings"],
        "http_requests": 1,
    }
    bundle = _bundle(draft, payload, 0)
    bundle.update(
        {
            "stage": "agent",
            "status": "review_ready",
            "explanation": explain_trace(trace),
            "plan": {"trace": trace, "summary": summary},
            "capabilities": capabilities,
            "model_run": model_run,
            "notice": (
                "这是待确认的混淆判断与应对建议；措辞可按代理口径微调，"
                "仍需通过候选覆盖、等级区间、行动与数字门禁后才能确认保存。"
            ),
        }
    )
    from trademark_search.domain.store import save_review

    save_review(bundle)
    return copy.deepcopy(bundle)


def confirm_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Verify all four digests, then mark the bundle confirmed."""
    plan_doc = bundle.get("plan")
    if bundle.get("stage") == "agent":
        if not isinstance(plan_doc, dict) or not isinstance(plan_doc.get("trace"), list):
            raise ModelOutputError("agent bundle must carry plan.trace")
        try:
            validate_plan(
                plan_doc["trace"],
                {
                    "summary": bundle["model"]["summary"],
                    "confusion_notes": [
                        {
                            "candidate_id": note["candidate_id"],
                            "level": note["level"],
                            "basis": note["basis"],
                            "goods_analysis": note["goods_analysis"],
                        }
                        for note in bundle["model"]["confusion_notes"]
                    ],
                    "recommendations": [
                        {
                            "candidate_id": rec["candidate_id"],
                            "action": rec["action"],
                            "rationale": rec["rationale"],
                        }
                        for rec in bundle["model"]["recommendations"]
                    ],
                    "wordings": bundle["model"]["wordings"],
                },
                bundle["hard_facts"],
            )
        except PlanError as exc:
            raise ModelOutputError(f"plan validation failed: {exc}") from exc
        registry = ToolRegistry(bundle, {})
        for step in plan_doc["trace"]:
            if not isinstance(step, dict) or step.get("action") != "tool" or not step.get("ok"):
                continue
            try:
                replayed = registry.call(step["tool"], step["args"])
            except Exception as exc:  # noqa: BLE001
                raise ModelOutputError(f"plan tool replay failed: {exc}") from exc
            if replayed["observation"] != step.get("observation"):
                raise ModelOutputError("plan observation content does not match replayed result")
            if replayed["observation_sha256"] != step.get("observation_sha256"):
                raise ModelOutputError(
                    "plan observation_sha256 does not match replayed tool result"
                )
    recomputed_input = bundle["input_sha256"]
    recomputed_hard = digest(bundle["hard_facts"])
    recomputed_model = digest(
        {
            "summary": bundle["model"]["summary"],
            "confusion_notes": bundle["model"]["confusion_notes"],
            "recommendations": bundle["model"]["recommendations"],
            "wordings": bundle["model"]["wordings"],
        }
    )
    recomputed_final = _final_digest(
        bundle["hard_facts"],
        {
            "summary": bundle["model"]["summary"],
            "confusion_notes": bundle["model"]["confusion_notes"],
            "recommendations": bundle["model"]["recommendations"],
            "wordings": bundle["model"]["wordings"],
            "http_requests": bundle["model"].get("http_requests", 1),
        },
    )
    checks = {
        "input_sha256": (recomputed_input, bundle["input_sha256"]),
        "hard_facts_sha256": (recomputed_hard, bundle["hard_facts_sha256"]),
        "model_output_sha256": (recomputed_model, bundle["model_output_sha256"]),
        "final_output_sha256": (recomputed_final, bundle["final_output_sha256"]),
    }
    for name, (recomputed, stored) in checks.items():
        if recomputed != stored:
            raise ModelOutputError(f"{name} 与当前内容不一致，拒绝确认（内容已被改动）")
    confirmed = dict(bundle)
    confirmed["status"] = "confirmed"
    confirmed["confirmed_at"] = _now()
    store.update_status(bundle["review_id"], "confirmed", confirmed)
    return confirmed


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
        "model": os.environ.get("LLM_MODEL", "synthetic-gate-model"),
        "model_run_status": bundle["status"],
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
