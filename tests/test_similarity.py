"""Similarity engine and program hard-fact tests."""
from __future__ import annotations

from typing import Any

from trademark_search.domain import similarity
from trademark_search.domain.analysis import analyze
from trademark_search.domain.facts import build_draft
from trademark_search.domain.spec import BAND_LABELS, NICE_TITLES


def test_identical_mark_is_full_score() -> None:
    assert similarity.form_similarity("云栖小筑", "云栖小筑") == 100.0
    assert similarity.sound_similarity("yun qi xiao zhu", "yun qi xiao zhu") == 100.0
    assert similarity.meaning_similarity("安静的小屋", "安静的小屋") == 100.0


def test_missing_pinyin_or_meaning_returns_none() -> None:
    assert similarity.sound_similarity(None, "yun qi") is None
    assert similarity.meaning_similarity("", "安静") is None
    assert similarity.composite_score(None, 60.0, 80.0) == round((0.35 * 60 + 0.30 * 80) / 0.65, 1)


def test_band_thresholds_are_frozen() -> None:
    assert BAND_LABELS[similarity.band_of(85.0)] == "高度近似"
    assert BAND_LABELS[similarity.band_of(70.0)] == "中度近似"
    assert BAND_LABELS[similarity.band_of(55.0)] == "低度近似"
    assert BAND_LABELS[similarity.band_of(54.9)] == "未达检索阈值"
    assert NICE_TITLES[43] == "餐饮住宿"


def test_class_relation_levels() -> None:
    query = [{"class_no": 43, "group": "4301", "name": "餐馆"}]
    same_group = [{"class_no": 43, "group": "4301", "name": "咖啡馆"}]
    same_class = [{"class_no": 43, "group": "4302", "name": "旅游房屋出租"}]
    related = [{"class_no": 42, "group": "4220", "name": "计算机软件设计"}]
    unrelated = [{"class_no": 25, "group": "2501", "name": "服装"}]
    assert similarity.class_relation(query, same_group) == "同类同群"
    assert similarity.class_relation(query, same_class) == "同类异群"
    query_software = [{"class_no": 9, "group": "0901", "name": "计算机软件"}]
    assert similarity.class_relation(query_software, related) == "关联类"
    assert similarity.class_relation(query, unrelated) == "无关"


def test_date_order() -> None:
    assert similarity.date_order("2026-11-20", "2019-05-08") == "在先"
    assert similarity.date_order("2026-11-20", "2026-11-20") == "同日"
    assert similarity.date_order("2026-11-20", "2026-12-01") == "在后"
    assert similarity.date_order(None, "2026-12-01") == "未知"


def test_sample_hard_facts(sample_case: dict[str, Any]) -> None:
    hard = analyze(sample_case)
    metrics = hard["metrics"]
    assert metrics["candidates_total"] == 6
    assert metrics["flagged_total"] == 5
    assert metrics["blocking_total"] == 1
    assert metrics["top_composite"] == 87.8
    assert hard["conclusion"]["code"] == "high"
    index = {row["candidate_id"]: row for row in hard["candidates"]}
    assert index["C-01"]["band"] == "high"
    assert index["C-01"]["level_min"] == "高"
    assert index["C-01"]["class_relation"] == "同类同群"
    assert index["C-05"]["status"] == "dead"
    assert index["C-05"]["level_max"] == "低"
    assert index["C-06"]["flagged"] is False
    assert index["C-04"]["class_relation"] == "同类异群"


def test_draft_carries_digests(sample_case: dict[str, Any]) -> None:
    draft = build_draft(sample_case)
    assert draft["status"] == "model_pending"
    assert len(draft["input_sha256"]) == 64
    assert len(draft["hard_facts_sha256"]) == 64
    assert draft["hard_fact_summary"]["flagged_total"] == 5


def test_analyze_marks_model_side_requirement(sample_case: dict[str, Any]) -> None:
    hard = analyze(sample_case)
    requirement = {row["req_id"]: row for row in hard["requirements"]}
    assert requirement["Q10"]["covered"] is True
    assert requirement["Q1"]["covered"] is True
    assert hard["metrics"]["requirements_covered"] == 10
