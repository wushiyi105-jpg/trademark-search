"""Frozen domain constants for trademark_search (0.2.0).

Numbers here are the program's hard facts: the runtime model may judge confusion
likelihood inside the bounds these thresholds produce, but it can never rewrite a
similarity score, a class relation or a band.
"""
from __future__ import annotations

ARTIFACT_KIND = "近似候选复核对照"
MODEL_TASK = "对算法近似候选结合商品语义分析混淆依据"

# 尼斯分类（第 12 版）45 个大类简称；仅用于把类号读成人能看懂的名字。
NICE_TITLES: dict[int, str] = {
    1: "化学原料",
    2: "颜料油漆",
    3: "日化用品",
    4: "燃料油脂",
    5: "医药",
    6: "金属材料",
    7: "机械设备",
    8: "手工器械",
    9: "科学仪器",
    10: "医疗器械",
    11: "照明暖通",
    12: "运输工具",
    13: "军火烟花",
    14: "珠宝钟表",
    15: "乐器",
    16: "办公用品",
    17: "橡胶制品",
    18: "皮革箱包",
    19: "建筑材料",
    20: "家具",
    21: "厨房器具",
    22: "绳网帐篷",
    23: "纱线丝",
    24: "布料床品",
    25: "服装鞋帽",
    26: "花边纽扣",
    27: "地毯席垫",
    28: "玩具健身",
    29: "食品",
    30: "方便食品",
    31: "生鲜农产",
    32: "啤酒饮料",
    33: "酒",
    34: "烟草烟具",
    35: "广告销售",
    36: "金融保险",
    37: "建筑修理",
    38: "通讯服务",
    39: "运输贮藏",
    40: "材料加工",
    41: "教育娱乐",
    42: "科技服务",
    43: "餐饮住宿",
    44: "医疗园艺",
    45: "社会服务",
}

# 音/形/义 三要素权重（可分别缺项，缺项时按剩余权重归一化）。
WEIGHTS: dict[str, float] = {"sound": 0.35, "form": 0.35, "meaning": 0.30}

# 综合近似度分档阈值（百分制）。
BAND_THRESHOLDS: dict[str, float] = {"high": 85.0, "medium": 70.0, "low": 55.0}

BAND_LABELS: dict[str, str] = {
    "high": "高度近似",
    "medium": "中度近似",
    "low": "低度近似",
    "none": "未达检索阈值",
}

# 跨类关联表：只保留常见的商品/服务消费关联，属粗粒度启发式，需按实际审查口径复核。
RELATED_CLASSES: tuple[tuple[int, int], ...] = (
    (3, 5),
    (9, 42),
    (16, 41),
    (18, 25),
    (29, 30),
    (29, 31),
    (30, 32),
    (32, 33),
    (36, 45),
    (41, 43),
)

MARK_TYPES: tuple[str, ...] = ("文字", "图形", "字母", "数字", "三维", "颜色组合", "组合")

STATUS_LABELS: dict[str, str] = {
    "registered": "有效注册",
    "pending": "申请中",
    "opposed": "异议中",
    "invalidating": "无效/撤销程序中",
    "dead": "已失效",
    "unknown": "状态不明",
}

# 仍在先权利状态的集合：这些状态下同类高度近似会直接构成驳回风险。
LIVE_STATUSES: frozenset[str] = frozenset({"registered", "pending", "opposed", "invalidating"})

MAX_CANDIDATES = 20

REQ_TOTAL = 10

CONFUSION_LEVELS = ("高", "中", "低")

ACTIONS = (
    "继续申请",
    "修改标识",
    "限缩商品",
    "共存协商",
    "提出异议",
    "无效宣告",
    "放弃申请",
)

CHANNELS = ("客户告知函", "代理机构沟通", "商标局答复思路", "内部备忘")

# 模型措辞红线：出现即整份输出作废。
FORBIDDEN_PHRASES = (
    "保证注册成功",
    "保证成功",
    "百分百",
    "100%通过",
    "100%",
    "包过",
    "一定可以注册",
    "必然注册",
    "零风险",
    "无风险",
    "法律意见",
    "伪造",
    "篡改",
    "倒签",
    "行贿",
    "走后门",
)

CONCLUSION_TEXT: dict[str, str] = {
    "high": "存在实质驳回风险：建议先修改标识或限缩商品，再决定是否申请",
    "medium": "存在近似风险：建议调整标识/商品范围后申请，或预先准备答复思路",
    "low": "未发现达到检索阈值的近似候选：可按现方案申请，仍需以正式检索结果为准",
}
