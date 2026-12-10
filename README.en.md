# 商标近似

算法判近似+模型判混淆，双引擎. This repository is an independent task tool for the "法务/合规" domain, not a generic chat wrapper.

## Stage

Stage A: original repository skeleton. The runtime model path is not implemented yet. The CLI and Web entry points currently validate input, summarize deterministic facts, and emit a `model_pending` draft only. Stage B will add the real model call, confirmation, persistence, and export.

## Core model task

> 对算法近似候选结合商品语义分析混淆依据

Formal artifact: 近似候选复核对照

The model performs semantic judgement, evidence selection, attribution, routing, or generation. Amounts, ratios, thresholds, and eligibility are computed by code first and cannot be rewritten by the model. Missing model configuration, timeouts, invalid output, and unknown references keep an explicit failure state; they never fabricate success.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m trademark_search intake --input examples/trademark-search-case.json --out draft.json
uvicorn trademark_search.iface.web:app --reload
```

## Author

Xiaomi · GitHub @wushiyi105-jpg · 17612850106
