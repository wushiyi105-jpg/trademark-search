"""FastAPI entry point for trademark_search."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates

from trademark_search import __version__
from trademark_search.domain.engine import (
    CaseValidationError,
    ModelCallError,
    ModelNotConfigured,
    ModelOutputError,
    apply_recommendation_edits,
    build_draft,
    confirm_bundle,
    export_markdown,
    get_review,
    review_case,
)
from trademark_search.domain.model import model_config
from trademark_search.domain.store import count_reviews

app = FastAPI(title="商标近似", version=__version__)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))
JSON_BODY = Body(...)

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "examples" / "trademark-search-case.json"


def _load_sample() -> dict[str, Any]:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "title": "商标近似",
            "difference": "算法判近似 + 模型判混淆，双引擎",
            "model_task": "对算法近似候选结合商品语义分析混淆依据",
            "artifact": "近似候选复核对照",
            "version": __version__,
        },
    )


@app.get("/api/sample")
def sample() -> dict[str, Any]:
    return _load_sample()


@app.get("/api/model-status")
def model_status() -> dict[str, Any]:
    config = model_config()
    return {"configured": config is not None, "model": (config or {}).get("model")}


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {"status": "ok", "version": __version__, "reviews": count_reviews()}


@app.post("/intake")
def intake_legacy(case: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    return intake(case)


@app.post("/api/intake")
def intake(case: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    try:
        return build_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/review")
def review(payload: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    case = payload.get("case", payload)
    edits = payload.get("edits") if isinstance(payload.get("edits"), dict) else None
    try:
        return review_case(case, edits=edits)
    except ModelNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except (CaseValidationError, ModelOutputError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/review/edit")
def review_edit(payload: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    bundle = payload.get("bundle")
    edits = payload.get("edits")
    if not isinstance(bundle, dict) or not isinstance(edits, dict):
        raise HTTPException(status_code=422, detail="bundle 与 edits 均为必需对象")
    try:
        return apply_recommendation_edits(bundle, {str(k): str(v) for k, v in edits.items()})
    except ModelOutputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/confirm")
def confirm(payload: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    bundle = payload.get("bundle", payload)
    if not isinstance(bundle, dict):
        raise HTTPException(status_code=422, detail="bundle 必须是对象")
    try:
        return confirm_bundle(bundle)
    except ModelOutputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/reviews/{review_id}")
def review_detail(review_id: str) -> dict[str, Any]:
    bundle = get_review(review_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"未找到复核：{review_id}")
    return bundle


@app.post("/export.md", response_class=PlainTextResponse)
def export_md(payload: dict[str, Any] = JSON_BODY) -> str:
    bundle = payload.get("bundle", payload)
    if not isinstance(bundle, dict):
        raise HTTPException(status_code=422, detail="bundle 必须是对象")
    try:
        return export_markdown(bundle)
    except (KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"bundle 结构不完整：{exc}") from exc


@app.post("/export.json")
def export_bundle_json(payload: dict[str, Any] = JSON_BODY) -> JSONResponse:
    bundle = payload.get("bundle", payload)
    if not isinstance(bundle, dict):
        raise HTTPException(status_code=422, detail="bundle 必须是对象")
    return JSONResponse(bundle)
