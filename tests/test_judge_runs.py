"""Tests that judge runs report what was not checked and that filters and settings apply to them."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from sowhat.cli import app
from sowhat.importer import import_markdown_to_dir
from sowhat.judge import (
    JudgeCache,
    JudgeVerdict,
    MockJudgeClient,
    _extract_json,
    apply_judge_verdicts,
    prepare_judge_tasks,
    run_baseline,
    run_judge,
)
from sowhat.judge.passes import MAX_FAILURES_IN_A_ROW
from sowhat.load import load_project
from sowhat.mcp_server import MCPServer
from sowhat.model import NodeStatus, Project

DRAFT = """# Need

The first tool filters the peaks. The second tool fits the peaks.

The two steps are slow. They run every night.

# Use

The package runs both steps. It seamlessly delves into one table.
"""
S05 = {"code": "S05", "message": "Vague.", "evidence": []}
CLEAN: dict[str, Any] = {
    "reconstructed_claim": "The tool filters the peaks.",
    "inferred_relation": "opens",
    "groupings": [],
    "reader_test": [],
    "findings": [],
}

runner = CliRunner()


@pytest.fixture
def paper(tmp_path: Path) -> Path:
    source = tmp_path / "draft.md"
    source.write_text(DRAFT, encoding="utf-8")
    import_markdown_to_dir(source, tmp_path / "paper")
    return tmp_path / "paper"


@pytest.fixture
def project(paper: Path) -> Project:
    return load_project(paper)


def _cache_path(paper: Path) -> Path:
    return paper / ".sowhat" / "judge_cache.json"


def _check(paper: Path, reply: Any, *args: str) -> Any:
    with patch("sowhat.cli.create_client", return_value=MockJudgeClient(reply)):
        return runner.invoke(app, ["check", str(paper), "--judge", "--provider", "claude", *args])


def _prepare(paper: Path, passes: str) -> list[dict[str, Any]]:
    res = runner.invoke(app, ["judge", "prepare", str(paper), "--passes", passes])
    assert res.exit_code == 0
    return json.loads(res.stdout)["tasks"]


def _apply(paper: Path, verdicts: Any, *args: str) -> Any:
    path = paper.parent / "verdicts.json"
    path.write_text(json.dumps(verdicts), encoding="utf-8")
    return runner.invoke(app, ["judge", "apply", str(paper), "--verdicts", str(path), *args])


def _mcp(tool: str, **arguments: Any) -> str:
    params = {"name": tool, "arguments": arguments}
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    response = MCPServer().handle_message(message)
    assert response is not None
    assert response["result"]["isError"] is False, response
    return response["result"]["content"][0]["text"]


def _failing_on(number: int, error: Exception, reply: dict[str, Any] = CLEAN) -> Any:
    """Return a mock judge that raises `error` on one call and answers all the others."""
    calls = 0

    def answer(_system_prompt: str, _user_prompt: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == number:
            raise error
        return reply

    return answer


# --- Failed calls and invalid replies ---


def test_a_failed_call_keeps_the_finished_verdicts(paper: Path, project: Project) -> None:
    timeout = subprocess.TimeoutExpired(["claude", "SECRET PROMPT"], 120)
    client = MockJudgeClient(_failing_on(2, timeout, {"findings": [S05]}))
    report = run_judge(project, client, passes=["J5"], cache_path=_cache_path(paper))

    tasks = prepare_judge_tasks(project, passes=["J5"]).tasks
    assert len(client.calls) == len(tasks) == 3
    assert report.unchecked == {tasks[1].task_id: "timed out after 120 s"}
    assert {f.node for f in report.findings} == {tasks[0].node_id, tasks[2].node_id}

    retry = MockJudgeClient(CLEAN)
    report = run_judge(project, retry, passes=["J5"], cache_path=_cache_path(paper))
    assert len(retry.calls) == 1
    assert report.unchecked == {}


def test_verdicts_are_on_disk_before_the_next_call(paper: Path, project: Project) -> None:
    client = MockJudgeClient(_failing_on(3, KeyboardInterrupt()))  # type: ignore[arg-type]
    with pytest.raises(KeyboardInterrupt):
        run_judge(project, client, passes=["J5"], cache_path=_cache_path(paper))
    assert len(JudgeCache(_cache_path(paper))) == 2


def test_a_judge_that_is_down_is_not_called_for_every_task(project: Project) -> None:
    def down(_system_prompt: str, _user_prompt: str) -> dict[str, Any]:
        raise RuntimeError("not logged in")

    client = MockJudgeClient(down)
    report = run_judge(project, client)
    assert len(client.calls) == MAX_FAILURES_IN_A_ROW
    assert set(report.unchecked) == {t.task_id for t in prepare_judge_tasks(project).tasks}
    assert "not logged in" in report.unchecked.values()


@pytest.mark.parametrize(
    ("pass_name", "reply"),
    [
        ("J5", {"error": "overloaded"}),
        ("J5", {"findings": None}),
        ("J5", {"findings": [{"code": "S05", "explanation": "Vague."}]}),
        ("J1", {"findings": []}),
        ("J1", {**CLEAN, "reconstructed_claim": " "}),
        ("J8", {"findings": []}),
        ("J9", {"findings": []}),
    ],
)
def test_an_invalid_reply_is_not_checked_and_not_cached(
    paper: Path, project: Project, pass_name: str, reply: dict[str, Any]
) -> None:
    report = run_judge(
        project, MockJudgeClient(reply), passes=[pass_name], cache_path=_cache_path(paper)
    )
    tasks = prepare_judge_tasks(project, passes=[pass_name]).tasks
    assert set(report.unchecked) == {t.task_id for t in tasks}
    assert len(JudgeCache(_cache_path(paper))) == 0


def test_a_task_needs_as_many_verdicts_as_agree(project: Project) -> None:
    error = RuntimeError("overloaded")
    two_runs = run_judge(project, MockJudgeClient(_failing_on(1, error)), passes=["J5"], agree=2)
    assert list(two_runs.unchecked.values()) == ["overloaded"]
    three_runs = run_judge(
        project, MockJudgeClient(_failing_on(1, error)), passes=["J5"], agree=2, runs=3
    )
    assert three_runs.unchecked == {}


def test_baseline_rejects_an_invalid_reply() -> None:
    with pytest.raises(ValueError, match="findings"):
        run_baseline("Some text.", [], [], MockJudgeClient({"error": "overloaded"}))


def test_extract_json_skips_objects_that_are_not_the_answer() -> None:
    answer = '{"findings": [{"code": "S05", "message": "Vague."}]}'
    for text in (
        f"Checked the empty set {{}} first. Answer: {answer}",
        f'```json\n{{"note": 1}}\n```\n```json\n{answer}\n```',
    ):
        assert _extract_json(text) == json.loads(answer)
    with pytest.raises(ValueError):
        _extract_json("Checked the empty set {} and found nothing.")


def test_check_exits_with_1_and_says_how_many_tasks_were_not_checked(paper: Path) -> None:
    args = ("--passes", "J5")
    res = _check(paper, _failing_on(2, RuntimeError("overloaded")), *args)
    assert res.exit_code == 1
    assert "1 judge task(s) were not checked" in res.stdout
    assert "overloaded" in res.stdout

    brief = runner.invoke(app, ["brief", str(paper)])
    assert "1 judge task(s) were not checked" in brief.stdout

    res = _check(paper, {"error": "overloaded"}, *args, "--format", "json")
    assert res.exit_code == 1
    assert len(json.loads(res.stdout)["unchecked"]) == 1

    res = _check(paper, CLEAN, *args, "--format", "json")
    assert res.exit_code == 0
    assert isinstance(json.loads(res.stdout), list)


# --- judge apply ---


def test_apply_reports_skipped_and_invalid_tasks(paper: Path) -> None:
    done, invalid, skipped = _prepare(paper, "J5")
    verdicts = [
        {"task_id": done["task_id"], "findings": [S05]},
        {"task_id": invalid["task_id"], "error": "overloaded"},
    ]
    res = _apply(paper, verdicts, "--format", "json")
    assert res.exit_code == 1
    payload = json.loads(res.stdout)
    assert payload["unchecked"] == {
        invalid["task_id"]: "the reply has no valid 'findings'",
        skipped["task_id"]: "no verdict",
    }
    assert ("S05", done["node_id"]) in {(f["code"], f["node"]) for f in payload["findings"]}

    # The finished verdict was kept, so only the other two tasks are sent out again.
    assert [t["task_id"] for t in _prepare(paper, "J5")] == [
        invalid["task_id"],
        skipped["task_id"],
    ]
    res = _apply(paper, {t["task_id"]: CLEAN for t in (invalid, skipped)})
    assert res.exit_code == 0
    assert "INCOMPLETE" not in res.stdout


def test_mcp_apply_reports_skipped_tasks(paper: Path) -> None:
    tasks = json.loads(_mcp("sowhat_prepare_judge", path=str(paper), passes="J5"))["tasks"]
    result = json.loads(_mcp("sowhat_apply_judge", path=str(paper), verdicts_json="[]"))
    assert set(result["unchecked"]) == {t["task_id"] for t in tasks}
    assert "3 judge task(s) were not checked" in result["brief"]
    assert "3 judge task(s) were not checked" in _mcp("sowhat_brief", path=str(paper))


def test_apply_labels_findings_from_outside_knowledge(paper: Path) -> None:
    expected = "Check this fact: Two tools differ."
    task = _prepare(paper, "J8")[0]
    node = task["node_id"]
    verdict = {
        "task_id": task["task_id"],
        "pass_name": "J8",
        "node_id": node,
        "groupings": [{"node": node, "known_from": "outside"}],
        "findings": [{"code": "S18", "node": node, "message": "Two tools differ."}],
    }
    assert expected in _apply(paper, [verdict]).stdout

    _mcp("sowhat_prepare_judge", path=str(paper), passes="J8")
    result = json.loads(_mcp("sowhat_apply_judge", path=str(paper), verdicts_json=[verdict]))
    assert expected in [f["message"] for f in result["report"]]


def test_cached_findings_survive_agree(paper: Path) -> None:
    tasks = _prepare(paper, "J5")
    faulty = {"task_id": tasks[0]["task_id"], "findings": [S05]}
    _apply(paper, [faulty, *({"task_id": t["task_id"], **CLEAN} for t in tasks[1:])])
    assert _prepare(paper, "J5") == []

    res = _apply(paper, [], "--agree", "2")
    assert "S05" in res.stdout
    assert res.exit_code == 0
    # One new run is not enough to replace the cached verdict. Two are.
    clean = {"task_id": tasks[0]["task_id"], "findings": []}
    assert "S05" in _apply(paper, [clean], "--agree", "2").stdout
    assert "S05" not in _apply(paper, [clean, clean], "--agree", "2").stdout


# --- Settings, filters, and the saved report ---


def test_severity_settings_apply_to_judge_findings(paper: Path, project: Project) -> None:
    (paper / "sowhat.toml").write_text(
        '[severity]\nF02 = "warn"\nL03 = "error"\n', encoding="utf-8"
    )
    bundle = prepare_judge_tasks(project, passes=["J1"])
    unsupported = {"code": "F02", "message": "Not in the ledger."}
    reply = {**CLEAN, "inferred_relation": "contrasts", "findings": [unsupported]}
    verdicts = [JudgeVerdict.from_raw_dict(t, reply) for t in bundle.tasks]
    report = apply_judge_verdicts(project, bundle, verdicts)
    severities = {f.code: f.severity.value for f in report.findings}
    assert severities["F02"] == "warn"
    assert severities["L03"] == "error"


@pytest.mark.parametrize("args", [("--only", "S05"), ("--level", "S")])
def test_filters_apply_to_judge_findings_but_not_to_the_saved_report(
    paper: Path, args: tuple[str, str]
) -> None:
    error = {"code": "F01", "message": "Contradicts the ledger.", "evidence": []}
    res = _check(paper, {"findings": [S05, error]}, "--passes", "J5", *args)
    assert "S05" in res.stdout
    assert "F01" not in res.stdout
    assert res.exit_code == 0
    assert "F01" in runner.invoke(app, ["brief", str(paper)]).stdout


def test_a_filtered_mcp_check_saves_every_finding(paper: Path) -> None:
    everything = _mcp("sowhat_check", path=str(paper))
    assert json.loads(everything)
    assert json.loads(_mcp("sowhat_check", path=str(paper), only="Y02")) == []
    saved = (paper / ".sowhat" / "last_report.json").read_text(encoding="utf-8")
    assert json.loads(saved) == json.loads(everything)


# --- Other commands ---


@pytest.mark.parametrize("target", ["md", "typst", "latex"])
def test_render_marks_planned_nodes_in_every_format(project: Project, target: str) -> None:
    sentence = project.document.sections[0].paragraphs[0].sentences[1]
    sentence.status, sentence.text = NodeStatus.PLANNED, None
    args = ["render", "paper", "--to", target]
    with patch("sowhat.cli.load_project", return_value=project):
        assert "PLANNED" not in runner.invoke(app, args).stdout
        assert "PLANNED" in runner.invoke(app, [*args, "--include-planned"]).stdout


def test_init_shows_one_line_when_files_exist() -> None:
    error = FileExistsError("doc.yaml already exists")
    with patch("sowhat.cli.init_project", side_effect=error) as init:
        res = runner.invoke(app, ["init", "paper"])
        assert init.call_args.kwargs["force"] is False
        runner.invoke(app, ["init", "paper", "--force"])
        assert init.call_args.kwargs["force"] is True
    assert res.exit_code == 1
    assert res.stderr == "Error: doc.yaml already exists\n"
