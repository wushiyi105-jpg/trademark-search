"""TS-R3 remote evidence: real exchanges, dual finals, edits, recovery and byte manifest."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import fixture_model
import pytest
from fastapi.testclient import TestClient

from trademark_search.domain.engine import (
    apply_recommendation_edits,
    confirm_bundle,
    export_json,
    export_markdown,
    review_case,
    run_agent_review,
)
from trademark_search.domain.facts import build_draft, digest, model_input
from trademark_search.domain.model import validate_model_output
from trademark_search.domain.store import db_path
from trademark_search.iface.web import app as web_app

EDITED_TEXT = (
    "改：建议先限缩商品范围，再核对在先商标的法律状态与共存空间，"
    "避免在相同服务上直接冲突，具体取舍仍需结合经营范围确定。"
)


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


def _write_json(root: Path, name: str, payload: Any) -> None:
    (root / name).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_text(root: Path, name: str, payload: str) -> None:
    (root / name).write_text(payload, encoding="utf-8")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest_mismatches(root: Path, entries: list[dict[str, Any]]) -> dict[str, Any]:
    details = []
    for entry in entries:
        path = root / entry["name"]
        if not path.is_file():
            details.append({"name": entry["name"], "reason": "missing"})
            continue
        if entry["bytes"] != path.stat().st_size or entry["sha256"] != _file_sha256(path):
            details.append(
                {
                    "name": entry["name"],
                    "expected_bytes": entry["bytes"],
                    "actual_bytes": path.stat().st_size,
                    "expected_sha256": entry["sha256"],
                    "actual_sha256": _file_sha256(path),
                }
            )
    return {"count": len(details), "details": details}


def _manifest(root: Path) -> dict[str, Any]:
    entries = []
    for path in sorted(root.glob("*")):
        if not path.is_file() or path.name == "manifest.json":
            continue
        entries.append(
            {"name": path.name, "bytes": path.stat().st_size, "sha256": _file_sha256(path)}
        )
    checked = _manifest_mismatches(root, entries)
    return {
        "files": entries,
        "mismatches": checked["count"],
        "mismatch_details": checked["details"],
        "sha256": digest(entries),
    }


def test_manifest_hashes_original_bytes_and_detects_byte_change(tmp_path: Path) -> None:
    path = tmp_path / "agent-bundle.json"
    path.write_bytes(b'{"a":1}\n')
    manifest = _manifest(tmp_path)
    assert manifest["files"][0]["sha256"] == hashlib.sha256(b'{"a":1}\n').hexdigest()
    assert manifest["files"][0]["bytes"] == path.stat().st_size
    assert manifest["mismatches"] == 0

    changed = bytearray(path.read_bytes())
    changed[-2] ^= 0x01
    path.write_bytes(bytes(changed))
    reread = _manifest_mismatches(tmp_path, manifest["files"])
    assert reread["count"] == 1
    assert reread["details"][0]["name"] == "agent-bundle.json"


def _use(monkeypatch: pytest.MonkeyPatch, server: Any, model: str = "synthetic") -> None:
    monkeypatch.setenv("LLM_BASE_URL", server.base_url)
    monkeypatch.setenv("LLM_MODEL", model)
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_TIMEOUT", "5")


def _plan(review: dict[str, Any], *, include_failure: bool = False) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    if include_failure:
        steps.append(
            {
                "action": "tool",
                "tool": "candidate_detail",
                "args": {"candidate_id": "C-NOT-EXIST"},
                "reason": "先触发一个可复现的参数失败",
            }
        )
    steps.extend(
        [
            {"action": "tool", "tool": "trademark_profile", "args": {}, "reason": "先看整体"},
            {
                "action": "tool",
                "tool": "candidate_detail",
                "args": {"candidate_id": "C-01"},
                "reason": "核对首个复核候选",
            },
            {"action": "final", "output": _bare(review), "reason": "证据齐"},
        ]
    )
    return steps


def test_remote_evidence(
    sample_case: dict[str, Any],
    synthetic_servers: Any,
    isolated_db: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = os.getenv("TRADEMARK_SEARCH_EVIDENCE_DIR")
    if not target:
        pytest.skip("未设置远端证据输出目录")
    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    _write_json(root, "case.json", sample_case)

    review_a = build_review(sample_case)
    review_b = copy.deepcopy(review_a)
    review_b["summary"] += "本单为第二份合成复核，仅用于同输入对照。"
    review_b = validate_model_output(build_draft(sample_case)["hard_facts"], _bare(review_b))
    base_a = synthetic_servers(json.dumps(_bare(review_a), ensure_ascii=False))
    _use(monkeypatch, base_a)
    bundle_a = review_case(sample_case)
    record_a = confirm_bundle(sample_case, bundle_a)
    base_b = synthetic_servers(json.dumps(_bare(review_b), ensure_ascii=False))
    _use(monkeypatch, base_b)
    bundle_b = review_case(sample_case)
    record_b = confirm_bundle(sample_case, bundle_b)
    _write_json(root, "base-a-bundle.json", bundle_a)
    _write_json(root, "base-a-record.json", record_a)
    _write_text(root, "base-a.md", export_markdown(record_a))
    _write_text(root, "base-a.json", export_json(record_a))
    _write_json(root, "base-b-bundle.json", bundle_b)
    _write_json(root, "base-b-record.json", record_b)
    _write_text(root, "base-b.md", export_markdown(record_b))
    _write_text(root, "base-b.json", export_json(record_b))
    _write_json(
        root,
        "exchange-base.json",
        {"a": base_a.bodies, "b": base_b.bodies},
    )
    assert record_a["input_sha256"] == record_b["input_sha256"]
    assert record_a["hard_facts_sha256"] == record_b["hard_facts_sha256"]
    assert record_a["final_output_sha256"] != record_b["final_output_sha256"]

    agent_review = build_review(sample_case)
    agent_server = synthetic_servers(queue=_plan(agent_review))
    _use(monkeypatch, agent_server)
    agent_bundle = run_agent_review(sample_case)
    agent_record = confirm_bundle(sample_case, agent_bundle)
    _write_json(root, "agent-bundle.json", agent_bundle)
    _write_json(root, "agent-record.json", agent_record)
    _write_text(root, "agent.md", export_markdown(agent_record))
    _write_text(root, "agent.json", export_json(agent_record))
    _write_json(root, "exchange-agent.json", agent_server.bodies)
    assert agent_record["stage"] == "agent"
    assert len(agent_record["plan"]["trace"]) == 3
    assert agent_record["capabilities"]

    first_candidate = agent_bundle["model_output"]["recommendations"][0]["candidate_id"]
    edited_bundle = apply_recommendation_edits(agent_bundle, {first_candidate: EDITED_TEXT})
    edited_record = confirm_bundle(sample_case, edited_bundle)
    _write_json(root, "edited-bundle.json", edited_bundle)
    _write_json(root, "edited-record.json", edited_record)
    _write_text(root, "edited.md", export_markdown(edited_record))
    _write_text(root, "edited.json", export_json(edited_record))
    assert edited_record["edited"] is True
    assert edited_record["final_output_sha256"] != edited_record["model_output_sha256"]
    assert edited_record["edit_log"][0]["before"] == (
        agent_bundle["model_output"]["recommendations"][0]["rationale"]
    )

    recovery_review = build_review(sample_case)
    recovery_server = synthetic_servers(queue=_plan(recovery_review, include_failure=True))
    _use(monkeypatch, recovery_server)
    recovery_bundle = run_agent_review(sample_case)
    recovery_record = confirm_bundle(sample_case, recovery_bundle)
    _write_json(root, "recovery-bundle.json", recovery_bundle)
    _write_json(root, "recovery-record.json", recovery_record)
    _write_text(root, "recovery.md", export_markdown(recovery_record))
    _write_text(root, "recovery.json", export_json(recovery_record))
    _write_json(root, "exchange-recovery.json", recovery_server.bodies)
    assert recovery_record["stage"] == "agent"
    assert any(
        not step["ok"] and step["error"].startswith("ToolArgumentError:")
        for step in recovery_record["plan"]["trace"]
    )

    live_a = synthetic_servers(json.dumps(_bare(review_a), ensure_ascii=False))
    live_b = synthetic_servers(json.dumps(_bare(review_b), ensure_ascii=False))
    for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT"):
        monkeypatch.delenv(key, raising=False)
    client = TestClient(web_app)
    save_a = client.post(
        "/settings/ai",
        json={"base_url": live_a.base_url, "model": "synthetic-a", "api_key": "synthetic-key-a"},
    )
    review_live_a = client.post("/api/review", json={"case": sample_case})
    save_b = client.post(
        "/settings/ai",
        json={"base_url": live_b.base_url, "model": "synthetic-b", "api_key": "synthetic-key-b"},
    )
    review_live_b = client.post("/api/review", json={"case": sample_case})
    assert save_a.status_code == 200
    assert review_live_a.status_code == 200, review_live_a.text
    assert review_live_a.json()["model_run"]["model"] == "synthetic-a"
    assert live_a.authorization[-1] == "Bearer synthetic-key-a"
    assert save_b.status_code == 200
    assert review_live_b.status_code == 200, review_live_b.text
    assert review_live_b.json()["model_run"]["model"] == "synthetic-b"
    assert live_b.authorization[-1] == "Bearer synthetic-key-b"
    auth_a = live_a.authorization[-1]
    auth_b = live_b.authorization[-1]
    before_clear_a = len(live_a.bodies)
    before_clear_b = len(live_b.bodies)
    clear = client.delete("/settings/ai/key")
    review_clear = client.post("/api/review", json={"case": sample_case})
    assert clear.status_code == 200
    assert review_clear.status_code == 503
    assert len(live_a.bodies) == before_clear_a
    assert len(live_b.bodies) == before_clear_b
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    review_env = client.post("/api/review", json={"case": sample_case})
    assert review_env.status_code == 200, review_env.text
    assert live_b.authorization[-1] == "Bearer env-key"
    _write_json(
        root,
        "live-byok-http.json",
        {
            "db": str(db_path()),
            "phases": [
                {"phase": "save-a", "status": save_a.status_code, "view": save_a.json()},
                {
                    "phase": "review-a",
                    "status": review_live_a.status_code,
                    "model": review_live_a.json()["model_run"]["model"],
                    "authorization": auth_a,
                },
                {
                    "phase": "save-b",
                    "status": save_b.status_code,
                    "view": save_b.json(),
                },
                {
                    "phase": "review-b",
                    "status": review_live_b.status_code,
                    "model": review_live_b.json()["model_run"]["model"],
                    "authorization": auth_b,
                },
                {"phase": "clear", "status": clear.status_code, "view": clear.json()},
                {
                    "phase": "review-after-clear",
                    "status": review_clear.status_code,
                    "detail": review_clear.json().get("detail"),
                },
                {
                    "phase": "review-with-env-key",
                    "status": review_env.status_code,
                    "authorization": live_b.authorization[-1],
                },
            ],
            "live_a_requests": len(live_a.bodies),
            "live_b_requests": len(live_b.bodies),
        },
    )

    manifest = _manifest(root)
    _write_json(root, "manifest.json", manifest)
    assert manifest["files"]
    assert manifest["mismatches"] == 0
    assert _manifest_mismatches(root, manifest["files"])["count"] == 0