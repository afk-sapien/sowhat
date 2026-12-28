"""Command-line interface for sowhat."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from sowhat.annotate import apply_annotations, prepare_annotate_json
from sowhat.audit import audit_markdown
from sowhat.brief import generate_brief, load_last_report, save_last_report
from sowhat.checks import _filter_findings, apply_waivers, run_deterministic_checks
from sowhat.diff import diff_projects, format_diff
from sowhat.faults import all_faults, get_fault
from sowhat.graph_export import export_argdown, export_dot, export_mermaid
from sowhat.importer import import_markdown_to_dir
from sowhat.judge.cache import DEFAULT_CACHE_PATH, JudgeCache
from sowhat.judge.client import create_client, detect_available_cli_providers
from sowhat.judge.passes import run_judge
from sowhat.judge.protocol import (
    JudgeTaskBundle,
    apply_judge_verdicts,
    parse_verdicts,
    prepare_judge_tasks,
)
from sowhat.load import load_project, write_json_schemas
from sowhat.mcp_server import serve_stdio
from sowhat.model import Project, export_json_schemas
from sowhat.outline import OutlineLevel, render_outline
from sowhat.render.latex import render_latex
from sowhat.render.markdown import render_markdown
from sowhat.render.typst import render_typst
from sowhat.report import Report
from sowhat.scaffold import init_project
from sowhat.status import inspect_status, record_verification

app = typer.Typer(
    name="sowhat",
    help="Structured prose with checkable intent.",
    no_args_is_help=True,
)
judge_app = typer.Typer(
    name="judge",
    help="Zero-API-key prepare/apply judge workflow for subagents.",
    no_args_is_help=True,
)
annotate_app = typer.Typer(
    name="annotate",
    help="Zero-API-key prepare/apply metadata annotation for imported Markdown.",
    no_args_is_help=True,
)
app.add_typer(judge_app, name="judge")
app.add_typer(annotate_app, name="annotate")


def _parse_csv(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    items = [item.strip() for item in raw.split(",") if item.strip()]
    return items or None


def _bundle_path(root_dir: Path) -> Path:
    return root_dir / ".sowhat" / "judge_bundle.json"


def _merge_reports(det_report: Report, judge_report: Report, project: Project) -> Report:
    findings = [*det_report.findings, *judge_report.findings]
    merged = apply_waivers(Report(findings=findings), project.waivers)
    merged.unchecked = judge_report.unchecked
    return merged


def _print_report(report: Report, fmt: str) -> None:
    """Print a report. Exit with 1 if it has errors or some judge tasks were not checked."""
    typer.echo(report.to_json() if fmt == "json" else report.to_text())
    if report.has_errors or report.unchecked:
        raise typer.Exit(code=1)


@app.command()
def init(
    target_dir: Annotated[
        Path, typer.Argument(help="Directory to scaffold the project in.")
    ] = Path("."),
    schema_name: Annotated[
        str, typer.Option("--schema", help="Document schema name (e.g. joss-paper, or none).")
    ] = "joss-paper",
    title: Annotated[str | None, typer.Option("--title", help="Document title.")] = None,
    audience: Annotated[str | None, typer.Option("--audience", help="Target audience.")] = None,
    takeaway: Annotated[str | None, typer.Option("--takeaway", help="Core takeaway.")] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite existing project files.")
    ] = False,
) -> None:
    """Scaffold a new sowhat document with planned section skeletons."""
    try:
        created = init_project(
            target_dir,
            schema_name=schema_name,
            title=title,
            audience=audience,
            takeaway=takeaway,
            force=force,
        )
    except FileExistsError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Initialized sowhat project in {created}")


@app.command("import")
def import_cmd(
    markdown_path: Annotated[Path, typer.Argument(help="Existing Markdown file to import.")],
    out: Annotated[
        Path, typer.Option("--out", "-o", help="Output directory for sowhat YAML files.")
    ] = Path("imported-paper"),
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite existing project files.")
    ] = False,
) -> None:
    """Split existing Markdown prose into sowhat YAML nodes."""
    try:
        created = import_markdown_to_dir(markdown_path, out, force=force)
    except FileExistsError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Imported {markdown_path} into {created}")


@app.command()
def audit(
    markdown_path: Annotated[Path, typer.Argument(help="Plain Markdown file to audit.")],
    schema_name: Annotated[
        str | None, typer.Option("--schema", help="Optional schema (e.g. joss-paper).")
    ] = None,
    fmt: Annotated[
        str, typer.Option("--format", "-f", help="Output format: text or json.")
    ] = "text",
) -> None:
    """Run prose, budget, repetition, and style checks directly on a Markdown file."""
    result = audit_markdown(markdown_path, schema_name=schema_name)
    if fmt == "json":
        typer.echo(result.report.to_json())
    else:
        typer.echo(result.format_text())
    if result.report.has_errors:
        raise typer.Exit(code=1)


@annotate_app.command("prepare")
def annotate_prepare(
    path: Annotated[Path, typer.Argument(help="Imported project directory or doc.yaml.")] = Path(
        "."
    ),
    all_nodes: Annotated[
        bool, typer.Option("--all", help="Include already-annotated nodes, not just TODO ones.")
    ] = False,
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Write annotation task JSON to file.")
    ] = None,
) -> None:
    """Emit annotation tasks so a subagent can infer claims, adds, and links."""
    project = load_project(path)
    payload = prepare_annotate_json(project, only_todo=not all_nodes)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload + "\n", encoding="utf-8")
    else:
        typer.echo(payload)


@annotate_app.command("apply")
def annotate_apply(
    annotations_file: Annotated[
        Path, typer.Option("--in", "-i", help="JSON file of annotations returned by subagent.")
    ],
    path: Annotated[Path, typer.Argument(help="Imported project directory or doc.yaml.")] = Path(
        "."
    ),
) -> None:
    """Patch inferred claims, adds, and links into project YAML files."""
    project = load_project(path)
    data = json.loads(annotations_file.read_text(encoding="utf-8"))
    count = apply_annotations(project, data)
    typer.echo(f"Applied annotations to {count} node(s). Review with `sowhat outline {path}`.")


@app.command()
def outline(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
    level: Annotated[
        str,
        typer.Option("--level", "-l", help="Detail level: section, paragraph, or sentence."),
    ] = "sentence",
) -> None:
    """Print claims and links only (human review view)."""
    if level not in ("section", "paragraph", "sentence"):
        typer.echo(f"Invalid level {level!r}: choose section, paragraph, or sentence.", err=True)
        raise typer.Exit(code=2)
    project = load_project(path)
    out_level: OutlineLevel = level  # type: ignore[assignment]
    typer.echo(render_outline(project.document, level=out_level), nl=False)


@app.command()
def check(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
    judge: Annotated[
        bool, typer.Option("--judge", help="Run LLM judge passes via local CLI or endpoint.")
    ] = False,
    provider: Annotated[
        str | None,
        typer.Option(
            "--provider",
            help="Judge provider: claude, codex, gemini, ollama, openai. Auto-detects CLI if omitted.",
        ),
    ] = None,
    model: Annotated[str | None, typer.Option("--model", help="Optional model override.")] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="OpenAI-compatible base URL (e.g. Ollama).")
    ] = None,
    passes: Annotated[
        str | None, typer.Option("--passes", help="Comma-separated judge passes (e.g. J1,J3,J4).")
    ] = None,
    agree: Annotated[
        int, typer.Option("--agree", min=1, help="Require findings to repeat across N judge runs.")
    ] = 1,
    level: Annotated[
        str | None, typer.Option("--level", "-l", help="Filter fault levels (e.g. S,L,P,X,D,F,Y).")
    ] = None,
    only: Annotated[
        str | None, typer.Option("--only", help="Filter specific fault codes (e.g. S02,L05,F01).")
    ] = None,
    external: Annotated[
        bool, typer.Option("--external", help="Also run external adapters (Vale, slop-guard).")
    ] = False,
    fmt: Annotated[
        str, typer.Option("--format", "-f", help="Output format: text or json.")
    ] = "text",
) -> None:
    """Run deterministic checks (and optional judge passes) and report faults."""
    if fmt not in ("text", "json"):
        typer.echo(f"Invalid format {fmt!r}: choose text or json.", err=True)
        raise typer.Exit(code=2)

    project = load_project(path)
    level_set = set(_parse_csv(level) or []) or None
    only_set = set(_parse_csv(only) or []) or None

    report = run_deterministic_checks(project, run_external=external)

    if judge:
        chosen_provider = provider
        if chosen_provider is None:
            available = detect_available_cli_providers()
            if not available:
                typer.echo(
                    "No local subscription CLI (claude, codex, gemini) detected. "
                    "Pass --provider ollama/openai, or use `sowhat judge prepare` with a subagent.",
                    err=True,
                )
                raise typer.Exit(code=2)
            chosen_provider = available[0]

        client = create_client(chosen_provider, model=model, base_url=base_url)
        cache_path = (
            (project.root_dir / DEFAULT_CACHE_PATH)
            if project.root_dir is not None
            else DEFAULT_CACHE_PATH
        )
        judge_report = run_judge(
            project,
            client,
            passes=_parse_csv(passes),
            cache_path=cache_path,
            agree=agree,
        )
        report = _merge_reports(report, judge_report, project)

    # `sowhat brief` reads the saved report, so save every finding and filter only the output.
    if project.root_dir is not None:
        save_last_report(project.root_dir, report)

    shown = _filter_findings(report.findings, levels=level_set, only=only_set)
    _print_report(Report(findings=shown, unchecked=report.unchecked), fmt)


@judge_app.command("prepare")
def judge_prepare(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
    passes: Annotated[
        str | None, typer.Option("--passes", help="Comma-separated passes (default: J1-J11).")
    ] = None,
    model: Annotated[
        str, typer.Option("--model", help="Cache namespace label for the judge subagent.")
    ] = "subagent",
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Write blind task JSON to file.")
    ] = None,
) -> None:
    """Emit blind judge task packets for a fresh subagent (zero API keys)."""
    project = load_project(path)
    root = project.root_dir or Path(".")
    cache = JudgeCache(root / DEFAULT_CACHE_PATH)
    bundle = prepare_judge_tasks(
        project,
        passes=_parse_csv(passes),
        model=model,
        cache=cache,
    )

    # Persist full bundle (including declared_context for J1 comparator) privately under .sowhat/
    bp = _bundle_path(root)
    bp.parent.mkdir(parents=True, exist_ok=True)
    bp.write_text(bundle.model_dump_json(indent=2) + "\n", encoding="utf-8")

    # Emit ONLY blind payloads (no declared_context!) to stdout / --out
    blind_json = bundle.to_blind_json()
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(blind_json + "\n", encoding="utf-8")
    else:
        typer.echo(blind_json)


@judge_app.command("apply")
def judge_apply(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
    verdicts_file: Annotated[
        Path, typer.Option("--verdicts", "-v", help="JSON file of JudgeVerdict list from subagent.")
    ] = Path("verdicts.json"),
    agree: Annotated[
        int, typer.Option("--agree", min=1, help="Consensus threshold across repeated runs.")
    ] = 1,
    fmt: Annotated[
        str, typer.Option("--format", "-f", help="Output format: text or json.")
    ] = "text",
) -> None:
    """Apply subagent verdicts, run blind J1 comparison, merge deterministic checks, and save report."""
    project = load_project(path)
    root = project.root_dir or Path(".")
    bp = _bundle_path(root)
    if not bp.exists():
        typer.echo(f"No prepared judge bundle at {bp}. Run `sowhat judge prepare` first.", err=True)
        raise typer.Exit(code=2)

    bundle = JudgeTaskBundle.model_validate_json(bp.read_text(encoding="utf-8"))
    verdicts, failures = parse_verdicts(
        bundle, json.loads(verdicts_file.read_text(encoding="utf-8"))
    )

    cache = JudgeCache(root / DEFAULT_CACHE_PATH)
    judge_report = apply_judge_verdicts(
        project, bundle, verdicts, cache=cache, agree_min=agree, failures=failures
    )
    merged = _merge_reports(run_deterministic_checks(project), judge_report, project)
    save_last_report(root, merged)
    _print_report(merged, fmt)


@app.command()
def render(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
    to: Annotated[str, typer.Option("--to", help="Target format: md, typst, or latex.")] = "md",
    sembr: Annotated[
        bool, typer.Option("--sembr", help="Emit one sentence per line (md).")
    ] = False,
    include_planned: Annotated[
        bool,
        typer.Option("--include-planned", help="Include placeholders for planned nodes."),
    ] = False,
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Write rendered text to file.")
    ] = None,
    sourcemap: Annotated[
        Path | None,
        typer.Option("--sourcemap", help="Write JSON source map to file."),
    ] = None,
) -> None:
    """Render a sowhat document into Markdown, Typst, or LaTeX."""
    project = load_project(path)
    target = to.strip().lower()
    if target in ("md", "markdown"):
        result = render_markdown(project.document, sembr=sembr, include_planned=include_planned)
    elif target in ("typst", "typ"):
        result = render_typst(project.document, include_planned=include_planned)
    elif target in ("latex", "tex"):
        result = render_latex(project.document, include_planned=include_planned)
    else:
        typer.echo(f"Unknown format {to!r}: choose md, typst, or latex.", err=True)
        raise typer.Exit(code=2)

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(result.text, encoding="utf-8")
    else:
        typer.echo(result.text, nl=False)
    if sourcemap is not None:
        result.sourcemap.write(sourcemap)


@app.command()
def graph(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
    to: Annotated[
        str, typer.Option("--to", help="Graph format: mermaid, dot, or argdown.")
    ] = "mermaid",
    level: Annotated[
        str, typer.Option("--level", "-l", help="Node level: section, paragraph, or sentence.")
    ] = "sentence",
) -> None:
    """Export the rhetorical link graph or argument map."""
    project = load_project(path)
    target = to.strip().lower()
    if target == "mermaid":
        typer.echo(export_mermaid(project.document, level=level), nl=False)
    elif target == "dot":
        typer.echo(export_dot(project.document, level=level), nl=False)
    elif target == "argdown":
        typer.echo(export_argdown(project.document), nl=False)
    else:
        typer.echo(f"Unknown graph format {to!r}: choose mermaid, dot, or argdown.", err=True)
        raise typer.Exit(code=2)


@app.command()
def brief(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
) -> None:
    """Turn the last check report into prioritized revision instructions for an agent."""
    project = load_project(path)
    root = project.root_dir or Path(".")
    try:
        report = load_last_report(root)
    except FileNotFoundError:
        report = run_deterministic_checks(project)
    if report.unchecked:
        typer.echo(f"{report.unchecked_note}\n")
    typer.echo(generate_brief(report, project), nl=False)


@app.command()
def diff(
    path_a: Annotated[Path, typer.Argument(help="Base project or YAML path.")],
    path_b: Annotated[Path, typer.Argument(help="Updated project or YAML path.")],
) -> None:
    """Diff claims, links, and prose between two document versions."""
    proj_a = load_project(path_a)
    proj_b = load_project(path_b)
    typer.echo(format_diff(diff_projects(proj_a, proj_b)), nl=False)


@app.command()
def status(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
) -> None:
    """Inspect planned, approved, stale, and unverified-citation nodes."""
    project = load_project(path)
    result = inspect_status(project)
    typer.echo(f"Planned nodes:       {len(result.planned_nodes)}")
    typer.echo(f"Approved (fresh):    {len(result.approved_nodes)}")
    typer.echo(f"Stale since verify:  {len(result.stale_nodes)} {result.stale_nodes}")
    typer.echo(f"Unverified cites:    {len(result.unverified_cites)} {result.unverified_cites}")


@app.command()
def verify(
    nodes: Annotated[str, typer.Option("--nodes", help="Comma-separated node IDs to verify.")],
    by: Annotated[str, typer.Option("--by", help="Human reviewer name.")],
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
) -> None:
    """Human-only: record text and citation verification hashes in verified.yaml."""
    project = load_project(path)
    node_list = _parse_csv(nodes) or []
    records = record_verification(project, node_list, by=by)
    typer.echo(f"Recorded verification for {len(node_list)} node(s) ({len(records)} total).")


@app.command()
def validate(
    path: Annotated[
        Path, typer.Argument(help="Project directory, doc.yaml, or section YAML.")
    ] = Path("."),
) -> None:
    """Validate YAML files against the sowhat pydantic data model."""
    project = load_project(path)
    sec_count = len(project.document.sections)
    para_count = sum(len(s.paragraphs) for s in project.document.sections)
    sent_count = sum(len(p.sentences) for s in project.document.sections for p in s.paragraphs)
    typer.echo(
        f"Valid: {sec_count} section(s), {para_count} paragraph(s), {sent_count} sentence(s), "
        f"{len(project.facts)} fact(s), {len(project.glossary)} glossary term(s)."
    )


@app.command()
def explain(
    code: Annotated[
        str | None, typer.Argument(help="Fault code (e.g. S02). Omit to list all.")
    ] = None,
) -> None:
    """Explain a fault code from the catalog."""
    if code is None:
        for spec in all_faults():
            typer.echo(
                f"{spec.code}  {spec.name:<22} [{spec.detect.value}/{spec.default_severity.value:<5}]  {spec.definition}"
            )
        return
    try:
        spec = get_fault(code)
    except KeyError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(f"{spec.code} ({spec.name})")
    typer.echo(f"Level:      {spec.level.value}")
    typer.echo(f"Detect:     {spec.detect.value}")
    typer.echo(f"Severity:   {spec.default_severity.value}")
    typer.echo(f"Family:     {spec.family}")
    typer.echo(f"Definition: {spec.definition}")
    typer.echo(f"Example:    {spec.example}")


@app.command()
def schema(
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Directory to write JSON Schema files.")
    ] = None,
) -> None:
    """Export JSON Schemas for sowhat YAML files."""
    if out is not None:
        written = write_json_schemas(out)
        for p in written:
            typer.echo(str(p))
    else:
        typer.echo(json.dumps(export_json_schemas(), indent=2))


@app.command()
def mcp() -> None:
    """Run the sowhat JSON-RPC 2.0 stdio MCP server."""
    serve_stdio()
