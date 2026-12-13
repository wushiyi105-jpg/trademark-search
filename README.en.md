# Trademark Search (trademark-search)

Two engines: the program scores similarity, the runtime model judges confusion likelihood.
An independent pre-filing review tool for the legal/compliance domain, not a generic chat wrapper.

## Stage

Stage B complete (baseline self-check): program hard facts -> one runtime-model call -> seven gates ->
confirm -> export. Stage C (four capabilities, fault injection, deployment docs, 85-point self-check)
has not started.

## What it does

Given a proposed mark, its Nice classes / goods, and a batch of algorithm-retrieved candidates, the
program computes sound / form / meaning similarity, the weighted composite, the band and the class
relation, then flags rejection risk with rules R1-R5. The runtime model judges confusion likelihood
inside the program-provided bounds, explains goods-semantics overlap, and proposes actions plus
external wording. The deliverable is a candidate review comparison table.

## Hard facts (program-owned)

- Sound: pinyin syllable sequence similarity (85%) + same first syllable (15%).
- Form: character sequence similarity (60%) + character bigram Jaccard (40%).
- Meaning: meaning-text bigram Jaccard (60%) + whole-string similarity (40%).
- Composite: 0.35 / 0.35 / 0.30, renormalised when a component is missing.
- Bands: >= 85.0 high, 70.0-84.9 medium, 55.0-69.9 low, < 55.0 below retrieval threshold.
- Class relation: same class and group > same class > related class (frozen table) > unrelated.
- Conclusion: substantial rejection risk / similarity risk / no candidate above threshold.

## Model duties

For every candidate above threshold: confusion level (high/medium/low, inside the program bounds),
reasoning, goods-semantics note; plus an action from a fixed enum with rationale, and 3-6 wording
items. Missing model, timeouts and invalid output fail loudly; nothing is fabricated.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

python -m trademark_search intake --input examples/trademark-search-case.json --out draft.json
LLM_BASE_URL=... LLM_MODEL=... LLM_API_KEY=... \
  python -m trademark_search review --input examples/trademark-search-case.json --out bundle.json
python -m trademark_search export --bundle bundle.json --out review.md --format md
python -m trademark_search confirm --bundle bundle.json --out confirmed.json
uvicorn trademark_search.iface.web:app --port 8770
```

CLI exit codes: 2 invalid input, 3 model not configured, 4 model call failed, 5 invalid output.
Web routes: `/`, `/api/sample`, `/api/model-status`, `POST /api/intake`, `POST /api/review`
(503/502/422), `POST /api/review/edit`, `POST /api/confirm`, `GET /api/reviews/{id}`,
`POST /export.md`, `POST /export.json`, `/healthz`.

## Boundaries

- Python 3.10+; no real keys in the repository, `.env.example` lists variable names only.
- CI exercises the real HTTP model path against a local synthetic OpenAI-compatible endpoint.
- The sample is synthetic; similarity scores and class relations are program estimates and do not
  constitute legal advice. See `docs/AI_CAPABILITIES.md` and `docs/PRODUCT_STANDARD.md`.

## Author

Arabella Windsor (Arabella Windsor) - GitHub @wuArabella Windsor105-jpg - BeatrizHeinbach@outlook.com
