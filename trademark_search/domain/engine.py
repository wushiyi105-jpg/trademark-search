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
    run_model,
    validate_recommendation_edits,
)
from trademark_search.domain.render import render_markdown
from trademark_search.domain.spec import ARTIFACT_KIND, MODEL_TASK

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


def confirm_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Verify all four digests, then mark the bundle confirmed."""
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
