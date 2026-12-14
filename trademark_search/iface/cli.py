"""Typer command line for trademark_search."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from trademark_search import __version__
from trademark_search.domain.engine import (
    CaseValidationError,
    ModelCallError,
    ModelNotConfigured,
    ModelOutputError,
    build_draft,
    confirm_bundle,
    export_json,
    export_markdown,
    get_review,
    load_bundle,
    load_case,
    review_case,
    run_agent_review,
)

app = typer.Typer(help="商标近似：算法判近似 + 模型判混淆，双引擎")
console = Console()


def _fail(message: str, code: int) -> None:
    console.print(f"[red]{message}[/red]")
    raise typer.Exit(code)


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Validate a case, compute hard facts and write a model-pending draft."""
    try:
        case = load_case(input_path)
        draft = build_draft(case)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        _fail(f"输入无效：{exc}", 2)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = draft["hard_fact_summary"]
    console.print(f"[green]已写出草稿：{out}[/green]")
    console.print(
        f"候选 {summary['candidates_total']} 件，复核 {summary['flagged_total']} 件，"
        f"结论：{summary['conclusion']}"
    )


@app.command()
def review(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
    edits: Annotated[
        Path | None,
        typer.Option("--edits", dir_okay=False, help="建议改写文件（JSON：候选→新理由）"),
    ] = None,
) -> None:
    """Run the runtime model once, pass every gate, write the validated bundle."""
    try:
        case = load_case(input_path)
        edit_map = None
        if edits is not None:
            if not edits.exists():
                _fail(f"改写文件不存在：{edits}", 2)
            raw = json.loads(edits.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                _fail("改写文件必须是 JSON 对象", 2)
            edit_map = {str(key): str(value) for key, value in raw.items()}
        bundle = review_case(case, edits=edit_map)
    except CaseValidationError as exc:
        _fail(f"输入无效：{exc}", 2)
    except ModelNotConfigured as exc:
        _fail(f"未配置运行时模型：{exc}", 3)
    except ModelCallError as exc:
        _fail(f"模型调用失败：{exc}", 4)
    except ModelOutputError as exc:
        _fail(f"模型输出不合规：{exc}", 5)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(export_json(bundle), encoding="utf-8")
    console.print(f"[green]复核完成：{out}[/green]")
    console.print(f"结论：{bundle['conclusion']['text']}")
    count = len(bundle["model"]["recommendations"])
    console.print(f"复核编号：{bundle['review_id']}｜建议 {count} 条")


@app.command()
def agent(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Run the runtime agent: read-only tools first, then confusion judgement."""
    try:
        bundle = run_agent_review(load_case(input_path))
    except CaseValidationError as exc:
        _fail(f"输入无效：{exc}", 2)
    except ModelNotConfigured as exc:
        _fail(f"未配置运行时模型：{exc}", 3)
    except ModelCallError as exc:
        _fail(f"模型调用失败：{exc}", 4)
    except ModelOutputError as exc:
        _fail(f"模型输出不合规：{exc}", 5)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(export_json(bundle), encoding="utf-8")
    console.print(f"[green]复核完成：{out}[/green]")
    console.print(
        f"复核编号：{bundle['review_id']}｜步骤 {bundle['plan']['summary']['steps']}"
        f"｜工具 {bundle['plan']['summary']['tool_calls']}"
    )


@app.command()
def confirm(
    bundle: Annotated[Path, typer.Option("--bundle", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Verify the four digests and mark the bundle confirmed."""
    try:
        loaded = load_bundle(bundle)
        case = loaded.get("case")
        if not isinstance(case, dict):
            _fail("bundle 缺少原始 case，不能重建输入", 5)
        confirmed = confirm_bundle(case, loaded)
    except (CaseValidationError, ModelOutputError, OSError, json.JSONDecodeError) as exc:
        _fail(f"无法确认：{exc}", 5)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(export_json(confirmed), encoding="utf-8")
    console.print(f"[green]已确认：{out}[/green]（{confirmed['review_id']}）")


@app.command()
def show(review_id: Annotated[str, typer.Argument(help="复核编号")]) -> None:
    """Print a stored bundle summary."""
    bundle = get_review(review_id)
    if bundle is None:
        _fail(f"未找到复核：{review_id}", 5)
    console.print(f"case={bundle['case_id']} status={bundle['status']}")
    console.print(f"结论：{bundle['conclusion']['text']}")
    for note in bundle["model"]["confusion_notes"]:
        console.print(f"- {note['candidate_id']} 混淆={note['level']}")


@app.command("export")
def export_cmd(
    bundle: Annotated[Path, typer.Option("--bundle", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
    fmt: Annotated[str, typer.Option("--format", help="json 或 md")] = "md",
) -> None:
    """Export a bundle as JSON or Markdown."""
    try:
        loaded = load_bundle(bundle)
    except (CaseValidationError, OSError, json.JSONDecodeError) as exc:
        _fail(f"无法读取：{exc}", 2)
    if fmt not in ("json", "md"):
        _fail("--format 只能是 json 或 md", 2)
    text = export_json(loaded) if fmt == "json" else export_markdown(loaded)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    console.print(f"[green]已导出：{out}[/green]（{len(text)} 字符）")


@app.command()
def doctor() -> None:
    """Report package, sample and model configuration status."""
    sample = Path(__file__).resolve().parents[2] / "examples" / "trademark-search-case.json"
    console.print(f"package=trademark_search version={__version__}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'}")
    from trademark_search.domain.model import model_config

    console.print(f"model={'configured' if model_config() else 'unconfigured'}")
    if not sample.exists():
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
