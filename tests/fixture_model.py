"""Synthetic runtime model: builds a gate-clean payload from the program facts."""
from __future__ import annotations

from typing import Any

SUMMARY = (
    "程序已按呼叫、字形与含义三要素算定相似度与分档，并按尼斯分类判断商品关系。"
    "以下逐件给出混淆可能性判断，重点说明商品与服务在消费对象、使用场景与销售渠道上的重合程度，"
    "供申请人决定是否修改标识、限缩商品范围或准备答复思路。"
)


def _goods_names(payload: dict[str, Any], candidate: dict[str, Any]) -> tuple[str, str]:
    candidate_goods = [item["name"] for item in candidate.get("goods") or [] if item.get("name")]
    query_goods = [item["name"] for item in payload["query"].get("goods") or [] if item.get("name")]
    cand = candidate_goods[0] if candidate_goods else "同类服务"
    query = query_goods[0] if query_goods else "申请服务"
    return cand, query


def _level(candidate: dict[str, Any]) -> str:
    minimum = candidate["level_min"]
    maximum = candidate["level_max"]
    if minimum == "高":
        return "高"
    if maximum == "低":
        return "低"
    return "中"


def _action(candidate: dict[str, Any], level: str) -> str:
    if level == "高":
        return "修改标识"
    if candidate.get("status") == "dead":
        return "继续申请"
    if candidate["band"] == "medium":
        return "限缩商品"
    return "继续申请"


def build_payload(payload: dict[str, Any]) -> dict[str, Any]:
    flagged = [item for item in payload["candidates"] if item.get("flagged")]
    notes: list[dict[str, str]] = []
    recommendations: list[dict[str, str]] = []
    for candidate in flagged:
        level = _level(candidate)
        goods, query_goods = _goods_names(payload, candidate)
        notes.append(
            {
                "candidate_id": candidate["candidate_id"],
                "level": level,
                "basis": (
                    f"该候选与申请标识在呼叫与字形上接近，程序分档为{candidate['band_label']}，"
                    f"分类关系为{candidate['class_relation']}，引证状态为{candidate['status_label']}。"
                    "相关公众在相同或关联服务场景下容易把两者视为同一来源。"
                ),
                "goods_analysis": (
                    f"候选指定商品为{goods}，与申请人的{query_goods}在服务对象、消费场景与销售渠道上重合，"
                    "商品语义层面难以区分来源，构成相同或类似服务的可能性较高。"
                ),
            }
        )
        action = _action(candidate, level)
        recommendations.append(
            {
                "candidate_id": candidate["candidate_id"],
                "action": action,
                "rationale": (
                    f"按当前分档与分类关系，建议采取{action}，避免在相同服务上与在先权利直接冲突；"
                    "具体取舍仍需结合申请人的实际经营范围与预算确定。"
                ),
            }
        )
    wordings = [
        {
            "channel": "客户告知函",
            "text": (
                "本次检索显示存在若干近似候选，其中部分与申请标识在呼叫和字形上接近。"
                "建议在提交申请前调整标识设计或收缩商品范围，以降低被引证驳回的概率。"
            ),
        },
        {
            "channel": "代理机构沟通",
            "text": (
                "请代理机构就复核候选的分类关系与混淆可能性给出补充意见，并核对引证商标的最新法律状态，"
                "确认是否存在可用的共存协商或撤销路径。"
            ),
        },
        {
            "channel": "内部备忘",
            "text": (
                "复核结论仅用于申请前的风险评估，不构成对注册结果的承诺。"
                "后续如收到审查意见，应按本对照表逐件准备答复材料并留存检索来源版本。"
            ),
        },
    ]
    return {
        "summary": SUMMARY,
        "confusion_notes": notes,
        "recommendations": recommendations,
        "wordings": wordings,
    }
