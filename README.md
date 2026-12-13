# 商标近似

算法判近似 + 模型判混淆，双引擎。面向「法务/合规」场景的独立任务：申请前的商标近似检索复核，
不做通用聊天壳。

## 阶段

阶段 B 完成（基础自检）：程序算硬事实 → 运行时模型一次调用 → 七类门禁 → 确认 → 导出。
阶段 C 完成（v0.4.0）：运行时模型真实参与规划、判断、解释与生成；七个页面；
BYOK 模型设置；确认时重放工具观测并核对 SHA；故障注入与导出齐备。

## 它解决什么

输入一件拟申请标识、指定商品/服务和一批算法检索回来的候选（含尼斯分类与类似群），
程序逐件算出音/形/义相似度、综合分、分档与分类关系，并按规则标出驳回风险；
运行时模型在这些硬事实的区间内判断混淆可能性、写清商品语义重合的依据、给出应对建议与话术；
最终产出一张「近似候选复核对照」表，供申请人决定改标识、缩商品、共存还是照常申请。

## 硬事实（程序算定，模型不得改写）

- 音：拼音音节序列相似度（85%）+ 首音节同音（15%）。
- 形：字符序列相似度（60%）+ 字符二元组 Jaccard（40%）。
- 义：含义文本二元组 Jaccard（60%）+ 整串相似度（40%）；缺含义不计入。
- 综合：0.35 / 0.35 / 0.30 加权，缺项按剩余权重归一化。
- 分档：≥85.0 高度近似；70.0–84.9 中度；55.0–69.9 低度；<55.0 未达检索阈值。
- 分类关系：同类同群 > 同类异群 > 关联类（预置关联表）> 无关。
- 规则 R1–R5：同日申请、同类高近似且引证有效、引证已失效、跨类关联、同一申请人。
- 三态结论：存在实质驳回风险 / 存在近似风险 / 未发现达到阈值的候选。

## 模型做什么

对每个达到阈值的候选给出混淆可能性（高/中/低，必须落在程序给的区间）、判断依据、
商品语义关联说明；给出建议动作（继续申请/修改标识/限缩商品/共存协商/提出异议/无效宣告/放弃申请）
与理由；给出 3~6 条对外沟通话术。无模型、超时、非法输出都显式失败，不伪造结果。

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

python -m trademark_search intake --input examples/trademark-search-case.json --out draft.json
LLM_BASE_URL=... LLM_MODEL=... LLM_API_KEY=... \
  python -m trademark_search review --input examples/trademark-search-case.json --out bundle.json
python -m trademark_search export --bundle bundle.json --out review.md --format md
python -m trademark_search confirm --bundle bundle.json --out confirmed.json
uvicorn trademark_search.iface.web:app --port 8770
```

- CLI 六命令：`intake` / `review(--edits)` / `confirm` / `show` / `export` / `doctor`；
  退出码 2 输入无效、3 未配置模型、4 调用失败、5 输出不合规。
- Web：`/`、`/api/sample`、`/api/model-status`、`POST /api/intake`、`POST /api/review`（503/502/422）、
  `POST /api/review/edit`、`POST /api/confirm`、`GET /api/reviews/{id}`、`POST /export.md`、
  `POST /export.json`、`/healthz`；三步工作台：载入材料 → 生成复核对照 → 改写建议并确认导出。
- 存储：SQLite，`UNIQUE(case_id, input_sha256)` 保证同案同输入幂等；路径由 `TRADEMARK_SEARCH_DB` 指定。

## 输入样例

`examples/trademark-search-case.json` 为合成样例（6 件候选、第 43 类餐饮住宿），
只用于测试与演示；正式使用须替换为授权检索结果并标注来源版本。

## 目录

```text
trademark_search/
  domain/       spec 常量、similarity 算法、analysis 硬事实、facts 校验、model 门禁、engine、render、store
  iface/        Typer CLI / FastAPI Web
  templates/    三步工作台
examples/       合成输入
docs/           商用标准、AI 能力边界、构建状态
tests/          契约、算法、门禁与流程测试
```

## 开发边界

- Python 3.10+；依赖用途与运行/开发区分见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 仅列变量名。
- CI 用本地合成 OpenAI 兼容 HTTP 端点跑通真实模型路径，不调用真实 Key；真实模型效果另行记录。
- 商用标准全文见 `docs/PRODUCT_STANDARD.md`，能力边界见 `docs/AI_CAPABILITIES.md`。

## 作者

Arabella Windsor · GitHub @wuArabella Windsor105-jpg · BeatrizHeinbach@outlook.com
