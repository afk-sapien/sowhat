"""Tests for M5 Reach: Markdown import, Typst/LaTeX renderers, graph exports, and MCP server."""

from __future__ import annotations

import json
import shutil
from io import StringIO
from pathlib import Path

import pytest

from sowhat.graph_export import export_argdown, export_dot, export_mermaid
from sowhat.importer import import_markdown, import_markdown_to_dir, split_sentences
from sowhat.load import load_project
from sowhat.mcp_server import MCPServer
from sowhat.model import (
    Document,
    Link,
    NodeStatus,
    Paragraph,
    ParagraphKind,
    Relation,
    Section,
    Sentence,
)
from sowhat.render.latex import render_latex
from sowhat.render.markdown import render_markdown
from sowhat.render.typst import render_typst

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = REPO_ROOT / "tests" / "fixtures" / "peptacular"


# ---------------------------------------------------------------------------
# 1. Sentence splitter
# ---------------------------------------------------------------------------


def test_split_sentences_scientific_prose() -> None:
    prose = (
        "Mass spectrometry measures m/z values (e.g., 500.25 at p < 0.05) for ProForma 2.1 ions "
        "as shown in Fig. 1 and Eq. 2 [@angel-2012]. "
        "Dr. Smith and Prof. Lee et al. compared Method A vs. Method B (i.e. baseline) "
        r"in their study (\autoref{fig:workflow}). "
        "peptacular handles both cases cleanly."
    )
    sentences = split_sentences(prose)
    assert len(sentences) == 3
    assert "m/z" in sentences[0]
    assert "e.g., 500.25 at p < 0.05" in sentences[0]
    assert "ProForma 2.1" in sentences[0]
    assert "Fig. 1 and Eq. 2 [@angel-2012]." in sentences[0]
    assert sentences[1].startswith("Dr. Smith and Prof. Lee et al.")
    assert "vs. Method B (i.e. baseline)" in sentences[1]
    assert r"(\autoref{fig:workflow})." in sentences[1]
    assert sentences[2] == "peptacular handles both cases cleanly."


def test_split_sentences_peptacular_rendered_paragraph() -> None:
    project = load_project(EXAMPLE_DIR)
    rendered = render_markdown(project.document)
    para_line = rendered.text.splitlines()[2]
    parts = split_sentences(para_line)
    assert len(parts) == 5
    assert parts[0].startswith("Mass spectrometry-based proteomics")
    assert parts[1].endswith("[@angel-2012].")
    assert parts[2].startswith("peptacular is a Python library")
    assert parts[3].startswith("It also transforms sequences")
    assert parts[4].endswith(r"(\autoref{fig:workflow}).")


# ---------------------------------------------------------------------------
# 2. Markdown importer
# ---------------------------------------------------------------------------


def test_import_markdown_roundtrip_peptacular(tmp_path: Path) -> None:
    project = load_project(EXAMPLE_DIR)
    rendered_md = render_markdown(project.document).text

    md_file = tmp_path / "peptacular_draft.md"
    md_file.write_text(rendered_md, encoding="utf-8")

    out_dir = tmp_path / "imported_project"
    doc_yaml = import_markdown_to_dir(md_file, out_dir)

    assert doc_yaml == out_dir / "doc.yaml"
    assert doc_yaml.exists()
    assert (out_dir / "facts.yaml").exists()
    assert (out_dir / "glossary.yaml").exists()
    assert (out_dir / "waivers.yaml").exists()

    reloaded = load_project(out_dir)
    assert len(reloaded.document.sections) == 1
    sec = reloaded.document.sections[0]
    assert sec.heading == "Summary"
    assert sec.status == NodeStatus.DRAFTED
    assert len(sec.paragraphs) == 1

    para = sec.paragraphs[0]
    assert para.kind == ParagraphKind.PROSE
    assert len(para.sentences) == 5

    # IDs are semantic (not positional-only) and unique across the document
    all_ids = [sec.id, para.id, *(s.id for s in para.sentences)]
    assert len(all_ids) == len(set(all_ids))
    assert all(not nid.startswith("s") or len(nid) > 3 for nid in (s.id for s in para.sentences))

    # Sequential links: first opens parent, subsequent continue previous
    assert para.sentences[0].link.to == "parent"
    assert para.sentences[0].link.rel == Relation.OPENS
    for idx in range(1, len(para.sentences)):
        assert para.sentences[idx].link.to == para.sentences[idx - 1].id
        assert para.sentences[idx].link.rel == Relation.CONTINUES
        assert para.sentences[idx].status == NodeStatus.DRAFTED

    assert "angel-2012" in para.sentences[1].cites


def test_import_markdown_blocks_frontmatter_and_nested_headings() -> None:
    md = """\
---
title: Sample Analysis
tags: [proteomics, python]
---

# Overview

First sentence introduces the problem. Second sentence explains why it matters.

```python
# Not a heading inside a code block
def calc_mass(seq: str) -> float:
    return 42.0
```

$$
m/z = \\frac{M + zH^+}{z}
$$

- First bullet item
- Second bullet item

| Tool | Speed |
|---|---|
| peptacular | Fast |

![Workflow diagram](workflow.png)

## Implementation

Details live in a nested subsection.

### Edge Cases

Deeply nested section text.
"""
    doc = import_markdown(md, doc_id="sample-doc")
    assert doc.id == "sample-doc"
    assert doc.title == "Sample Analysis"
    assert doc.frontmatter is not None
    assert doc.frontmatter["tags"] == ["proteomics", "python"]

    assert len(doc.sections) == 1
    overview = doc.sections[0]
    assert overview.heading == "Overview"
    kinds = [p.kind for p in overview.paragraphs]
    assert kinds == [
        ParagraphKind.PROSE,
        ParagraphKind.CODE,
        ParagraphKind.EQUATION,
        ParagraphKind.LIST,
        ParagraphKind.TABLE,
        ParagraphKind.FIGURE,
    ]
    assert len(overview.paragraphs[0].sentences) == 2
    assert "# Not a heading inside a code block" in (overview.paragraphs[1].content or "")
    assert "m/z" in (overview.paragraphs[2].content or "")
    assert "- First bullet item" in (overview.paragraphs[3].content or "")
    assert "| peptacular | Fast |" in (overview.paragraphs[4].content or "")
    assert overview.paragraphs[5].content == "![Workflow diagram](workflow.png)"

    assert len(overview.sections) == 1
    impl = overview.sections[0]
    assert impl.heading == "Implementation"
    assert impl.link.to == "parent"
    assert impl.link.rel == Relation.OPENS

    assert len(impl.sections) == 1
    edge = impl.sections[0]
    assert edge.heading == "Edge Cases"


# ---------------------------------------------------------------------------
# 3. Typst & LaTeX renderers
# ---------------------------------------------------------------------------


def test_render_typst_peptacular_and_sourcemap() -> None:
    project = load_project(EXAMPLE_DIR)
    rendered = render_typst(project.document)

    assert "#let sowhat-node(id, claim, rel, body) =" in rendered.text
    assert "#metadata((id: id, claim: claim, rel: rel)) <sowhat-node>#body" in rendered.text
    assert "#set document(title:" in rendered.text
    assert "\n= Summary\n" in rendered.text
    assert '#sowhat-node("field-measures",' in rendered.text
    assert '#sowhat-node("one-representation",' in rendered.text
    assert rendered.sourcemap.format == "typst"

    lines = rendered.text.splitlines()
    fm_line = next(i + 1 for i, ln in enumerate(lines) if '"field-measures"' in ln)
    span = rendered.sourcemap.deepest_node_at(fm_line)
    assert span is not None
    assert span.node_id == "field-measures"
    assert span.level == "sentence"

    or_line = next(i + 1 for i, ln in enumerate(lines) if '"one-representation"' in ln)
    span_last = rendered.sourcemap.deepest_node_at(or_line)
    assert span_last is not None
    assert span_last.node_id == "one-representation"


def test_render_latex_peptacular_and_sourcemap() -> None:
    project = load_project(EXAMPLE_DIR)
    rendered = render_latex(project.document)

    assert "% sowhat:node:summary" in rendered.text
    assert r"\section{Summary}" in rendered.text
    assert "% sowhat:node:field-measures" in rendered.text
    assert "% sowhat:node:one-representation" in rendered.text
    assert r"(\autoref{fig:workflow})." in rendered.text
    assert rendered.sourcemap.format == "latex"

    lines = rendered.text.splitlines()
    marker_idx = lines.index("% sowhat:node:need-calcs")
    text_line_no = marker_idx + 2  # 1-indexed line right after the marker
    span = rendered.sourcemap.deepest_node_at(text_line_no)
    assert span is not None
    assert span.node_id == "need-calcs"
    assert span.level == "sentence"


def test_render_typst_and_latex_nested_sections() -> None:
    opens = Link(to="parent", rel=Relation.OPENS, why="Opens node.")
    doc = Document(
        id="nested",
        audience="Engineers",
        takeaway="Nested headings render cleanly.",
        sections=[
            Section(
                id="top",
                heading="Top",
                claim="Top claim.",
                link=opens,
                sections=[
                    Section(
                        id="mid",
                        heading="Mid",
                        claim="Mid claim.",
                        link=opens,
                        sections=[
                            Section(
                                id="leaf",
                                heading="Leaf",
                                claim="Leaf claim.",
                                link=opens,
                                paragraphs=[
                                    Paragraph(
                                        id="leaf-code",
                                        kind=ParagraphKind.CODE,
                                        claim="Code example.",
                                        link=opens,
                                        content="x = 1",
                                    )
                                ],
                            )
                        ],
                    )
                ],
            )
        ],
    )
    typ = render_typst(doc).text
    assert "= Top" in typ
    assert "== Mid" in typ
    assert "=== Leaf" in typ
    assert "x = 1" in typ

    tex = render_latex(doc).text
    assert r"\section{Top}" in tex
    assert r"\subsection{Mid}" in tex
    assert r"\subsubsection{Leaf}" in tex
    assert "x = 1" in tex


# ---------------------------------------------------------------------------
# 4. Graph exports (Mermaid, DOT, Argdown)
# ---------------------------------------------------------------------------


def test_graph_exports_peptacular() -> None:
    project = load_project(EXAMPLE_DIR)
    doc = project.document

    mermaid = export_mermaid(doc, level="sentence")
    assert mermaid.startswith("flowchart TD\n")
    assert 'field-measures["field-measures:' in mermaid
    assert "need-calcs -->|answers| what-it-is" in mermaid
    assert "transforms -->|results| one-representation" in mermaid
    assert "what-it-is -.->|results| one-representation" in mermaid

    mermaid_sec = export_mermaid(doc, level="section")
    assert "summary" in mermaid_sec
    assert "field-measures" not in mermaid_sec

    dot = export_dot(doc, level="sentence")
    assert dot.startswith("digraph sowhat {")
    assert '"need-calcs" -> "what-it-is" [label="answers"];' in dot
    assert '"what-it-is" -> "one-representation" [label="results", style=dashed];' in dot
    assert dot.rstrip().endswith("}")

    argdown = export_argdown(doc)
    assert "[peptacular-joss]:" in argdown
    assert "[one-representation]:" in argdown
    assert "+> [transforms]" in argdown
    assert "+> [what-it-is]" in argdown


def test_export_argdown_supports_contrasts_limits() -> None:
    opens = Link(to="parent", rel=Relation.OPENS, why="Opens.")
    doc = Document(
        id="arg-test",
        audience="Reviewers",
        takeaway="Approach X works with bounded scope.",
        sections=[
            Section(
                id="sec",
                heading="Argument",
                claim="Main argument.",
                link=opens,
                paragraphs=[
                    Paragraph(
                        id="p1",
                        claim="Paragraph claim.",
                        link=opens,
                        sentences=[
                            Sentence(
                                id="base-claim",
                                text="Method X achieves 99% accuracy.",
                                claim="Method X achieves 99% accuracy.",
                                adds="Baseline result.",
                                link=opens,
                            ),
                            Sentence(
                                id="evidence",
                                text="Three benchmarks confirm the score.",
                                claim="Three benchmarks confirm accuracy.",
                                adds="Empirical backing.",
                                link=Link(
                                    to="base-claim",
                                    rel=Relation.SUPPORTS,
                                    why="Provides benchmark backing.",
                                ),
                            ),
                            Sentence(
                                id="caveat",
                                text="Unlike prior work, it requires GPU memory.",
                                claim="Method X contrasts on hardware needs.",
                                adds="Tradeoff contrast.",
                                link=Link(
                                    to="base-claim",
                                    rel=Relation.CONTRASTS,
                                    why="Qualifies resource cost.",
                                ),
                            ),
                            Sentence(
                                id="boundary",
                                text="Accuracy drops on sequences over 10k residues.",
                                claim="Accuracy drops above 10k residues.",
                                adds="Scope limit.",
                                link=Link(
                                    to="base-claim",
                                    rel=Relation.LIMITS,
                                    why="States upper length bound.",
                                ),
                            ),
                        ],
                    )
                ],
            )
        ],
    )
    argdown = export_argdown(doc)
    assert "+> [base-claim]" in argdown
    assert "-> [base-claim]" in argdown
    assert argdown.count("-> [base-claim]") == 2


def test_graph_export_invalid_level() -> None:
    project = load_project(EXAMPLE_DIR)
    with pytest.raises(ValueError, match="Invalid level"):
        export_mermaid(project.document, level="word")


# ---------------------------------------------------------------------------
# 5. Zero-dep JSON-RPC 2.0 stdio MCP server
# ---------------------------------------------------------------------------


def test_mcp_initialize_ping_and_tools_list() -> None:
    server = MCPServer()

    init_resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "test"}},
        }
    )
    assert init_resp is not None
    assert init_resp["id"] == 1
    assert init_resp["result"]["serverInfo"]["name"] == "sowhat"
    assert "tools" in init_resp["result"]["capabilities"]

    notif_resp = server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif_resp is None

    ping_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert list_resp is not None
    tool_names = {t["name"] for t in list_resp["result"]["tools"]}
    expected_tools = {
        "sowhat_validate",
        "sowhat_outline",
        "sowhat_render",
        "sowhat_explain",
        "sowhat_check",
        "sowhat_prepare_judge",
        "sowhat_apply_judge",
        "sowhat_brief",
        "sowhat_graph",
        "sowhat_import",
    }
    assert expected_tools.issubset(tool_names)


def test_mcp_tool_calls(tmp_path: Path) -> None:
    server = MCPServer()

    def _call(tool: str, arguments: dict[str, object], req_id: int = 10) -> dict[str, object]:
        resp = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        )
        assert resp is not None
        assert "result" in resp
        return resp["result"]

    # sowhat_validate
    res = _call("sowhat_validate", {"path": str(EXAMPLE_DIR)})
    assert res["isError"] is False
    parsed = json.loads(res["content"][0]["text"])  # type: ignore[index]
    assert parsed["valid"] is True
    assert parsed["sentences"] == 5

    # sowhat_outline
    res = _call("sowhat_outline", {"path": str(EXAMPLE_DIR), "level": "paragraph"})
    assert res["isError"] is False
    outline_text = res["content"][0]["text"]  # type: ignore[index]
    assert "summary-p1" in outline_text
    assert "field-measures" not in outline_text

    # sowhat_render (md, typst, latex)
    res_md = _call("sowhat_render", {"path": str(EXAMPLE_DIR), "to": "md", "sembr": True})
    assert res_md["isError"] is False
    assert "# Summary" in res_md["content"][0]["text"]  # type: ignore[index]

    res_typ = _call("sowhat_render", {"path": str(EXAMPLE_DIR), "to": "typst"})
    assert res_typ["isError"] is False
    assert "#sowhat-node(" in res_typ["content"][0]["text"]  # type: ignore[index]

    res_tex = _call("sowhat_render", {"path": str(EXAMPLE_DIR), "to": "latex"})
    assert res_tex["isError"] is False
    assert r"\section{Summary}" in res_tex["content"][0]["text"]  # type: ignore[index]

    # sowhat_explain
    res_exp = _call("sowhat_explain", {"code": "S02"})
    assert res_exp["isError"] is False
    assert "S02 (restates)" in res_exp["content"][0]["text"]  # type: ignore[index]

    res_bad = _call("sowhat_explain", {"code": "Z99"})
    assert res_bad["isError"] is True

    # sowhat_graph
    res_g = _call("sowhat_graph", {"path": str(EXAMPLE_DIR), "format": "mermaid"})
    assert res_g["isError"] is False
    assert "flowchart TD" in res_g["content"][0]["text"]  # type: ignore[index]

    res_dot = _call("sowhat_graph", {"path": str(EXAMPLE_DIR), "format": "dot"})
    assert res_dot["isError"] is False
    assert "digraph sowhat" in res_dot["content"][0]["text"]  # type: ignore[index]

    res_arg = _call("sowhat_graph", {"path": str(EXAMPLE_DIR), "format": "argdown"})
    assert res_arg["isError"] is False
    assert "+> [transforms]" in res_arg["content"][0]["text"]  # type: ignore[index]

    # sowhat_import
    md_src = tmp_path / "draft.md"
    md_src.write_text("# Intro\n\nHello world. Second point.\n", encoding="utf-8")
    out_dir = tmp_path / "proj"
    res_imp = _call("sowhat_import", {"markdown_path": str(md_src), "output_dir": str(out_dir)})
    assert res_imp["isError"] is False
    imp_data = json.loads(res_imp["content"][0]["text"])  # type: ignore[index]
    assert imp_data["sections"] == 1
    assert (out_dir / "doc.yaml").exists()


def test_mcp_serve_stdio_and_errors() -> None:
    server = MCPServer()
    requests = (
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "unknown/method"}),
                "{not valid json",
            ]
        )
        + "\n"
    )

    in_buf = StringIO(requests)
    out_buf = StringIO()
    server.serve_stdio(stdin=in_buf, stdout=out_buf)

    responses = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    # Notification produces no response -> 3 responses total
    assert len(responses) == 3
    assert responses[0] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert responses[1]["id"] == 2
    assert responses[1]["error"]["code"] == -32601
    assert responses[2]["error"]["code"] == -32700


def test_mcp_check_prepare_apply_and_brief_loop(tmp_path: Path) -> None:
    proj_dir = tmp_path / "peptacular"
    shutil.copytree(EXAMPLE_DIR, proj_dir)
    server = MCPServer()

    def _call(tool: str, arguments: dict[str, object]) -> dict[str, object]:
        resp = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        )
        assert resp is not None
        assert "result" in resp
        return resp["result"]

    # Deterministic check
    chk = _call("sowhat_check", {"path": str(proj_dir), "level": "sentence"})
    assert chk["isError"] is False
    assert (proj_dir / ".sowhat" / "last_report.json").exists()

    # Prepare blind judge tasks (J1 only) and verify declared_context is stripped
    prep = _call("sowhat_prepare_judge", {"path": str(proj_dir), "passes": ["J1"]})
    assert prep["isError"] is False
    blind_bundle = json.loads(prep["content"][0]["text"])  # type: ignore[index]
    assert len(blind_bundle["tasks"]) >= 1
    for task in blind_bundle["tasks"]:
        assert "declared_context" not in task

    # Apply synthetic blind verdicts for the prepared tasks
    first_task = blind_bundle["tasks"][0]
    verdicts = [
        {
            "task_id": first_task["task_id"],
            "reconstructed_claim": "Completely unrelated claim about databases.",
            "inferred_relation": "contrasts",
            "findings": [],
        }
    ]
    applied = _call(
        "sowhat_apply_judge",
        {"path": str(proj_dir), "verdicts_json": json.dumps(verdicts), "agree_min": 1},
    )
    assert applied["isError"] is False
    applied_payload = json.loads(applied["content"][0]["text"])  # type: ignore[index]
    assert "report" in applied_payload
    assert "brief" in applied_payload
    assert "# Revision Brief:" in applied_payload["brief"]

    # Brief tool reads .sowhat/last_report.json
    brief_res = _call("sowhat_brief", {"path": str(proj_dir)})
    assert brief_res["isError"] is False
    assert "# Revision Brief:" in brief_res["content"][0]["text"]  # type: ignore[index]
