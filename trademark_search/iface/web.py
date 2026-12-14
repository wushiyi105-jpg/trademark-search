"""FastAPI entry point for trademark_search."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from trademark_search import __version__
from trademark_search.domain.ai_settings import (
    clear_key,
    probe_saved,
    save_settings,
    settings_view,
)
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
    run_agent_review,
)
from trademark_search.domain.model import model_config
from trademark_search.domain.store import count_reviews

app = FastAPI(title="商标近似", version=__version__)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))
app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parents[1] / "static")),
    name="static",
)
JSON_BODY = Body(...)

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "examples" / "trademark-search-case.json"


def _load_sample() -> dict[str, Any]:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="landing.html",
        context={"title": "商标近似", "version": __version__},
    )


@app.get("/app", response_class=HTMLResponse)
def workbench(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="app_home.html",
        context={"title": "工作台", "version": __version__},
    )


@app.get("/records", response_class=HTMLResponse)
def records(request: Request) -> HTMLResponse:
    from trademark_search.domain.store import list_reviews

    items = list_reviews(50)
    return templates.TemplateResponse(
        request=request,
        name="records.html",
        context={"title": "复核库", "version": __version__, "items": items, "total": len(items)},
    )


@app.get("/records/{review_id}", response_class=HTMLResponse)
def record_page(request: Request, review_id: str) -> HTMLResponse:
    bundle = get_review(review_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"未找到复核：{review_id}")
    return templates.TemplateResponse(
        request=request,
        name="record_detail.html",
        context={"title": review_id, "version": __version__, "bundle": bundle},
    )


@app.get("/assistant", response_class=HTMLResponse)
def assistant(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="assistant.html",
        context={"title": "模型对照", "version": __version__},
    )


@app.get("/settings/ai", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="settings_ai.html",
        context={"title": "模型设置", "version": __version__},
    )


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="help.html",
        context={"title": "帮助", "version": __version__},
    )


@app.get("/api/agent/status")
def agent_status() -> dict[str, Any]:
    config = model_config()
    return {"configured": config is not None, "model": (config or {}).get("model")}


@app.post("/api/agent")
def agent(payload: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    case = payload.get("case") or _load_sample()
    try:
        return run_agent_review(case)
    except ModelNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except (CaseValidationError, ModelOutputError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/settings")
def settings_get() -> dict[str, Any]:
    return settings_view()


@app.post("/api/settings")
def settings_post(payload: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    try:
        return save_settings(
            str(payload.get("base_url", "")).strip(),
            str(payload.get("model", "")).strip(),
            payload.get("api_key"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/settings/ai/data")
def settings_alias() -> dict[str, Any]:
    return settings_view()


@app.post("/settings/ai")
def settings_alias_post(payload: dict[str, Any] = JSON_BODY) -> dict[str, Any]:
    return settings_post(payload)


@app.post("/settings/ai/probe")
def settings_probe() -> dict[str, Any]:
    try:
        return probe_saved()
    except ModelNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.delete("/settings/ai/key")
def settings_clear() -> dict[str, Any]:
    return clear_key()


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    from trademark_search.domain.store import list_reviews

    items = list_reviews(50)
    return {
        "total": len(items),
        "blocking": sum(int(i["hard_fact_summary"]["blocking_total"]) for i in items),
        "flagged": sum(int(i["hard_fact_summary"]["flagged_total"]) for i in items),
    }


@app.get("/api/reviews")
def reviews_list() -> list[dict[str, Any]]:
    from trademark_search.domain.store import list_reviews

    return list_reviews(50)


@app.get("/api/reviews/{review_id}/export.md", response_class=PlainTextResponse)
def record_md(review_id: str) -> str:
    bundle = get_review(review_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"未找到复核：{review_id}")
    return export_markdown(bundle)


@app.get("/api/reviews/{review_id}/export.json")
def record_json(review_id: str) -> JSONResponse:
    bundle = get_review(review_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"未找到复核：{review_id}")
    return JSONResponse(bundle)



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
    case = payload.get("case")
    bundle = payload.get("bundle") or payload
    if not isinstance(case, dict) or not isinstance(bundle, dict):
        raise HTTPException(status_code=422, detail="需要 case 与 bundle 对象")
    try:
        edits = payload.get("edits") if isinstance(payload.get("edits"), dict) else {}
        if bundle.get("status") in {"reviewed", "review_ready", "validated"} and edits:
            bundle = apply_recommendation_edits(bundle, {str(k): str(v) for k, v in edits.items()})
        return confirm_bundle(case, bundle)
    except (ModelOutputError, CaseValidationError) as exc:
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
