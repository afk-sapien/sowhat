"""Tests for full integrated CLI commands and the evaluation suite."""

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

from typer.testing import CliRunner

from sowhat.cli import app
from sowhat.judge import MockJudgeClient, prepare_judge_tasks
from sowhat.load import load_project
from sowhat.render.markdown import render_markdown

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DIR = REPO_ROOT / "tests" / "fixtures" / "peptacular"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.run import evaluate, load_eval_cases, make_baseline_runner  # noqa: E402

runner = CliRunner()


def test_cli_validate_outline_render_explain_schema(tmp_path: Path) -> None:
    res = runner.invoke(app, ["validate", str(EXAMPLE_DIR)])
    assert res.exit_code == 0
    assert "1 section(s), 1 paragraph(s), 5 sentence(s)" in res.stdout

    res = runner.invoke(app, ["outline", str(EXAMPLE_DIR), "--level", "sentence"])
    assert res.exit_code == 0
    assert "field-measures" in res.stdout

    out_md = tmp_path / "paper.md"
    out_map = tmp_path / "paper.sourcemap.json"
    res = runner.invoke(
        app,
        [
            "render",
            str(EXAMPLE_DIR),
            "--to",
            "md",
            "--sembr",
            "--out",
            str(out_md),
            "--sourcemap",
            str(out_map),
        ],
    )
    assert res.exit_code == 0
    assert out_md.exists()
    assert out_map.exists()
    assert "ProForma 2.1" in out_md.read_text(encoding="utf-8")

    res_typ = runner.invoke(app, ["render", str(EXAMPLE_DIR), "--to", "typst"])
    assert res_typ.exit_code == 0
    assert "#sowhat-node" in res_typ.stdout

    res_tex = runner.invoke(app, ["render", str(EXAMPLE_DIR), "--to", "latex"])
    assert res_tex.exit_code == 0
    assert r"\section{Summary}" in res_tex.stdout

    res = runner.invoke(app, ["explain", "S02"])
    assert res.exit_code == 0
    assert "restates" in res.stdout

    res = runner.invoke(app, ["schema", "--out", str(tmp_path / "json_schemas")])
    assert res.exit_code == 0
    assert (tmp_path / "json_schemas" / "section.schema.json").exists()


def test_cli_workflow_init_check_brief_diff_graph_import_judge(tmp_path: Path) -> None:
    # init
    paper_dir = tmp_path / "new-paper"
    res = runner.invoke(app, ["init", str(paper_dir), "--schema", "joss-paper", "--title", "Demo"])
    assert res.exit_code == 0
    assert (paper_dir / "doc.yaml").exists()

    # validate + check + brief + status
    res = runner.invoke(app, ["validate", str(paper_dir)])
    assert res.exit_code == 0

    res = runner.invoke(app, ["check", str(paper_dir), "--format", "json"])
    assert res.exit_code == 0
    assert isinstance(json.loads(res.stdout), list)

    res = runner.invoke(app, ["brief", str(paper_dir)])
    assert res.exit_code == 0

    res = runner.invoke(app, ["status", str(paper_dir)])
    assert res.exit_code == 0
    assert "Planned nodes:" in res.stdout

    # graph exports
    for fmt, needle in [("mermaid", "flowchart TD"), ("dot", "digraph"), ("argdown", "Summary")]:
        res = runner.invoke(app, ["graph", str(EXAMPLE_DIR), "--to", fmt])
        assert res.exit_code == 0
        assert needle in res.stdout

    # import from rendered markdown
    md_file = tmp_path / "source.md"
    md_file.write_text(
        "# Summary\n\nFirst sentence here. Second sentence follows.\n", encoding="utf-8"
    )
    imported_dir = tmp_path / "imported"
    res = runner.invoke(app, ["import", str(md_file), "--out", str(imported_dir)])
    assert res.exit_code == 0
    res = runner.invoke(app, ["validate", str(imported_dir)])
    assert res.exit_code == 0

    # diff between two projects
    res = runner.invoke(app, ["diff", str(imported_dir), str(imported_dir)])
    assert res.exit_code == 0

    # audit plain markdown file directly
    sloppy_md = tmp_path / "sloppy.md"
    sloppy_md.write_text(
        "# Summary\n\nIt seamlessly delves into data, not just parsing, but transforming it.\n",
        encoding="utf-8",
    )
    res = runner.invoke(app, ["audit", str(sloppy_md)])
    assert res.exit_code == 0
    assert "sloppy.md:3" in res.stdout
    assert "Y09" in res.stdout

    # annotate prepare + apply on imported project
    ann_tasks = tmp_path / "annotate_tasks.json"
    res = runner.invoke(app, ["annotate", "prepare", str(imported_dir), "--out", str(ann_tasks)])
    assert res.exit_code == 0
    ann_data = json.loads(ann_tasks.read_text(encoding="utf-8"))
    sec_info = ann_data["sections"][0]
    para_info = sec_info["paragraphs"][0]
    s0_id = para_info["sentences"][0]["id"]
    s1_id = para_info["sentences"][1]["id"]
    ann_in = tmp_path / "annotations.json"
    ann_in.write_text(
        json.dumps(
            {
                "document": {"audience": "Developers.", "takeaway": "Clear summary."},
                "nodes": {
                    sec_info["id"]: {
                        "claim": "Summary introduces the topic.",
                        "link": {"to": "parent", "rel": "opens", "why": "First section."},
                    },
                    para_info["id"]: {
                        "claim": "Paragraph states two points.",
                        "link": {"to": "parent", "rel": "opens", "why": "Only paragraph."},
                    },
                    s0_id: {
                        "claim": "First sentence states A.",
                        "adds": "Introduces A.",
                        "link": {"to": "parent", "rel": "opens", "why": "Opens paragraph."},
                    },
                    s1_id: {
                        "claim": "Second sentence follows with B.",
                        "adds": "Adds B.",
                        "link": {"to": s0_id, "rel": "results", "why": "B follows from A."},
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    res = runner.invoke(app, ["annotate", "apply", str(imported_dir), "--in", str(ann_in)])
    assert res.exit_code == 0
    assert "Applied annotations to 4 node(s)" in res.stdout

    # judge prepare + judge apply (zero-API-key subagent loop, deduplicated prompts)
    blind_file = tmp_path / "blind.json"
    res = runner.invoke(
        app, ["judge", "prepare", str(imported_dir), "--passes", "J1", "--out", str(blind_file)]
    )
    assert res.exit_code == 0
    blind_payload = json.loads(blind_file.read_text(encoding="utf-8"))
    assert "prompts" in blind_payload
    assert "J1" in blind_payload["prompts"]
    assert len(blind_payload["tasks"]) >= 1
    for task in blind_payload["tasks"]:
        assert "declared_context" not in task
        assert "system_prompt" not in task  # hoisted into prompts!
        assert task["prompt_ref"] == "J1"

    verdicts = [
        {
            "task_id": t["task_id"],
            "pass_name": t["pass_name"],
            "node_id": t["node_id"],
            "reconstructed_claim": "Totally unrelated reconstructed claim.",
            "inferred_relation": "contrasts",
            "findings": [],
        }
        for t in blind_payload["tasks"]
    ]
    verdicts_file = tmp_path / "verdicts.json"
    verdicts_file.write_text(json.dumps(verdicts), encoding="utf-8")

    res = runner.invoke(
        app,
        ["judge", "apply", str(imported_dir), "--verdicts", str(verdicts_file), "--format", "json"],
    )
    assert res.exit_code == 0
    findings = json.loads(res.stdout)
    codes = {f["code"] for f in findings}
    assert "S03" in codes or "L03" in codes


def test_check_judge_sends_the_expected_json_schema(tmp_path: Path) -> None:
    source = tmp_path / "draft.md"
    source.write_text("# Summary\n\nThe first point is A. The second point is B.\n", "utf-8")
    project_dir = tmp_path / "project"
    res = runner.invoke(app, ["import", str(source), "--out", str(project_dir)])
    assert res.exit_code == 0

    def model(_system_prompt: str, user_prompt: str) -> dict[str, Any]:
        # A model that is not told the field names picks its own, and sowhat rejects the reply.
        field = "message" if '"message": {"type": "string"}' in user_prompt else "explanation"
        return {
            "reconstructed_claim": "The first point is A.",
            "inferred_relation": "opens",
            "groupings": [],
            "reader_test": [],
            "findings": [{"code": "S09", field: "No antecedent.", "evidence": ["point"]}],
        }

    client = MockJudgeClient(model)
    with patch("sowhat.cli.create_client", return_value=client):
        res = runner.invoke(
            app, ["check", str(project_dir), "--judge", "--provider", "claude", "--format", "json"]
        )

    messages = [f["message"] for f in json.loads(res.stdout) if f["source"].startswith("judge:")]
    assert "No antecedent." in messages

    # Every pass gets the same schema that `judge prepare` writes out.
    tasks = prepare_judge_tasks(load_project(project_dir)).tasks
    assert len(client.calls) == len(tasks) > 0
    for task, (system_prompt, user_prompt) in zip(tasks, client.calls, strict=True):
        assert system_prompt == task.system_prompt
        assert user_prompt.startswith(task.user_prompt)
        assert json.dumps(task.expected_json_schema) in user_prompt


def test_baseline_runner_scores_a_correct_one_based_answer_as_a_hit() -> None:
    fault_cases, clean_cases = load_eval_cases()
    by_text = {rc.case.text: rc.case for rc in [*fault_cases, *clean_cases]}

    def perfect_reviewer(_system_prompt: str, user_prompt: str) -> dict[str, Any]:
        payload, _ = json.JSONDecoder().raw_decode(user_prompt, user_prompt.index("{"))
        case = by_text[payload["prose"]]
        findings = []
        for fault in case.expect:
            number = None
            if fault.sentence is not None:
                # Answer with the number the prompt printed next to the faulty sentence.
                text = case.document.sections[0].paragraphs[0].sentences[fault.sentence].text
                number = next(
                    n["sentence"] for n in payload["numbered_sentences"] if text in n["text"]
                )
            findings.append(
                {"code": fault.code, "node": f"s{number}", "sentence": number, "message": "Found."}
            )
        return {"findings": findings}

    with patch("evals.run.create_client", return_value=MockJudgeClient(perfect_reviewer)):
        summary = evaluate("baseline", runner_fn=make_baseline_runner(provider="claude"))

    assert summary.exact_hits == summary.total_expected == 33
    assert summary.clean_false_findings == 0


def test_eval_suite_inventory_and_deterministic_runner() -> None:
    fault_cases, clean_cases = load_eval_cases()
    assert len(fault_cases) == 20
    assert len(clean_cases) == 14

    for rc in clean_cases:
        assert rc.case.document is not None
        rendered = render_markdown(rc.case.document).text
        assert rendered.strip()
        if rc.case.text is not None:
            for sec in rc.case.document.sections:
                for para in sec.paragraphs:
                    for sent in para.sentences:
                        normalized = " ".join((sent.text or "").split())
                        assert normalized in " ".join(rc.case.text.split()), (
                            f"Sentence {sent.id!r} in {rc.case.id!r} drifted from case.text"
                        )

    det_summary = evaluate("deterministic")
    assert det_summary.fault_case_count == 20
    assert det_summary.clean_case_count == 14
    assert det_summary.clean_false_findings == 0
    assert det_summary.exact_hits >= 9
