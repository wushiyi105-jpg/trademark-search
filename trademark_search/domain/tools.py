"""只读工具：查询商标、候选、分类、证据与口径。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

TOOL_VERSION = "1.0"
TOOL_STEP_LIMIT = 5


class ToolError(ValueError):
    """工具名、参数或选择不合法。"""


class ToolNotFoundError(ToolError):
    """工具未注册。"""


class ToolArgumentError(ToolError):
    """参数不符合工具契约。"""


def _sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_str(args: dict[str, Any], key: str) -> str:
    if key not in args:
        raise ToolArgumentError(f"missing argument: {key}")
    value = args[key]
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"argument {key} must be a non-empty string")
    return value.strip()


def _require_one(args: dict[str, Any], keys: tuple[str, ...]) -> None:
    extra = [key for key in args if key not in keys]
    if extra:
        raise ToolArgumentError(f"unexpected arguments: {sorted(extra)}")


class ToolRegistry:
    def __init__(self, draft: dict[str, Any], case: dict[str, Any]) -> None:
        self.draft = draft
        self.case = case
        self.facts = draft["hard_facts"]
        self._tools: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
            "trademark_profile": (
                "案件概况：申请商标、候选数、复核数、阻断数、最高综合分与结论",
                self._trademark_profile,
            ),
            "query_detail": (
                "读取申请商标：名称、拼音、含义、类型、类别、商品与申请日",
                self._query_detail,
            ),
            "candidate_detail": (
                "按 K 编号读取候选：名称、状态、所有人、类别、音形义分数、分档与命中规则",
                self._candidate_detail,
            ),
            "class_detail": (
                "按尼斯分类号读取类别标题与候选中的商品/服务",
                self._class_detail,
            ),
            "requirement_detail": (
                "按 R 编号读取复核要求：分组、名称、是否覆盖与说明",
                self._requirement_detail,
            ),
            "confusion_evidence": (
                "按候选编号读取混淆证据：分档、类别关系、申请日先后、同主体与规则",
                self._confusion_evidence,
            ),
            "source_lookup": (
                "按 S 序号读取口径来源名称与版本",
                self._source_lookup,
            ),
        }

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {"name": name, "description": desc}
            for name, (desc, _) in sorted(self._tools.items())
        ]

    def call(self, name: Any, args: Any) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self._tools:
            raise ToolNotFoundError(f"unknown tool: {name!r}")
        if not isinstance(args, dict):
            raise ToolArgumentError("arguments must be an object")
        _, handler = self._tools[name]
        observation = handler(args)
        return {
            "tool": name,
            "args": args,
            "observation": observation,
            "observation_sha256": _sha(observation),
        }

    def _trademark_profile(self, args: dict[str, Any]) -> dict[str, Any]:
        _require_one(args, ())
        return {
            "case_id": self.draft["case_id"],
            "title": self.draft["title"],
            "query": self.facts["query"],
            "metrics": self.facts["metrics"],
            "conclusion": self.facts["conclusion"],
            "flagged_ids": [row["candidate_id"] for row in self.facts["flagged"]],
        }

    def _query_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _require_one(args, ())
        return dict(self.facts["query"])

    def _candidate_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        candidate_id = _require_str(args, "candidate_id")
        _require_one(args, ("candidate_id",))
        for row in self.facts["candidates"]:
            if row["candidate_id"] == candidate_id:
                return dict(row)
        raise ToolArgumentError(f"unknown candidate: {candidate_id}")

    def _class_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        class_no = _require_str(args, "class_no")
        _require_one(args, ("class_no",))
        matches = []
        for row in self.facts["candidates"]:
            if class_no in row["classes"]:
                matches.append(
                    {
                        "candidate_id": row["candidate_id"],
                        "name": row["name"],
                        "class_titles": row["class_titles"],
                        "goods": row["goods"],
                    }
                )
        if not matches:
            raise ToolArgumentError(f"unknown class: {class_no}")
        return {"class_no": class_no, "candidates": matches}

    def _requirement_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        req_id = _require_str(args, "req_id")
        _require_one(args, ("req_id",))
        for row in self.facts["requirements"]:
            if row["req_id"] == req_id:
                return dict(row)
        raise ToolArgumentError(f"unknown requirement: {req_id}")

    def _confusion_evidence(self, args: dict[str, Any]) -> dict[str, Any]:
        candidate_id = _require_str(args, "candidate_id")
        _require_one(args, ("candidate_id",))
        for row in self.facts["candidates"]:
            if row["candidate_id"] == candidate_id:
                return {
                    "candidate_id": row["candidate_id"],
                    "name": row["name"],
                    "band": row["band"],
                    "band_label": row["band_label"],
                    "scores": row["scores"],
                    "class_relation": row["class_relation"],
                    "date_order": row["date_order"],
                    "same_owner": row["same_owner"],
                    "rules": row["rules"],
                    "level_min": row["level_min"],
                    "level_max": row["level_max"],
                    "flagged": row["flagged"],
                }
        raise ToolArgumentError(f"unknown candidate: {candidate_id}")

    def _source_lookup(self, args: dict[str, Any]) -> dict[str, Any]:
        index = _require_str(args, "source_id")
        _require_one(args, ("source_id",))
        if not index.startswith("S") or not index[1:].isdigit():
            raise ToolArgumentError("source_id must look like S1")
        position = int(index[1:]) - 1
        sources = self.draft["source_refs"]
        if position < 0 or position >= len(sources):
            raise ToolArgumentError(f"unknown source: {index}")
        source = sources[position]
        return {"source_id": index, **source}
