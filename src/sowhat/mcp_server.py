"""Zero-external-dependency JSON-RPC 2.0 stdio MCP server for sowhat."""

from __future__ import annotations

import inspect
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from pydantic import BaseModel

from sowhat.faults import CATALOG, FaultLevel, all_faults, get_fault
from sowhat.graph_export import export_argdown, export_dot, export_mermaid
from sowhat.importer import import_markdown_to_dir
from sowhat.load import load_project
from sowhat.model import Project
from sowhat.outline import OutlineLevel, render_outline
from sowhat.render.latex import render_latex
from sowhat.render.markdown import render_markdown
from sowhat.render.typst import render_typst
from sowhat.report import Finding, Report

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "sowhat"
SERVER_VERSION = "0.1.0"

_LEVEL_PREFIX_MAP: dict[str, str] = {
    "sentence": FaultLevel.SENTENCE.value,
    "link": FaultLevel.LINK.value,
    "paragraph": FaultLevel.PARAGRAPH.value,
    "section": FaultLevel.SECTION.value,
    "document": FaultLevel.DOCUMENT.value,
    "fact": FaultLevel.FACT.value,
    "style": FaultLevel.STYLE.value,
    "s": FaultLevel.SENTENCE.value,
    "l": FaultLevel.LINK.value,
    "p": FaultLevel.PARAGRAPH.value,
    "x": FaultLevel.SECTION.value,
    "d": FaultLevel.DOCUMENT.value,
    "f": FaultLevel.FACT.value,
    "y": FaultLevel.STYLE.value,
}


def _serialize_result(value: Any) -> str:
    """Serialize any tool return value to a clean string for MCP text content."""
    if isinstance(value, str):
        return value
    if isinstance(value, Report):
        return value.to_json()
    if isinstance(value, BaseModel):
        return value.model_dump_json(indent=2)
    return json.dumps(value, indent=2, default=str)


def _call_with_accepted_kwargs(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke fn passing only keyword arguments accepted by its signature."""
    sig = inspect.signature(fn)
    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if accepts_var_kw:
        filtered = {k: v for k, v in kwargs.items() if v is not None}
    else:
        filtered = {k: v for k, v in kwargs.items() if k in params and v is not None}
    return fn(*args, **filtered)


def _coerce_report(result: Any) -> Report:
    """Coerce a Report, list[Finding], or dict/list payload into a Report."""
    if isinstance(result, Report):
        return result
    if isinstance(result, list):
        findings = [
            item if isinstance(item, Finding) else Finding.model_validate(item) for item in result
        ]
        return Report(findings=findings)
    if isinstance(result, dict) and "findings" in result:
        return Report.model_validate(result)
    raise TypeError(f"Unsupported report payload type: {type(result).__name__}")


def _save_last_report(project: Project, report: Report) -> Path | None:
    if project.root_dir is None:
        return None
    report_path = project.root_dir / ".sowhat" / "last_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report.to_json() + "\n", encoding="utf-8")
    return report_path


def _load_last_report(project: Project, fallback_path: Path) -> Report:
    base_dir = project.root_dir or (
        fallback_path if fallback_path.is_dir() else fallback_path.parent
    )
    report_path = base_dir / ".sowhat" / "last_report.json"
    if not report_path.exists():
        raise FileNotFoundError(
            f"No saved report found at {report_path}. Run sowhat_check or sowhat_apply_judge first."
        )
    raw = json.loads(report_path.read_text(encoding="utf-8"))
    return _coerce_report(raw)


def _call_generate_brief(
    generate_brief: Callable[..., Any], project: Project, report: Report
) -> str:
    """Call generate_brief handling either (project, report) or (report, project) signatures."""
    params = list(inspect.signature(generate_brief).parameters.keys())
    if len(params) >= 2 and params[0] == "report":
        out = generate_brief(report, project)
    elif len(params) == 1 and params[0] == "report":
        out = generate_brief(report)
    else:
        out = generate_brief(project, report)
    return _serialize_result(out)


def _filter_report(report: Report, *, only: list[str] | None, level: str | None) -> Report:
    findings = list(report.findings)
    if only:
        allowed_codes = {c.strip().upper() for c in only if c.strip()}
        findings = [f for f in findings if f.code.upper() in allowed_codes]
    if level:
        prefix = _LEVEL_PREFIX_MAP.get(level.strip().lower())
        if prefix is None:
            raise ValueError(
                f"Invalid level {level!r}: choose sentence, link, paragraph, section, document, fact, or style."
            )
        findings = [
            f
            for f in findings
            if (spec := CATALOG.get(f.code.upper())) is not None and spec.level.value == prefix
        ]
    return Report(findings=findings)


def _parse_csv_or_list(value: str | list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",") if part.strip()]
        return items or None
    return [str(part).strip() for part in value if str(part).strip()] or None


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "sowhat_validate",
        "description": "Validate a sowhat project directory, doc.yaml, or section YAML against the data model.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to project directory, doc.yaml, or section YAML.",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "sowhat_outline",
        "description": "Render claims and rhetorical links without prose for fast structural review.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to project directory, doc.yaml, or section YAML.",
                },
                "level": {
                    "type": "string",
                    "enum": ["section", "paragraph", "sentence"],
                    "default": "sentence",
                    "description": "Outline detail level.",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "sowhat_render",
        "description": "Render a sowhat project to Markdown, Typst, or LaTeX.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to project directory, doc.yaml, or section YAML.",
                },
                "to": {
                    "type": "string",
                    "enum": ["md", "markdown", "typst", "typ", "latex", "tex"],
                    "default": "md",
                    "description": "Output format.",
                },
                "sembr": {
                    "type": "boolean",
                    "default": False,
                    "description": "Emit one sentence per line (Markdown only).",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "sowhat_explain",
        "description": "Explain a fault code from the sowhat catalog (or list all fault codes when code is omitted or 'all').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Fault code such as S02, L05, F01, or 'all'.",
                },
            },
            "required": ["code"],
        },
    },
    {
        "name": "sowhat_check",
        "description": "Run deterministic checks on a sowhat project and save the report.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to project directory or doc.yaml."},
                "only": {
                    "anyOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                    "description": "Optional fault code filter (comma-separated string or list of codes).",
                },
                "level": {
                    "type": "string",
                    "description": "Optional fault level filter (sentence, link, paragraph, section, document, fact, style).",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "sowhat_prepare_judge",
        "description": "Prepare a blind JSON judge task bundle to hand to a fresh, isolated subagent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to project directory or doc.yaml."},
                "passes": {
                    "anyOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                    "description": "Optional list of judge passes (e.g. ['J1', 'J2', 'J3', 'J4', 'J5']).",
                },
                "model": {
                    "type": "string",
                    "default": "subagent",
                    "description": "Judge model label recorded in the task bundle.",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "sowhat_apply_judge",
        "description": "Apply judge JSON verdicts, merge with deterministic checks, save .sowhat/last_report.json, and return report + revision brief.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to project directory or doc.yaml."},
                "verdicts_json": {
                    "anyOf": [{"type": "string"}, {"type": "object"}, {"type": "array"}],
                    "description": "JSON string (or parsed object/array) of verdicts returned by the blind judge subagent.",
                },
                "agree_min": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "description": "Minimum judge agreement threshold for multi-judge consensus.",
                },
            },
            "required": ["path", "verdicts_json"],
        },
    },
    {
        "name": "sowhat_brief",
        "description": "Generate an actionable revision brief from .sowhat/last_report.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to project directory or doc.yaml."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "sowhat_graph",
        "description": "Export the document's rhetorical link graph as Mermaid, Graphviz DOT, or Argdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to project directory, doc.yaml, or section YAML.",
                },
                "format": {
                    "type": "string",
                    "enum": ["mermaid", "dot", "graphviz", "argdown"],
                    "default": "mermaid",
                    "description": "Graph export format.",
                },
                "level": {
                    "type": "string",
                    "enum": ["section", "paragraph", "sentence"],
                    "default": "sentence",
                    "description": "Graph detail level (Mermaid and DOT).",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "sowhat_import",
        "description": "Import a Markdown file into a new sowhat project directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "markdown_path": {"type": "string", "description": "Path to source Markdown file."},
                "output_dir": {
                    "type": "string",
                    "description": "Destination directory for the sowhat project.",
                },
            },
            "required": ["markdown_path", "output_dir"],
        },
    },
]


class MCPServer:
    """Zero-dependency JSON-RPC 2.0 stdio MCP server exposing sowhat tools."""

    def __init__(self) -> None:
        self._handlers: dict[str, Callable[[dict[str, Any]], str]] = {
            "sowhat_validate": self._tool_validate,
            "sowhat_outline": self._tool_outline,
            "sowhat_render": self._tool_render,
            "sowhat_explain": self._tool_explain,
            "sowhat_check": self._tool_check,
            "sowhat_prepare_judge": self._tool_prepare_judge,
            "sowhat_apply_judge": self._tool_apply_judge,
            "sowhat_brief": self._tool_brief,
            "sowhat_graph": self._tool_graph,
            "sowhat_import": self._tool_import,
        }

    # --- Tool implementations ---

    def _tool_validate(self, args: dict[str, Any]) -> str:
        path = Path(args["path"])
        project = load_project(path)

        def _count_sections(secs: list[Any]) -> tuple[int, int, int]:
            s_cnt = p_cnt = sent_cnt = 0
            for sec in secs:
                s_cnt += 1
                p_cnt += len(sec.paragraphs)
                sent_cnt += sum(len(p.sentences) for p in sec.paragraphs)
                sub_s, sub_p, sub_sent = _count_sections(sec.sections)
                s_cnt += sub_s
                p_cnt += sub_p
                sent_cnt += sub_sent
            return s_cnt, p_cnt, sent_cnt

        sec_count, para_count, sent_count = _count_sections(project.document.sections)
        payload = {
            "valid": True,
            "document_id": project.document.id,
            "sections": sec_count,
            "paragraphs": para_count,
            "sentences": sent_count,
            "facts": len(project.facts),
            "glossary": len(project.glossary),
            "waivers": len(project.waivers),
        }
        return json.dumps(payload, indent=2)

    def _tool_outline(self, args: dict[str, Any]) -> str:
        path = Path(args["path"])
        level = str(args.get("level", "sentence"))
        if level not in ("section", "paragraph", "sentence"):
            raise ValueError(f"Invalid level {level!r}: choose section, paragraph, or sentence.")
        project = load_project(path)
        out_level: OutlineLevel = level  # type: ignore[assignment]
        return render_outline(project.document, level=out_level)

    def _tool_render(self, args: dict[str, Any]) -> str:
        path = Path(args["path"])
        to = str(args.get("to", "md")).lower()
        sembr = bool(args.get("sembr", False))
        project = load_project(path)
        if to in ("md", "markdown"):
            return render_markdown(project.document, sembr=sembr).text
        if to in ("typst", "typ"):
            return render_typst(project.document).text
        if to in ("latex", "tex"):
            return render_latex(project.document).text
        raise ValueError(f"Unsupported format {to!r}: choose md, typst, or latex.")

    def _tool_explain(self, args: dict[str, Any]) -> str:
        code = args.get("code")
        if code is None or str(code).strip().lower() in ("", "all"):
            lines = [
                f"{spec.code}  {spec.name:<22} [{spec.detect.value}/{spec.default_severity.value:<5}]  {spec.definition}"
                for spec in all_faults()
            ]
            return "\n".join(lines)
        spec = get_fault(str(code))
        return "\n".join(
            [
                f"{spec.code} ({spec.name})",
                f"Level:      {spec.level.value}",
                f"Detect:     {spec.detect.value}",
                f"Severity:   {spec.default_severity.value}",
                f"Family:     {spec.family}",
                f"Definition: {spec.definition}",
                f"Example:    {spec.example}",
            ]
        )

    def _tool_check(self, args: dict[str, Any]) -> str:
        from sowhat.checks import run_deterministic_checks

        path = Path(args["path"])
        only = _parse_csv_or_list(args.get("only"))
        level = args.get("level")
        project = load_project(path)

        levels_set: set[str] | None = None
        if level is not None:
            level_items = _parse_csv_or_list(level) or []
            levels_set = set()
            for item in level_items:
                mapped = _LEVEL_PREFIX_MAP.get(item.lower())
                if mapped is None:
                    raise ValueError(
                        f"Invalid level {item!r}: choose sentence, link, paragraph, section, document, fact, or style."
                    )
                levels_set.add(mapped)

        only_set = {c.upper() for c in only} if only else None
        raw_report = _call_with_accepted_kwargs(
            run_deterministic_checks,
            project,
            only=only_set,
            levels=levels_set,
            level=level if isinstance(level, str) else None,
        )
        report = _coerce_report(raw_report)
        if only is not None or (isinstance(level, str) and levels_set is None):
            report = _filter_report(
                report,
                only=only,
                level=level if isinstance(level, str) else None,
            )
        _save_last_report(project, report)
        return report.to_json()

    def _tool_prepare_judge(self, args: dict[str, Any]) -> str:
        from sowhat.judge.protocol import prepare_judge_tasks

        path = Path(args["path"])
        passes = _parse_csv_or_list(args.get("passes"))
        model = str(args.get("model", "subagent"))
        project = load_project(path)

        bundle = _call_with_accepted_kwargs(
            prepare_judge_tasks, project, passes=passes, model=model
        )
        if project.root_dir is not None and isinstance(bundle, BaseModel):
            bundle_path = project.root_dir / ".sowhat" / "last_judge_bundle.json"
            bundle_path.parent.mkdir(parents=True, exist_ok=True)
            bundle_path.write_text(bundle.model_dump_json(indent=2) + "\n", encoding="utf-8")

        if hasattr(bundle, "to_blind_json"):
            return str(bundle.to_blind_json())
        return _serialize_result(bundle)

    def _tool_apply_judge(self, args: dict[str, Any]) -> str:
        from sowhat.brief import generate_brief
        from sowhat.checks import run_deterministic_checks
        from sowhat.judge.protocol import (
            JudgeTaskBundle,
            JudgeVerdict,
            apply_judge_verdicts,
            prepare_judge_tasks,
        )

        path = Path(args["path"])
        verdicts_raw = args["verdicts_json"]
        agree_min = int(args.get("agree_min", 1))
        project = load_project(path)

        bundle_path = (
            project.root_dir / ".sowhat" / "last_judge_bundle.json"
            if project.root_dir is not None
            else None
        )
        if bundle_path is not None and bundle_path.exists():
            bundle = JudgeTaskBundle.model_validate_json(bundle_path.read_text(encoding="utf-8"))
        else:
            bundle = prepare_judge_tasks(project)

        tasks_by_id = {t.task_id: t for t in [*bundle.cached_tasks, *bundle.tasks]}

        parsed_verdicts = (
            json.loads(verdicts_raw) if isinstance(verdicts_raw, str) else verdicts_raw
        )
        verdict_items: list[dict[str, Any]] = []
        if isinstance(parsed_verdicts, list):
            verdict_items = [item for item in parsed_verdicts if isinstance(item, dict)]
        elif isinstance(parsed_verdicts, dict):
            if isinstance(parsed_verdicts.get("verdicts"), list):
                verdict_items = [
                    item for item in parsed_verdicts["verdicts"] if isinstance(item, dict)
                ]
            else:
                for tid, val in parsed_verdicts.items():
                    if isinstance(val, dict):
                        verdict_items.append({"task_id": tid, **val})

        verdicts: list[JudgeVerdict] = []
        for item in verdict_items:
            task_id = str(item.get("task_id", ""))
            task = tasks_by_id.get(task_id)
            if task is not None and ("pass_name" not in item or "node_id" not in item):
                verdicts.append(JudgeVerdict.from_raw_dict(task, item))
            else:
                verdicts.append(JudgeVerdict.model_validate(item))

        judge_report = _coerce_report(
            apply_judge_verdicts(project, bundle, verdicts, agree_min=agree_min)
        )
        det_report = _coerce_report(run_deterministic_checks(project))

        combined = Report(findings=[*det_report.findings, *judge_report.findings])
        _save_last_report(project, combined)
        brief_text = _call_generate_brief(generate_brief, project, combined)

        payload = {
            "report": [f.model_dump(mode="json", exclude_none=True) for f in combined.findings],
            "brief": brief_text,
        }
        return json.dumps(payload, indent=2)

    def _tool_brief(self, args: dict[str, Any]) -> str:
        from sowhat.brief import generate_brief

        path = Path(args["path"])
        project = load_project(path)
        report = _load_last_report(project, path)
        return _call_generate_brief(generate_brief, project, report)

    def _tool_graph(self, args: dict[str, Any]) -> str:
        path = Path(args["path"])
        fmt = str(args.get("format", "mermaid")).lower()
        level = str(args.get("level", "sentence"))
        project = load_project(path)
        if fmt == "mermaid":
            return export_mermaid(project.document, level=level)
        if fmt in ("dot", "graphviz"):
            return export_dot(project.document, level=level)
        if fmt == "argdown":
            return export_argdown(project.document)
        raise ValueError(f"Unsupported graph format {fmt!r}: choose mermaid, dot, or argdown.")

    def _tool_import(self, args: dict[str, Any]) -> str:
        md_path = Path(args["markdown_path"])
        output_dir = Path(args["output_dir"])
        doc_path = import_markdown_to_dir(md_path, output_dir)
        project = load_project(doc_path)
        payload = {
            "doc_path": str(doc_path),
            "output_dir": str(output_dir),
            "document_id": project.document.id,
            "sections": len(project.document.sections),
        }
        return json.dumps(payload, indent=2)

    # --- JSON-RPC 2.0 / MCP protocol dispatch ---

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single parsed JSON-RPC 2.0 message and return a response dict or None."""
        if not isinstance(msg, dict) or "method" not in msg:
            return self._err(
                msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request"
            )

        method = msg["method"]
        params = msg.get("params") or {}
        has_id = "id" in msg
        req_id = msg.get("id")

        # Notifications produce no response.
        if method == "notifications/initialized" or (
            not has_id and method.startswith("notifications/")
        ):
            return None

        if method == "initialize":
            client_version = params.get("protocolVersion") if isinstance(params, dict) else None
            return self._ok(
                req_id,
                {
                    "protocolVersion": client_version or PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            )

        if method == "ping":
            return self._ok(req_id, {})

        if method == "tools/list":
            return self._ok(req_id, {"tools": TOOL_DEFINITIONS})

        if method == "tools/call":
            if not isinstance(params, dict) or "name" not in params:
                return self._err(req_id, -32602, "Invalid params: 'name' is required.")
            tool_name = str(params["name"])
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return self._err(req_id, -32602, "Invalid params: 'arguments' must be an object.")
            handler = self._handlers.get(tool_name)
            if handler is None:
                return self._err(req_id, -32602, f"Unknown tool: {tool_name}")
            try:
                text = handler(arguments)
            except Exception as exc:
                return self._ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                )
            return self._ok(
                req_id,
                {
                    "content": [{"type": "text", "text": text}],
                    "isError": False,
                },
            )

        if not has_id:
            return None
        return self._err(req_id, -32601, f"Method not found: {method}")

    def serve_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        """Run the line-delimited JSON-RPC 2.0 stdio loop until EOF."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout

        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                resp: dict[str, Any] | None = self._err(None, -32700, f"Parse error: {exc}")
            else:
                resp = self.handle_message(msg)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()


def serve_stdio() -> None:
    """Entry point for running the sowhat MCP server over stdio."""
    MCPServer().serve_stdio()


if __name__ == "__main__":
    serve_stdio()
