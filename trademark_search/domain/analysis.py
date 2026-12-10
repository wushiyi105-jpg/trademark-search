"""Program-side hard facts: per-candidate similarity, class relation, rules, conclusion."""
from __future__ import annotations

from typing import Any

from trademark_search.domain import similarity
from trademark_search.domain.spec import (
    BAND_LABELS,
    CONCLUSION_TEXT,
    LIVE_STATUSES,
    NICE_TITLES,
    STATUS_LABELS,
)

REQUIREMENTS: tuple[tuple[str, str, str], ...] = (
    ("Q1", "标识-音", "呼叫近似：拼音与音节序列"),
    ("Q2", "标识-形", "字形近似：字符构成与构图"),
    ("Q3", "标识-义", "含义近似：语义与翻译对应"),
    ("Q4", "商品-分类", "尼斯分类归类核对"),
    ("Q5", "商品-群组", "类似群组核对"),
    ("Q6", "在先权利", "申请日先后核对"),
    ("Q7", "法律状态", "引证商标法律状态核对"),
    ("Q8", "显著性", "在先商标知名度与显著性材料"),
    ("Q9", "实际混淆", "实际混淆、投诉或异议证据"),
    ("Q10", "商品语义", "商品语义关联说明（模型侧结论的一部分）"),
)

LEVEL_ORDER = ("低", "中", "高")


def nice_name(class_no: int) -> str:
    return NICE_TITLES.get(class_no, "未知类")


def _required_goods(candidate: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in candidate.get("goods") or [] if isinstance(item, dict)]


def _class_list(item: dict[str, Any]) -> list[int]:
    values: list[int] = []
    for raw in item.get("classes") or []:
        try:
            values.append(int(raw))
        except (TypeError, ValueError):
            continue
    return values


def _class_set(class_list: list[int], goods: list[dict[str, Any]]) -> list[int]:
    merged = set(class_list) | {int(item["class_no"]) for item in goods}
    return sorted(merged)


def _requirement_coverage(facts: dict[str, Any], candidates: list[dict[str, Any]]) -> list[dict]:
    query = facts.get("query") or {}
    has_pinyin = bool(query.get("pinyin")) and any(item.get("pinyin") for item in candidates)
    has_meaning = bool(query.get("meaning")) and any(item.get("meaning") for item in candidates)
    all_classes = bool(query.get("classes")) and all(item.get("classes") for item in candidates)
    has_group = bool(query.get("goods")) and all(
        any(goods.get("group") for goods in _required_goods(item)) for item in candidates
    )
    dates = bool(query.get("filing_date")) and all(item.get("filing_date") for item in candidates)
    status = all(item.get("status") and item.get("status") != "unknown" for item in candidates)
    reputation = bool((query.get("reputation") or {}).get("known"))
    confusion = bool(facts.get("confusion_evidence"))
    covered = {
        "Q1": has_pinyin,
        "Q2": bool(query.get("name")) and all(item.get("name") for item in candidates),
        "Q3": has_meaning,
        "Q4": all_classes,
        "Q5": has_group,
        "Q6": dates,
        "Q7": status,
        "Q8": reputation,
        "Q9": confusion,
        "Q10": False,
    }
    rows: list[dict[str, Any]] = []
    for req_id, group, name in REQUIREMENTS:
        rows.append(
            {
                "req_id": req_id,
                "group": group,
                "name": name,
                "covered": bool(covered.get(req_id, False)),
                "note": (
                    "已具备输入材料" if covered.get(req_id) else "输入未提供，需在结论中标注不确定"
                ),
            }
        )
    return rows


def _rules_for(
    candidate: dict[str, Any],
    order: str,
    relation: str,
    band: str,
    same_owner: bool,
) -> list[dict[str, str]]:
    rules: list[dict[str, str]] = []
    status = str(candidate.get("status") or "unknown")
    same_class = relation in ("同类同群", "同类异群")
    if order == "同日" and same_class:
        rules.append(
            {
                "rule_id": "R1",
                "text": "同日申请且商品同类：需协商或进入同日申请抽签程序",
            }
        )
    if band == "high" and same_class and status in LIVE_STATUSES:
        rules.append(
            {
                "rule_id": "R2",
                "text": "引证商标有效、商品同类且高度近似：直接申请驳回风险高",
            }
        )
    if status == "dead":
        rules.append(
            {
                "rule_id": "R3",
                "text": "引证商标已失效：仍须注意注销/撤销后一年内可能被引证",
            }
        )
    if relation == "关联类" and band in ("high", "medium"):
        rules.append(
            {
                "rule_id": "R4",
                "text": "跨类关联：需评估商品关联、消费对象与销售渠道重合",
            }
        )
    if same_owner:
        rules.append(
            {
                "rule_id": "R5",
                "text": "与在先商标同一申请人：可评估共存协议或转让路径",
            }
        )
    return rules


def _level_bounds(
    band: str,
    relation: str,
    status: str,
    rule_ids: set[str],
) -> tuple[str, str]:
    """模型可给的最低/最高混淆等级；由程序硬事实决定，模型不得越界。"""
    low, medium, high = LEVEL_ORDER
    minimum, maximum = low, high
    if status == "dead":
        maximum = medium if (relation in ("同类同群", "同类异群") and band == "high") else low
    if relation == "无关" and band != "high":
        maximum = low
    if "R1" in rule_ids or "R2" in rule_ids:
        minimum = high
    elif relation == "关联类" and band in ("high", "medium"):
        minimum = medium
    if LEVEL_ORDER.index(minimum) > LEVEL_ORDER.index(maximum):
        minimum = maximum
    return minimum, maximum


def analyze(case: dict[str, Any]) -> dict[str, Any]:
    """Build the full program hard-fact view for one case."""
    facts = case.get("facts") or {}
    query = facts.get("query") or {}
    applicant = str((facts.get("applicant") or {}).get("name") or "").strip()
    candidates_in = facts.get("candidates") or []

    query_goods = _required_goods(query)
    query_classes = _class_list(query)
    query_classes = _class_set(query_classes, query_goods)

    rows: list[dict[str, Any]] = []
    for index, candidate in enumerate(candidates_in, start=1):
        candidate_goods = _required_goods(candidate)
        candidate_classes = _class_list(candidate)
        sound = similarity.sound_similarity(query.get("pinyin"), candidate.get("pinyin"))
        form = similarity.form_similarity(
            str(query.get("name") or ""), str(candidate.get("name") or "")
        )
        meaning = similarity.meaning_similarity(query.get("meaning"), candidate.get("meaning"))
        composite = similarity.composite_score(sound, form, meaning)
        band = similarity.band_of(composite)
        relation = similarity.class_relation(query_goods, candidate_goods)
        order = similarity.date_order(query.get("filing_date"), candidate.get("filing_date"))
        owner = str(candidate.get("owner") or "").strip()
        same_owner = bool(
            applicant
            and owner
            and similarity.normalize_text(applicant) == similarity.normalize_text(owner)
        )
        rules = _rules_for(candidate, order, relation, band, same_owner)
        rule_ids = {item["rule_id"] for item in rules}
        status = str(candidate.get("status") or "unknown")
        minimum, maximum = _level_bounds(band, relation, status, rule_ids)
        rows.append(
            {
                "candidate_id": f"C-{index:02d}",
                "mark_id": str(candidate.get("mark_id") or f"TM-C{index:02d}"),
                "name": str(candidate.get("name") or ""),
                "pinyin": candidate.get("pinyin"),
                "meaning": candidate.get("meaning"),
                "mark_type": str(candidate.get("mark_type") or "文字"),
                "status": status,
                "status_label": STATUS_LABELS.get(status, "状态不明"),
                "owner": owner,
                "reg_no": candidate.get("reg_no"),
                "filing_date": candidate.get("filing_date"),
                "classes": _class_set(candidate_classes, candidate_goods),
                "class_titles": ", ".join(
                    f"第{item}类({nice_name(item)})"
                    for item in _class_set(candidate_classes, candidate_goods)
                ),
                "goods": [
                    {
                        "class_no": int(item["class_no"]),
                        "group": str(item.get("group") or ""),
                        "name": str(item.get("name") or ""),
                    }
                    for item in candidate_goods
                ],
                "scores": {
                    "sound": sound,
                    "form": form,
                    "meaning": meaning,
                    "composite": composite,
                },
                "band": band,
                "band_label": BAND_LABELS[band],
                "class_relation": relation,
                "date_order": order,
                "same_owner": same_owner,
                "rules": rules,
                "level_min": minimum,
                "level_max": maximum,
                "flagged": band != "none",
            }
        )

    flagged = [row for row in rows if row["flagged"]]
    blocking = []
    for row in flagged:
        rule_ids = {item["rule_id"] for item in row["rules"]}
        if {"R1", "R2"} & rule_ids:
            blocking.append(row)
    requirements = _requirement_coverage(facts, [row for row in rows])
    if flagged:
        requirements = [
            dict(row, covered=True, note="模型已对全部复核候选给出商品语义关联说明")
            if row["req_id"] == "Q10"
            else row
            for row in requirements
        ]
    top = max((row["scores"]["composite"] for row in rows), default=0.0)

    if blocking:
        conclusion_code = "high"
    elif flagged:
        conclusion_code = "medium"
    else:
        conclusion_code = "low"

    return {
        "case_id": case.get("case_id"),
        "title": case.get("title"),
        "context": case.get("context"),
        "synthetic": bool(facts.get("synthetic")),
        "applicant": applicant,
        "query": {
            "mark_id": str(query.get("mark_id") or "TM-Q"),
            "name": str(query.get("name") or ""),
            "pinyin": query.get("pinyin"),
            "meaning": query.get("meaning"),
            "mark_type": str(query.get("mark_type") or "文字"),
            "classes": query_classes,
            "class_titles": ", ".join(f"第{item}类({nice_name(item)})" for item in query_classes),
            "goods": query_goods,
            "filing_date": query.get("filing_date"),
            "reputation": query.get("reputation") or {"known": False},
        },
        "candidates": rows,
        "flagged": flagged,
        "requirements": requirements,
        "confusion_evidence": list(facts.get("confusion_evidence") or []),
        "metrics": {
            "candidates_total": len(rows),
            "flagged_total": len(flagged),
            "blocking_total": len(blocking),
            "high_band_total": sum(1 for row in rows if row["band"] == "high"),
            "top_composite": top,
            "requirements_total": len(requirements),
            "requirements_covered": sum(1 for row in requirements if row["covered"]),
        },
        "conclusion": {
            "code": conclusion_code,
            "text": CONCLUSION_TEXT[conclusion_code],
            "basis": [
                f"纳入检索候选 {len(rows)} 件，达到阈值 {len(flagged)} 件，"
                f"其中同类高近似（驳回风险）{len(blocking)} 件"
            ],
        },
    }


def candidate_index(hard: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["candidate_id"]: row for row in hard["candidates"]}


def summarize_query(hard: dict[str, Any]) -> str:
    query = hard["query"]
    classes = "、".join(f"{item}" for item in query["classes"]) or "未填"
    return f"{query['name']}（{query['mark_type']}，第 {classes} 类）"
