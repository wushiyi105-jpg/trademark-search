"""Deterministic 音/形/义 similarity and Nice-class relation (program hard facts)."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from trademark_search.domain.spec import BAND_THRESHOLDS, RELATED_CLASSES, WEIGHTS

_SYLLABLE_SPLIT = re.compile(r"[\s'\-·]+")
_WORD_SPLIT = re.compile(r"[^\w\u4e00-\u9fff]+")


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).strip().casefold()
    return re.sub(r"\s+", " ", text)


def syllables(pinyin: str) -> list[str]:
    """Split a pinyin string into syllables without guessing tones."""
    return [item for item in _SYLLABLE_SPLIT.split(normalize_text(pinyin)) if item]


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _char_bigrams(text: str) -> set[str]:
    chars = [item for item in normalize_text(text) if not item.isspace()]
    if len(chars) < 2:
        return set(chars)
    return {chars[index] + chars[index + 1] for index in range(len(chars) - 1)}


def sound_similarity(left: str | None, right: str | None) -> float | None:
    """音近似：成对音节序列相似度 + 首音节同音加权。缺拼音返回 None。"""
    if not left or not right:
        return None
    sa, sb = syllables(left), syllables(right)
    if not sa or not sb:
        return None
    base = SequenceMatcher(None, sa, sb).ratio()
    head = 1.0 if sa[0] == sb[0] else 0.0
    return round(100 * (0.85 * base + 0.15 * head), 1)


def form_similarity(left: str, right: str) -> float:
    """形近似：字符序列相似度与字符二元组 Jaccard 的加权。"""
    a, b = normalize_text(left), normalize_text(right)
    if not a or not b:
        return 0.0
    ratio = SequenceMatcher(None, list(a), list(b)).ratio()
    grams = _jaccard(_char_bigrams(a), _char_bigrams(b))
    return round(100 * (0.6 * ratio + 0.4 * grams), 1)


def meaning_similarity(left: str | None, right: str | None) -> float | None:
    """义近似：含义文本的二元组 Jaccard 与整串相似度加权。缺含义返回 None。"""
    if not left or not right:
        return None
    a, b = normalize_text(left), normalize_text(right)
    if not a or not b:
        return None
    grams = _jaccard(_char_bigrams(a), _char_bigrams(b))
    ratio = SequenceMatcher(None, a, b).ratio()
    return round(100 * (0.6 * grams + 0.4 * ratio), 1)


def composite_score(sound: float | None, form: float, meaning: float | None) -> float:
    """按可用分量归一化权重求综合近似度。"""
    parts = {"sound": sound, "form": form, "meaning": meaning}
    total_weight = 0.0
    total = 0.0
    for key, value in parts.items():
        if value is None:
            continue
        total_weight += WEIGHTS[key]
        total += WEIGHTS[key] * value
    if total_weight == 0:
        return 0.0
    return round(total / total_weight, 1)


def band_of(composite: float) -> str:
    if composite >= BAND_THRESHOLDS["high"]:
        return "high"
    if composite >= BAND_THRESHOLDS["medium"]:
        return "medium"
    if composite >= BAND_THRESHOLDS["low"]:
        return "low"
    return "none"


def _related(class_a: int, class_b: int) -> bool:
    if class_a == class_b:
        return True
    return any({class_a, class_b} == {left, right} for left, right in RELATED_CLASSES)


def class_relation(
    query_goods: list[dict[str, object]],
    candidate_goods: list[dict[str, object]],
) -> str:
    """尼斯分类关系：同类同群 > 同类异群 > 关联类 > 无关。"""
    if not query_goods or not candidate_goods:
        return "无关"
    query_pairs = {(int(item["class_no"]), str(item.get("group") or "")) for item in query_goods}
    candidate_pairs = {
        (int(item["class_no"]), str(item.get("group") or "")) for item in candidate_goods
    }
    if query_pairs & candidate_pairs:
        return "同类同群"
    query_classes = {item[0] for item in query_pairs}
    candidate_classes = {item[0] for item in candidate_pairs}
    if query_classes & candidate_classes:
        return "同类异群"
    if any(_related(a, b) for a in query_classes for b in candidate_classes):
        return "关联类"
    return "无关"


def date_order(query_date: str | None, candidate_date: str | None) -> str:
    """申请日先后：同日/在先/在后/未知。"""
    if not query_date or not candidate_date:
        return "未知"
    if query_date == candidate_date:
        return "同日"
    return "在先" if candidate_date < query_date else "在后"


def class_titles(classes: list[int]) -> str:
    from trademark_search.domain.spec import NICE_TITLES

    return "、".join(f"第{item}类（{NICE_TITLES.get(item, '未知')}）" for item in classes)
