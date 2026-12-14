"""Runtime-model call plus the seven gates that keep model prose inside hard facts."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from trademark_search.domain.analysis import LEVEL_ORDER, candidate_index
from trademark_search.domain.facts import model_input
from trademark_search.domain.spec import ACTIONS, CHANNELS, CONFUSION_LEVELS, FORBIDDEN_PHRASES

MODEL_KEYS = frozenset({"summary", "confusion_notes", "recommendations", "wordings"})
NOTE_KEYS = frozenset({"candidate_id", "level", "basis", "goods_analysis"})
RECOMMENDATION_KEYS = frozenset({"candidate_id", "action", "rationale"})
WORDING_KEYS = frozenset({"channel", "text"})

SYSTEM_PROMPT = (
    "你是商标近似复核助手。程序已算定音/形/义相似度、尼斯分类关系、分档与结论，"
    "这些数字与分档不可改动。你只做一件事：结合商品/服务语义，对每个复核候选给出"
    "混淆可能性判断与应对建议，并输出严格 JSON。"
)

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_GOODS_SPLIT = re.compile(r"[、，,;；\s/]+")


class ModelNotConfigured(RuntimeError):
    """Raised when the runtime model endpoint is not configured."""


ModelConfigError = ModelNotConfigured


class ModelCallError(RuntimeError):
    """Raised when the runtime model call fails."""


class ModelOutputError(ValueError):
    """Raised when model output violates a gate."""


def model_config() -> dict[str, Any] | None:
    """Resolve the effective config on every call; never cache or inject globals."""
    from trademark_search.domain.ai_settings import effective_config

    try:
        return effective_config()
    except ModelConfigError:
        return None


def _request_body(payload: dict[str, Any], model: str) -> dict[str, Any]:
    return {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
    }


def base_request_sha256(draft: dict[str, Any], model: str) -> str:
    from trademark_search.domain.facts import digest

    return digest(_request_body(model_input(draft), model))


def _endpoint(base_url: str) -> str:
    if base_url.endswith("/chat/completions"):
        return base_url
    return f"{base_url}/chat/completions"


def call_model(payload: dict[str, Any], config: dict[str, Any], timeout: float = 60.0) -> str:
    body = json.dumps(
        _request_body(payload, config["model"]),
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if config.get("api_key"):
        headers["Authorization"] = f"Bearer {config['api_key']}"
    request = urllib.request.Request(
        _endpoint(config["base_url"]),
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=float(timeout)) as response:
            raw = response.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModelCallError(f"runtime model call failed: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ModelCallError("runtime model returned non-JSON envelope") from exc
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelCallError("runtime model envelope lacks choices[0].message.content") from exc
    if not isinstance(content, str) or not content.strip():
        raise ModelCallError("runtime model returned empty content")
    return content


def parse_payload(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"model output is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("model output must be a JSON object")
    return data


def _check_length(text: Any, low: int, high: int, field: str) -> str:
    if not isinstance(text, str):
        raise ModelOutputError(f"{field} must be a string")
    stripped = text.strip()
    if not (low <= len(stripped) <= high):
        raise ModelOutputError(f"{field} length must be {low}..{high}, got {len(stripped)}")
    return stripped


def _number_tokens(value: Any) -> set[str]:
    tokens: set[str] = set()
    text = json.dumps(value, ensure_ascii=False, default=str)
    for raw in _NUMBER.findall(text.replace(",", "")):
        tokens.add(raw.lstrip("0") or "0")
        if "." in raw:
            tokens.add(raw.rstrip("0").rstrip("."))
        else:
            tokens.add(f"{raw}.0")
    return tokens


def numeric_whitelist(hard: dict[str, Any]) -> set[str]:
    tokens = _number_tokens(hard)
    for row in hard["candidates"]:
        for key in ("composite", "sound", "form", "meaning"):
            value = row["scores"].get(key)
            if isinstance(value, (int, float)):
                tokens.add(str(int(value)) if float(value).is_integer() else str(value))
    return tokens


def _check_numbers(text: str, whitelist: set[str], field: str) -> None:
    for raw in _NUMBER.findall(text.replace(",", "")):
        normalized = raw.lstrip("0") or "0"
        if normalized in whitelist or raw in whitelist:
            continue
        if "." in raw and (raw.rstrip("0").rstrip(".") in whitelist or f"{raw}.0" in whitelist):
            continue
        raise ModelOutputError(f"{field} 出现硬事实之外的数字：{raw}")


def _goods_tokens(hard: dict[str, Any]) -> set[str]:
    tokens: set[str] = set()
    for item in hard["query"].get("goods") or []:
        tokens.update(part for part in _GOODS_SPLIT.split(item["name"]) if len(part) >= 2)
    for row in hard["candidates"]:
        for item in row.get("goods") or []:
            tokens.update(part for part in _GOODS_SPLIT.split(item["name"]) if len(part) >= 2)
    return tokens


def _check_forbidden(text: str, field: str) -> None:
    for phrase in FORBIDDEN_PHRASES:
        if phrase in text:
            raise ModelOutputError(f"{field} 出现禁止表述：{phrase}")


def validate_model_output(hard: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Run all gates; return the normalized payload or raise ModelOutputError."""
    keys = set(payload)
    if keys != MODEL_KEYS:
        raise ModelOutputError(f"输出键集必须精确为 {sorted(MODEL_KEYS)}，实际 {sorted(keys)}")

    flagged = [row for row in hard["candidates"] if row["flagged"]]
    index = candidate_index(hard)
    flagged_ids = [row["candidate_id"] for row in flagged]
    whitelist = numeric_whitelist(hard)
    goods_tokens = _goods_tokens(hard)

    summary = _check_length(payload["summary"], 80, 500, "summary")
    _check_forbidden(summary, "summary")
    _check_numbers(summary, whitelist, "summary")

    notes_in = payload["confusion_notes"]
    if not isinstance(notes_in, list):
        raise ModelOutputError("confusion_notes must be an array")
    if len(notes_in) != len(flagged):
        raise ModelOutputError(
            f"confusion_notes 数量必须等于复核候选数 {len(flagged)}，实际 {len(notes_in)}"
        )
    notes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for position, note in enumerate(notes_in):
        if not isinstance(note, dict):
            raise ModelOutputError(f"confusion_notes[{position}] must be an object")
        if set(note) != NOTE_KEYS:
            raise ModelOutputError(
                f"confusion_notes[{position}] 键集必须为 {sorted(NOTE_KEYS)}，实际 {sorted(note)}"
            )
        candidate_id = str(note["candidate_id"]).strip()
        if candidate_id not in index:
            raise ModelOutputError(
                f"confusion_notes[{position}].candidate_id 不在候选中：{candidate_id}"
            )
        if candidate_id in seen:
            raise ModelOutputError(f"confusion_notes 重复候选：{candidate_id}")
        seen.add(candidate_id)
        row = index[candidate_id]
        if not row["flagged"]:
            raise ModelOutputError(f"{candidate_id} 未达到检索阈值，不应出现在复核批注中")
        level = str(note["level"]).strip()
        if level not in CONFUSION_LEVELS:
            raise ModelOutputError(f"{candidate_id}.level 必须为 高/中/低")
        low = LEVEL_ORDER.index(row["level_min"])
        high = LEVEL_ORDER.index(row["level_max"])
        if not low <= LEVEL_ORDER.index(level) <= high:
            raise ModelOutputError(
                f"{candidate_id}.level={level} 越界："
                f"程序允许范围 {row['level_min']}..{row['level_max']}"
            )
        basis = _check_length(note["basis"], 40, 260, f"{candidate_id}.basis")
        goods = _check_length(note["goods_analysis"], 40, 240, f"{candidate_id}.goods_analysis")
        if not any(token in goods for token in goods_tokens):
            raise ModelOutputError(f"{candidate_id}.goods_analysis 未引用任何商品/服务名称")
        for field_name, text in (("basis", basis), ("goods_analysis", goods)):
            _check_forbidden(text, f"{candidate_id}.{field_name}")
            _check_numbers(text, whitelist, f"{candidate_id}.{field_name}")
        notes.append(
            {
                "candidate_id": candidate_id,
                "level": level,
                "basis": basis,
                "goods_analysis": goods,
                "program_band": row["band_label"],
                "program_composite": row["scores"]["composite"],
                "class_relation": row["class_relation"],
            }
        )
    if seen != set(flagged_ids):
        missing = sorted(set(flagged_ids) - seen)
        raise ModelOutputError(f"confusion_notes 缺少复核候选：{missing}")

    recommendations_in = payload["recommendations"]
    if not isinstance(recommendations_in, list):
        raise ModelOutputError("recommendations must be an array")
    if len(recommendations_in) != len(flagged):
        raise ModelOutputError(
            f"recommendations 数量必须等于复核候选数 {len(flagged)}，实际 {len(recommendations_in)}"
        )
    level_by_id = {note["candidate_id"]: note["level"] for note in notes}
    recommendations: list[dict[str, Any]] = []
    rec_seen: set[str] = set()
    for position, item in enumerate(recommendations_in):
        if not isinstance(item, dict):
            raise ModelOutputError(f"recommendations[{position}] must be an object")
        if set(item) != RECOMMENDATION_KEYS:
            raise ModelOutputError(
                f"recommendations[{position}] 键集必须为 {sorted(RECOMMENDATION_KEYS)}，"
                f"实际 {sorted(item)}"
            )
        candidate_id = str(item["candidate_id"]).strip()
        if candidate_id not in index or not index[candidate_id]["flagged"]:
            raise ModelOutputError(f"recommendations[{position}] 指向非复核候选：{candidate_id}")
        if candidate_id in rec_seen:
            raise ModelOutputError(f"recommendations 重复候选：{candidate_id}")
        rec_seen.add(candidate_id)
        action = str(item["action"]).strip()
        if action not in ACTIONS:
            raise ModelOutputError(f"{candidate_id}.action 必须为 {ACTIONS} 之一")
        rationale = _check_length(item["rationale"], 30, 200, f"{candidate_id}.rationale")
        _check_forbidden(rationale, f"{candidate_id}.rationale")
        _check_numbers(rationale, whitelist, f"{candidate_id}.rationale")
        row = index[candidate_id]
        if level_by_id[candidate_id] == "高" and row["class_relation"].startswith("同类"):
            if action == "继续申请":
                raise ModelOutputError(f"{candidate_id} 高混淆且同类，建议不得为继续申请")
        if row["status"] == "dead" and level_by_id[candidate_id] == "低" and action != "继续申请":
            raise ModelOutputError(f"{candidate_id} 引证已失效且混淆低，建议应为继续申请")
        recommendations.append(
            {
                "candidate_id": candidate_id,
                "action": action,
                "rationale": rationale,
                "level": level_by_id[candidate_id],
                "name": row["name"],
            }
        )
    if rec_seen != set(flagged_ids):
        missing_recs = sorted(set(flagged_ids) - rec_seen)
        raise ModelOutputError(f"recommendations 缺少复核候选：{missing_recs}")

    wordings_in = payload["wordings"]
    if not isinstance(wordings_in, list) or not 3 <= len(wordings_in) <= 6:
        raise ModelOutputError("wordings 必须为 3~6 条")
    wordings: list[dict[str, str]] = []
    for position, item in enumerate(wordings_in):
        if not isinstance(item, dict):
            raise ModelOutputError(f"wordings[{position}] must be an object")
        if set(item) != WORDING_KEYS:
            raise ModelOutputError(
                f"wordings[{position}] 键集必须为 {sorted(WORDING_KEYS)}，实际 {sorted(item)}"
            )
        channel = str(item["channel"]).strip()
        if channel not in CHANNELS:
            raise ModelOutputError(f"wordings[{position}].channel 必须为 {CHANNELS} 之一")
        text = _check_length(item["text"], 40, 300, f"wordings[{position}].text")
        _check_forbidden(text, f"wordings[{position}].text")
        _check_numbers(text, whitelist, f"wordings[{position}].text")
        wordings.append({"channel": channel, "text": text})

    return {
        "summary": summary,
        "confusion_notes": notes,
        "recommendations": recommendations,
        "wordings": wordings,
    }


def run_model(draft: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call the runtime model once and return the gate-checked payload."""
    cfg = config or model_config()
    if cfg is None:
        raise ModelNotConfigured(
            "runtime model is not configured: set LLM_BASE_URL, LLM_MODEL and LLM_API_KEY"
        )
    content = call_model(model_input(draft), cfg, timeout=float(cfg.get("timeout", "60")))
    payload = parse_payload(content)
    checked = validate_model_output(draft["hard_facts"], payload)
    checked["raw_text"] = content
    checked["http_requests"] = 1
    return checked


def validate_recommendation_edits(
    hard: dict[str, Any],
    payload: dict[str, Any],
    edits: dict[str, str],
) -> dict[str, Any]:
    """Apply user edits to recommendation rationales, then re-run the same gates."""
    if not edits:
        return payload
    known = {item["candidate_id"] for item in payload["recommendations"]}
    unknown = sorted(set(edits) - known)
    if unknown:
        raise ModelOutputError(f"改写指向不存在的建议：{unknown}")
    updated: list[dict[str, Any]] = []
    for item in payload["recommendations"]:
        candidate_id = item["candidate_id"]
        if candidate_id not in edits:
            updated.append(dict(item))
            continue
        text = _check_length(edits[candidate_id], 30, 200, f"{candidate_id}.rationale")
        _check_forbidden(text, f"{candidate_id}.rationale")
        _check_numbers(text, numeric_whitelist(hard), f"{candidate_id}.rationale")
        updated.append(dict(item, rationale=text, edited=True))
    candidate = dict(payload, recommendations=updated)
    returned = validate_model_output(
        hard,
        {
            "summary": candidate["summary"],
            "confusion_notes": [
                {
                    "candidate_id": note["candidate_id"],
                    "level": note["level"],
                    "basis": note["basis"],
                    "goods_analysis": note["goods_analysis"],
                }
                for note in candidate["confusion_notes"]
            ],
            "recommendations": [
                {
                    "candidate_id": item["candidate_id"],
                    "action": item["action"],
                    "rationale": item["rationale"],
                }
                for item in candidate["recommendations"]
            ],
            "wordings": [
                {"channel": item["channel"], "text": item["text"]} for item in candidate["wordings"]
            ],
        },
    )
    merged: list[dict[str, Any]] = []
    by_id = {item["candidate_id"]: item for item in candidate["recommendations"]}
    for item in returned["recommendations"]:
        original = by_id[item["candidate_id"]]
        merged.append(dict(item, edited=bool(original.get("edited"))))
    returned["recommendations"] = merged
    returned["raw_text"] = payload.get("raw_text")
    returned["http_requests"] = payload.get("http_requests", 1)
    return returned


PLANNER_SYSTEM = (
    "你是商标近似复核的规划器。每轮只输出一个 JSON 决策："
    '{"action":"tool","tool":"工具名","args":{...},"reason":"为什么查"} 或 '
    '{"action":"final","output":{...},"reason":"为什么可收口"}。'
    "工具只返回程序已算定的音形义分数、分档、类别关系与结论，不得改写数字或分档。"
    "最多 5 轮；final 前必须至少成功调用一次工具。"
    "final 必须只有 summary、confusion_notes、recommendations、wordings："
    "confusion_notes 每个复核候选一条（candidate_id、level、basis、goods_analysis），"
    "recommendations 每个复核候选一条（candidate_id、action、rationale），"
    "wordings 3-6 条（channel、text）。数字逐字来自事实，只输出 JSON。"
)


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base if base.endswith("/chat/completions") else f"{base}/chat/completions"


def chat_json(
    messages: list[dict[str, str]],
    *,
    config: dict[str, str] | None = None,
    retries: int = 0,
) -> dict[str, Any]:
    config = config or model_config()
    payload = {
        "model": config["model"],
        "messages": messages,
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if config["api_key"]:
        headers["Authorization"] = f"Bearer {config['api_key']}"
    endpoint = _endpoint(config["base_url"])
    attempts = retries + 1
    for attempt in range(attempts):
        request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            timeout = float(config.get("timeout", "30"))
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
            break
        except urllib.error.HTTPError as exc:
            raise ModelCallError(f"模型接口返回 HTTP 错误：{exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt + 1 >= attempts:
                raise ModelCallError(f"模型接口网络错误：{exc}") from exc
            time.sleep(0.5 * (attempt + 1))
    try:
        envelope = json.loads(raw.decode("utf-8"))
        content = envelope["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ModelCallError("模型响应外壳不合法") from exc
    if not isinstance(content, str):
        raise ModelCallError("模型消息体必须是 JSON 字符串")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"模型输出不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ModelOutputError("模型输出必须是 JSON 对象")
    return parsed


def probe_model(config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or model_config()
    started = time.monotonic()
    try:
        chat_json(
            [{"role": "user", "content": "只回复 {\"status\":\"ok\"} 的 JSON。"}],
            config=config,
        )
    except (ModelCallError, ModelOutputError) as exc:
        return {"status": "failed", "detail": str(exc), "model": config["model"]}
    return {
        "status": "ok",
        "model": config["model"],
        "host": urllib.parse.urlparse(config["base_url"]).netloc,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def _trace_view(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    view = []
    for item in trace[-4:]:
        observation = item.get("observation")
        if isinstance(observation, dict):
            text = json.dumps(observation, ensure_ascii=False, separators=(",", ":"))
            if len(text) > 1600:
                observation = {"truncated": text[:1600]}
        view.append(
            {
                "step": item.get("step"),
                "action": item.get("action"),
                "tool": item.get("tool"),
                "args": item.get("args"),
                "reason": item.get("reason"),
                "ok": item.get("ok"),
                "error": item.get("error"),
                "observation": observation,
                "observation_sha256": item.get("observation_sha256"),
            }
        )
    return view


def planner_messages(draft: dict[str, Any], state: dict[str, Any]) -> list[dict[str, str]]:
    facts = draft["hard_facts"]
    payload = {
        "task": draft["model_task"],
        "artifact_kind": draft["artifact_kind"],
        "query": facts["query"],
        "metrics": facts["metrics"],
        "conclusion": facts["conclusion"],
        "flagged": [
            {
                "candidate_id": row["candidate_id"],
                "name": row["name"],
                "band": row["band"],
                "level_min": row["level_min"],
                "level_max": row["level_max"],
            }
            for row in facts["flagged"]
        ],
        "step": state["step"],
        "tools": state["tools"],
        "trace": _trace_view(state["trace"]),
    }
    return [
        {"role": "system", "content": PLANNER_SYSTEM},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
    ]


def resolve_config() -> dict[str, Any]:
    """Return the effective config resolved at call time (no global env injection)."""
    cfg = model_config()
    if not cfg:
        raise ModelNotConfigured("runtime model is not configured")
    return cfg
