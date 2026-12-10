"""Markdown export: ten sections, the comparison table is section 5."""
from __future__ import annotations

from typing import Any


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def _level_of(notes: dict[str, dict[str, str]], candidate_id: str) -> str:
    note = notes.get(candidate_id)
    return note["level"] if note else "未复核"

def _table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(cell.replace("|", "/") for cell in row) + " |")
    return "\n".join(lines)


def render_markdown(bundle: dict[str, Any]) -> str:
    hard = bundle["hard_facts"]
    model = bundle["model"]
    query = hard["query"]
    metrics = hard["metrics"]
    notes = {item["candidate_id"]: item for item in model["confusion_notes"]}
    recs = {item["candidate_id"]: item for item in model["recommendations"]}

    out: list[str] = []
    out.append(f"# 近似候选复核对照 · {bundle['title']}")
    out.append("")
    out.append(f"- 案件编号：`{bundle['case_id']}`")
    out.append(f"- 复核编号：`{bundle['review_id']}`（状态：{bundle['status']}）")
    out.append(f"- 生成时间：{bundle['created_at']}")
    out.append(f"- 产物类型：{bundle['artifact_kind']}｜模型任务：{bundle['model_task']}")
    out.append("")

    out.append("## 一、案件概览")
    out.append("")
    out.append(f"- 申请人：{hard['applicant'] or '未填写'}")
    out.append(
        f"- 申请标识：**{query['name']}**（{query['mark_type']}，拼音 {_fmt(query['pinyin'])}，"
        f"含义 {_fmt(query['meaning'])}）"
    )
    out.append(f"- 指定商品/服务：{query['class_titles'] or '未填写'}")
    out.append(f"- 申请日：{_fmt(query['filing_date'])}")
    out.append(
        f"- 检索候选：{metrics['candidates_total']} 件；"
        f"达到阈值：{metrics['flagged_total']} 件"
    )
    out.append(f"- 程序结论：**{hard['conclusion']['text']}**")
    out.append("")

    out.append("## 二、程序算定的硬事实口径")
    out.append("")
    out.append("- 音近似：拼音成对音节序列相似度（85%）+ 首音节同音（15%）。")
    out.append("- 形近似：字符序列相似度（60%）+ 字符二元组 Jaccard（40%）。")
    out.append("- 义近似：含义文本二元组 Jaccard（60%）+ 整串相似度（40%）；缺含义不计入。")
    out.append("- 综合近似：三要素按 0.35/0.35/0.30 加权，缺项按剩余权重归一化。")
    out.append(
        "- 分档：≥85.0 高度近似；70.0–84.9 中度近似；"
        "55.0–69.9 低度近似；<55.0 未达检索阈值。"
    )
    out.append("- 分类关系：同类同群 > 同类异群 > 关联类（预置关联表）> 无关。")
    out.append("- 上述分数、分档与分类关系由程序算定，模型不得改写。")
    out.append("")

    out.append("## 三、检索结果总览")
    out.append("")
    out.append(
        _table(
            ["指标", "值"],
            [
                ["候选总数", str(metrics["candidates_total"])],
                ["达到检索阈值", str(metrics["flagged_total"])],
                ["同类高近似（驳回风险）", str(metrics["blocking_total"])],
                ["最高综合近似度", _fmt(metrics["top_composite"])],
                [
                    "要件已覆盖",
                    f"{metrics['requirements_covered']}/{metrics['requirements_total']}",
                ],
                ["申请类别", query["class_titles"] or "未填写"],
            ],
        )
    )
    out.append("")

    out.append("## 四、审查要件覆盖")
    out.append("")
    out.append(
        _table(
            ["要件", "分组", "内容", "覆盖", "说明"],
            [
                [
                    row["req_id"],
                    row["group"],
                    row["name"],
                    "已具备" if row["covered"] else "缺失",
                    row["note"],
                ]
                for row in hard["requirements"]
            ],
        )
    )
    out.append("")

    out.append("## 五、近似候选复核对照")
    out.append("")
    out.append(
        _table(
            ["候选", "标识", "状态", "音", "形", "义", "综合", "分档", "分类关系", "混淆", "建议"],
            [
                [
                    row["candidate_id"],
                    row["name"],
                    row["status_label"],
                    _fmt(row["scores"]["sound"]),
                    _fmt(row["scores"]["form"]),
                    _fmt(row["scores"]["meaning"]),
                    _fmt(row["scores"]["composite"]),
                    row["band_label"],
                    row["class_relation"],
                    _level_of(notes, row["candidate_id"]),
                    recs[row["candidate_id"]]["action"] if row["candidate_id"] in recs else "—",
                ]
                for row in hard["candidates"]
            ],
        )
    )
    out.append("")
    out.append("程序规则命中的候选：")
    out.append("")
    hit = [row for row in hard["candidates"] if row["rules"]]
    if hit:
        for row in hit:
            for rule in row["rules"]:
                out.append(
                    f"- {row['candidate_id']}（{row['name']}）"
                    f"{rule['rule_id']}：{rule['text']}"
                )
    else:
        out.append("- 无")
    out.append("")

    out.append("## 六、混淆可能性判断与依据")
    out.append("")
    out.append(f"模型摘要：{model['summary']}")
    out.append("")
    for note in model["confusion_notes"]:
        row = next(
            item for item in hard["candidates"]
            if item["candidate_id"] == note["candidate_id"]
        )
        out.append(f"### {note['candidate_id']} · {row['name']}（混淆可能性：{note['level']}）")
        out.append("")
        out.append(f"- 程序分档：{row['band_label']}（综合 {_fmt(row['scores']['composite'])}）")
        out.append(f"- 分类关系：{row['class_relation']}；引证状态：{row['status_label']}")
        out.append(f"- 判断依据：{note['basis']}")
        out.append(f"- 商品语义：{note['goods_analysis']}")
        out.append("")

    out.append("## 七、应对建议")
    out.append("")
    out.append(
        _table(
            ["候选", "标识", "混淆", "建议动作", "理由"],
            [
                [
                    item["candidate_id"],
                    item["name"],
                    item["level"],
                    item["action"],
                    item["rationale"] + ("（已改写）" if item.get("edited") else ""),
                ]
                for item in model["recommendations"]
            ],
        )
    )
    out.append("")

    out.append("## 八、对外沟通话术")
    out.append("")
    for wording in model["wordings"]:
        out.append(f"- **{wording['channel']}**：{wording['text']}")
    out.append("")

    out.append("## 九、门禁与确认")
    out.append("")
    out.append(
        _table(
            ["项", "值"],
            [
                ["输入摘要", bundle["input_sha256"]],
                ["硬事实摘要", bundle["hard_facts_sha256"]],
                ["模型输出摘要", bundle["model_output_sha256"]],
                ["确认版摘要", bundle["final_output_sha256"]],
                ["模型请求次数", str(model.get("http_requests", 1))],
                ["改写次数", str(bundle["edit_count"])],
            ],
        )
    )
    out.append("")
    out.append(
        "门禁：键集、批注与复核候选一一对应、混淆等级落在程序区间、商品语义必须引用商品名、"
        "建议动作枚举与冲突规则、数字回溯硬事实、禁止表述拦截。"
    )
    out.append("")

    out.append("## 十、边界")
    out.append("")
    out.append(
        "- 样例为合成数据，人名、标识、注册号均虚构；"
        "正式使用须替换为授权检索结果并标注来源版本。"
    )
    out.append(
        "- 相似度与分类关系是程序按当前口径的推定，最终以商标局审查结论为准；"
        "本产物不构成法律意见。"
    )
    out.append("- 关联类表为粗粒度启发式，跨类近似须按实际商品关联与消费对象另行复核。")
    out.append("")
    return "\n".join(out)
