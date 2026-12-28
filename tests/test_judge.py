"""Comprehensive tests for the zero-API-key judge subsystem (M2 + M3)."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from sowhat.facts import Fact, GlossaryEntry, Verifier, Waiver
from sowhat.faults import Severity
from sowhat.importer import import_markdown
from sowhat.judge import (
    ALL_PASSES,
    ClaudeCLIClient,
    CodexCLIClient,
    GeminiCLIClient,
    JudgeCache,
    JudgeFindingItem,
    JudgeTask,
    JudgeVerdict,
    MockJudgeClient,
    OpenAICompatClient,
    _extract_json,
    apply_judge_verdicts,
    compare_j1_blind,
    compute_cache_key,
    create_client,
    detect_available_cli_providers,
    prepare_judge_tasks,
    run_baseline,
    run_judge,
)
from sowhat.model import (
    Document,
    Link,
    NodeStatus,
    Paragraph,
    Project,
    Relation,
    Section,
    Sentence,
)


def _sample_project(*, status: NodeStatus | None = NodeStatus.DRAFTED) -> Project:
    """Build a small realistic Project for testing."""
    is_planned = status == NodeStatus.PLANNED
    s1 = Sentence(
        id="ms-measure",
        claim="CANARY_CLAIM_S1 Mass spectrometers measure m/z ratios rather than bare mass.",
        adds="CANARY_ADDS_S1 Establishes the physical measurement quantity.",
        link=Link(
            to="parent",
            rel=Relation.OPENS,
            why="CANARY_WHY_S1 Introduces the physical measurement underlying proteomics.",
        ),
        text=None
        if is_planned
        else "Mass spectrometers measure mass-to-charge ratios rather than bare mass.",
        facts=["f-mz"],
        defines=["m/z"],
        status=status,
    )
    s2 = Sentence(
        id="need-calc",
        claim="CANARY_CLAIM_S2 Candidate peptides therefore require theoretical m/z calculation.",
        adds="CANARY_ADDS_S2 Connects measurement to theoretical spectrum calculation.",
        link=Link(
            to="ms-measure",
            rel=Relation.RESULTS,
            why="CANARY_WHY_S2 Measuring m/z forces pipelines to compute candidate m/z values.",
        ),
        text=None
        if is_planned
        else "Identifying spectra therefore requires computing theoretical m/z values for candidate peptides.",
        facts=["f-mz"],
        status=status,
    )
    p1 = Paragraph(
        id="p-need",
        role="need",
        claim="CANARY_PARA_CLAIM_1 Proteomics workflows need accurate theoretical m/z calculations.",
        link=Link(
            to="parent",
            rel=Relation.OPENS,
            why="CANARY_PARA_WHY_1 Sets up the core computational need.",
        ),
        sentences=[s1, s2],
        status=status,
    )
    s3 = Sentence(
        id="tool-answers",
        claim="peptacular computes ProForma fragment and precursor m/z values.",
        adds="Names the library answering the calculation need.",
        link=Link(
            to="parent",
            rel=Relation.OPENS,
            why="Introduces peptacular as the computational solution.",
        ),
        text=None
        if is_planned
        else "peptacular computes precursor and fragment m/z values directly from ProForma strings.",
        facts=["f-proforma"],
        defines=["ProForma"],
        status=status,
    )
    p2 = Paragraph(
        id="p-software",
        role="software",
        claim="peptacular provides ProForma-native mass calculations.",
        link=Link(
            to="p-need",
            rel=Relation.ANSWERS,
            why="Answers the calculation need introduced in p-need.",
        ),
        sentences=[s3],
        status=status,
    )
    sec1 = Section(
        id="sec-summary",
        heading="Summary",
        claim="CANARY_SEC_CLAIM_1 peptacular solves ProForma mass calculation needs.",
        link=Link(
            to="parent",
            rel=Relation.OPENS,
            why="Summarizes the paper problem and solution.",
        ),
        paragraphs=[p1, p2],
        status=status,
    )
    s4 = Sentence(
        id="design-immutable",
        claim="peptacular represents sequences with immutable annotation objects.",
        adds="Describes the core data representation.",
        link=Link(
            to="parent",
            rel=Relation.OPENS,
            why="Opens the design section with the core abstraction.",
        ),
        text=None
        if is_planned
        else "peptacular represents modified sequences as immutable annotation objects.",
        status=status,
    )
    p3 = Paragraph(
        id="p-model",
        role="model",
        claim="Immutable annotations prevent accidental state corruption.",
        link=Link(
            to="parent",
            rel=Relation.OPENS,
            why="Explains the software design model.",
        ),
        sentences=[s4],
        status=status,
    )
    sec2 = Section(
        id="sec-design",
        heading="Software design",
        claim="peptacular uses an immutable ProForma data model.",
        link=Link(
            to="sec-summary",
            rel=Relation.ELABORATES,
            why="Details the internal model introduced in Summary.",
        ),
        paragraphs=[p3],
        status=status,
    )
    doc = Document(
        id="paper",
        title="peptacular",
        schema="joss-paper",
        audience="Computational proteomics researchers familiar with Python.",
        takeaway="peptacular provides fast, ProForma-native mass spectrometry calculations.",
        sections=[sec1, sec2],
    )
    facts = [
        Fact(
            id="f-mz",
            statement="Mass spectrometers measure mass-to-charge ratio (m/z), not neutral mass directly.",
            source="textbook",
            verified_by=Verifier.HUMAN,
        ),
        Fact(
            id="f-proforma",
            statement="peptacular supports ProForma 2.1 peptidoform notation.",
            source="codebase",
            verified_by=Verifier.HUMAN,
        ),
    ]
    glossary = [
        GlossaryEntry(
            term="ProForma",
            definition="HUPO-PSI standard notation for representing modified peptidoforms.",
            must_not_reduce_to=["modification syntax"],
            aliases_allowed=["ProForma 2.1"],
            not_the_same_as=["FASTA"],
        )
    ]
    return Project(document=doc, facts=facts, glossary=glossary)


# ---------------------------------------------------------------------------
# 1. Strict J1 Blindness
# ---------------------------------------------------------------------------


def test_j1_strict_blindness_strips_all_declared_metadata() -> None:
    project = _sample_project()
    bundle = prepare_judge_tasks(project, passes=["J1"])

    assert len(bundle.tasks) == 4
    blind_json = bundle.to_blind_json()
    parsed = json.loads(blind_json)

    # declared_context must NEVER appear in serialized blind JSON
    assert "declared_context" not in blind_json
    for task_obj in parsed["tasks"]:
        assert "declared_context" not in task_obj

    # Canary strings from claim, adds, link.why, facts, defines, paragraph/section claims
    # must NEVER leak into J1 blind prompts or blind JSON
    forbidden_canaries = [
        "CANARY_CLAIM_S1",
        "CANARY_ADDS_S1",
        "CANARY_WHY_S1",
        "CANARY_CLAIM_S2",
        "CANARY_ADDS_S2",
        "CANARY_WHY_S2",
        "CANARY_PARA_CLAIM_1",
        "CANARY_PARA_WHY_1",
        "CANARY_SEC_CLAIM_1",
        "f-mz",
        "f-proforma",
    ]
    for canary in forbidden_canaries:
        assert canary not in blind_json, f"J1 blind JSON leaked metadata: {canary}"

    # Meanwhile, the raw prose sentences MUST be present in the J1 user prompts
    j1_s2 = next(t for t in bundle.tasks if t.node_id == "need-calc")
    assert "Mass spectrometers measure mass-to-charge ratios" in j1_s2.user_prompt
    assert (
        "Identifying spectra therefore requires computing theoretical m/z values"
        in j1_s2.user_prompt
    )
    # And declared_context IS retained privately on the in-memory JudgeTask for compare_j1_blind
    assert j1_s2.declared_context["declared_rel"] == "results"
    assert "CANARY_CLAIM_S2" in j1_s2.declared_context["declared_claim"]


# ---------------------------------------------------------------------------
# 2. Deterministic J1 Blind-vs-Declared Comparator
# ---------------------------------------------------------------------------


def test_compare_j1_blind_detects_l03_and_s03_and_passes_on_agreement() -> None:
    task_s2 = JudgeTask(
        task_id="J1:need-calc",
        pass_name="J1",
        node_id="need-calc",
        cache_key="k1",
        system_prompt="",
        user_prompt="",
        expected_json_schema={},
        declared_context={
            "declared_claim": "Candidate peptides require theoretical m/z calculation.",
            "declared_rel": "results",
            "is_first_sentence": False,
            "sentence_index": 2,
        },
    )

    # Case A: Both relation and claim mismatch -> emits L03 and S03
    divergent_verdict = JudgeVerdict(
        task_id="J1:need-calc",
        pass_name="J1",
        node_id="need-calc",
        reconstructed_claim="The software exports visualization plots for laboratory reports.",
        inferred_relation="continues",
    )
    findings = compare_j1_blind(task_s2, divergent_verdict)
    codes = {f.code for f in findings}
    assert codes == {"L03", "S03"}
    assert all(
        f.node == "need-calc" and f.source == "judge:J1" and f.sentence == 2 for f in findings
    )

    # Case B: Blind reconstruction agrees -> no findings
    agreeing_verdict = JudgeVerdict(
        task_id="J1:need-calc",
        pass_name="J1",
        node_id="need-calc",
        reconstructed_claim="Computing theoretical m/z values is required for candidate peptides.",
        inferred_relation="results",
    )
    assert compare_j1_blind(task_s2, agreeing_verdict) == []

    # Case C: First sentence with declared_rel='opens' allows inferred 'opens' or 'none'
    task_s1 = JudgeTask(
        task_id="J1:ms-measure",
        pass_name="J1",
        node_id="ms-measure",
        cache_key="k0",
        system_prompt="",
        user_prompt="",
        expected_json_schema={},
        declared_context={
            "declared_claim": "Mass spectrometers measure m/z ratios.",
            "declared_rel": "opens",
            "is_first_sentence": True,
            "sentence_index": 1,
        },
    )
    first_verdict = JudgeVerdict(
        task_id="J1:ms-measure",
        pass_name="J1",
        node_id="ms-measure",
        reconstructed_claim="Mass spectrometers measure m/z ratios directly.",
        inferred_relation="none",
    )
    assert compare_j1_blind(task_s1, first_verdict) == []

    # Case D: Non-first sentence with inferred 'none' triggers L03
    none_verdict = JudgeVerdict(
        task_id="J1:need-calc",
        pass_name="J1",
        node_id="need-calc",
        reconstructed_claim="Candidate peptides require theoretical m/z calculation.",
        inferred_relation="none",
    )
    none_findings = compare_j1_blind(task_s2, none_verdict)
    assert [f.code for f in none_findings] == ["L03"]


# ---------------------------------------------------------------------------
# 3. Skeleton Mode (status == planned)
# ---------------------------------------------------------------------------


def test_skeleton_mode_runs_only_claim_level_passes() -> None:
    planned_project = _sample_project(status=NodeStatus.PLANNED)
    bundle = prepare_judge_tasks(planned_project)

    passes_generated = {t.pass_name for t in bundle.tasks}
    assert passes_generated == {"J3", "J4", "J6"}
    assert "J1" not in passes_generated
    assert "J2" not in passes_generated
    assert "J5" not in passes_generated
    assert "J7" not in passes_generated

    # A drafted project generates every pass. J10 also needs an exemplar to compare with.
    drafted_project = _sample_project(status=NodeStatus.DRAFTED)
    full_bundle = prepare_judge_tasks(drafted_project)
    assert {t.pass_name for t in full_bundle.tasks} == set(ALL_PASSES) - {"J10"}
    drafted_project.document.exemplar = "The package imports tabular data."
    full_bundle = prepare_judge_tasks(drafted_project)
    assert {t.pass_name for t in full_bundle.tasks} == set(ALL_PASSES)


def test_style_passes_never_see_declared_claims() -> None:
    project = _sample_project(status=NodeStatus.DRAFTED)
    project.document.exemplar = "The package imports tabular data."
    tasks = prepare_judge_tasks(project, passes=["J8", "J9", "J10", "J11"]).tasks
    paragraphs = [p for s in project.document.sections for p in s.paragraphs]
    claims = [n.claim for p in paragraphs for n in (p, *p.sentences)]
    whys = [s.link.why for p in paragraphs for s in p.sentences]
    assert len([t for t in tasks if t.pass_name == "J11"]) == 1
    for task in tasks:
        assert not any(hidden in task.user_prompt for hidden in [*claims, *whys]), task.task_id
        assert (project.document.exemplar in task.user_prompt) == (task.pass_name == "J10")
        assert (project.document.takeaway in task.user_prompt) == (task.pass_name == "J11")


def test_close_reading_sees_the_preceding_paragraph_of_the_same_section() -> None:
    markdown = "# Need\n\nFiltering and fitting are two steps.\n\nThose steps are slow.\n\n# Use\n\nIt runs."
    project = Project(document=import_markdown(markdown, audience="Analysts.", takeaway="It runs."))
    prompts = [t.user_prompt for t in prepare_judge_tasks(project, passes=["J5"]).tasks]
    assert len(prompts) == 3
    assert '"preceding_paragraph": ""' in prompts[0]
    assert '"preceding_paragraph": "Filtering and fitting are two steps."' in prompts[1]
    assert '"preceding_paragraph": ""' in prompts[2]


@pytest.mark.parametrize(("known_from", "labelled"), [("outside", True), ("paragraph", False)])
def test_grouping_finding_from_outside_knowledge_is_labelled(
    known_from: str, labelled: bool
) -> None:
    task = prepare_judge_tasks(_sample_project(), passes=["J8"]).tasks[0]
    reply = {
        "groupings": [{"node": "s1", "known_from": known_from}],
        "findings": [{"code": "S18", "node": "s1", "message": "Two tools differ."}],
    }
    message = JudgeVerdict.from_raw_dict(task, reply).findings[0].message
    assert message.startswith("Check this fact: ") is labelled


@pytest.mark.parametrize(("would_notice", "kept"), [(True, False), (False, True)])
def test_reader_test_overrules_the_claim_based_deletion_test(
    would_notice: bool, kept: bool
) -> None:
    project = _sample_project(status=NodeStatus.DRAFTED)
    sentence = project.document.sections[0].paragraphs[0].sentences[-1].id
    bundle = prepare_judge_tasks(project, passes=["J2", "J9"])
    replies: dict[str, dict[str, Any]] = {
        f"J2:{sentence}": {"findings": [{"code": "S01", "message": "Not needed.", "evidence": []}]},
        "J2": {"findings": []},
        "J9": {
            "reader_test": [{"node": sentence, "loss": "-", "would_notice": would_notice}],
            "findings": [],
        },
    }
    verdicts = [
        JudgeVerdict.from_raw_dict(t, replies.get(t.task_id) or replies[t.pass_name])
        for t in bundle.tasks
    ]
    codes = {f.code for f in apply_judge_verdicts(project, bundle, verdicts).findings}
    assert ("S01" in codes) is kept


# ---------------------------------------------------------------------------
# 4. JudgeCache Hit/Miss, Persistence, and Invalidation on Text Change
# ---------------------------------------------------------------------------


def test_judge_cache_hit_miss_and_invalidation(tmp_path: Path) -> None:
    cache_file = tmp_path / ".sowhat" / "judge_cache.json"
    cache = JudgeCache(cache_file)

    key1 = compute_cache_key("J1", "v1", "mock", {"target": "Hello world."})
    key2 = compute_cache_key("J1", "v1", "mock", {"target": "Hello world!"})
    assert key1 != key2
    assert cache.get(key1) is None

    cache.set(key1, {"task_id": "J1:s1", "pass_name": "J1", "node_id": "s1", "findings": []})
    cache.save()
    assert cache_file.exists()

    reloaded = JudgeCache(cache_file)
    assert reloaded.get(key1) is not None
    assert reloaded.get(key2) is None

    # End-to-end cache hit with prepare_judge_tasks + apply_judge_verdicts
    project = _sample_project()
    bundle1 = prepare_judge_tasks(project, passes=["J1"], model="mock", cache=reloaded)
    assert len(bundle1.tasks) == 4
    assert len(bundle1.cached_verdicts) == 0

    verdicts1 = [
        JudgeVerdict(
            task_id=t.task_id,
            pass_name="J1",
            node_id=t.node_id,
            reconstructed_claim=t.declared_context["declared_claim"],
            inferred_relation=t.declared_context["declared_rel"],
        )
        for t in bundle1.tasks
    ]
    report1 = apply_judge_verdicts(project, bundle1, verdicts1, cache=reloaded)
    assert report1.findings == []

    # Second prepare should hit cache for all 4 J1 tasks
    reloaded2 = JudgeCache(cache_file)
    bundle2 = prepare_judge_tasks(project, passes=["J1"], model="mock", cache=reloaded2)
    assert len(bundle2.tasks) == 0
    assert len(bundle2.cached_verdicts) == 4

    # Mutating prose text invalidates ONLY that sentence's cache key
    project.document.sections[0].paragraphs[0].sentences[
        1
    ].text = "Edited prose sentence that should invalidate cache."
    bundle3 = prepare_judge_tasks(project, passes=["J1"], model="mock", cache=reloaded2)
    assert [t.node_id for t in bundle3.tasks] == ["need-calc"]
    assert len(bundle3.cached_verdicts) == 3

    # Clearing cache removes disk file and entries
    reloaded2.clear()
    assert len(reloaded2) == 0
    assert not cache_file.exists()


# ---------------------------------------------------------------------------
# 5. Consensus Filtering (--agree 2 across 3 runs)
# ---------------------------------------------------------------------------


def test_agree_consensus_filtering_across_three_runs() -> None:
    project = _sample_project()
    bundle = prepare_judge_tasks(project, passes=["J5"])
    target_task = bundle.tasks[0]

    # 3 simulated runs:
    # - S05 on ms-measure appears in 3/3 runs -> KEEP
    # - S08 on need-calc appears in 2/3 runs -> KEEP
    # - S10 on ms-measure appears in 1/3 runs -> DROP
    verdicts_3_runs = [
        JudgeVerdict(
            task_id=target_task.task_id,
            pass_name="J5",
            node_id=target_task.node_id,
            findings=[
                JudgeFindingItem(code="S05", node="ms-measure", message="vague claim"),
                JudgeFindingItem(code="S08", node="need-calc", message="hedge patch"),
                JudgeFindingItem(code="S10", node="ms-measure", message="fluke category error"),
            ],
        ),
        JudgeVerdict(
            task_id=target_task.task_id,
            pass_name="J5",
            node_id=target_task.node_id,
            findings=[
                JudgeFindingItem(code="S05", node="ms-measure", message="vague claim"),
                JudgeFindingItem(code="S08", node="need-calc", message="hedge patch"),
            ],
        ),
        JudgeVerdict(
            task_id=target_task.task_id,
            pass_name="J5",
            node_id=target_task.node_id,
            findings=[
                JudgeFindingItem(code="S05", node="ms-measure", message="vague claim"),
            ],
        ),
    ]

    report = apply_judge_verdicts(project, bundle, verdicts_3_runs, agree_min=2)
    kept = {(f.code, f.node) for f in report.findings}
    assert kept == {("S05", "ms-measure"), ("S08", "need-calc")}

    # Also test run_judge(..., agree=2, runs=3) with MockJudgeClient
    call_num = 0

    def flaky_responder(sys_p: str, usr_p: str) -> dict[str, Any]:
        nonlocal call_num
        call_num += 1
        # Only on p-need paragraph (first of 3 paragraphs in each run -> calls 1, 4, 7)
        if '"paragraph_id": "p-need"' in usr_p:
            run_idx = (call_num - 1) // 3
            items = [{"code": "S05", "node": "ms-measure", "message": "persistent vague"}]
            if run_idx == 0:
                items.append({"code": "S11", "node": "ms-measure", "message": "one-off list"})
            return {"findings": items}
        return {"findings": []}

    mock_client = MockJudgeClient(flaky_responder)
    consensus_report = run_judge(project, mock_client, passes=["J5"], agree=2, runs=3)
    assert [(f.code, f.node) for f in consensus_report.findings] == [("S05", "ms-measure")]


# ---------------------------------------------------------------------------
# 6. End-to-End run_judge and run_baseline with MockJudgeClient
# ---------------------------------------------------------------------------


def test_run_judge_and_run_baseline_end_to_end(tmp_path: Path) -> None:
    project = _sample_project()
    project.waivers.append(
        Waiver(node="need-calc", code="S08", why="Intentional qualifier.", by="human")
    )

    def responder(sys_p: str, usr_p: str) -> dict[str, Any]:
        if "Pass J1" in sys_p:
            if "Identifying spectra therefore requires" in usr_p:
                return {
                    "reconstructed_claim": "Identifying spectra requires theoretical m/z calculation for candidate peptides.",
                    "subject_topic": "Identifying spectra",
                    "stress_position_info": "candidate peptides",
                    "inferred_relation": "continues",  # conflicts with declared 'results' -> L03
                    "relation_rationale": "Reads like a continuation.",
                    "findings": [
                        {
                            "code": "L07",
                            "message": "Weak therefore connective",
                            "evidence": ["therefore"],
                        },
                        {
                            "code": "BOGUS99",
                            "message": "Hallucinated code should be ignored",
                            "evidence": [],
                        },
                    ],
                }
            return {
                "reconstructed_claim": "Mass spectrometers measure m/z ratios rather than bare mass.",
                "subject_topic": "Mass spectrometers",
                "stress_position_info": "bare mass",
                "inferred_relation": "opens",
                "relation_rationale": "First sentence.",
                "findings": [],
            }
        if "Pass J5" in sys_p and '"paragraph_id": "p-need"' in usr_p:
            return {
                "findings": [
                    {
                        "code": "S08",
                        "node": "need-calc",
                        "sentence": 2,
                        "message": "Bolted-on qualifier",
                        "evidence": ["therefore"],
                    }
                ]
            }
        if "Pass J4" in sys_p and '"paragraph_id": "p-need"' in usr_p:
            return {
                "findings": [
                    {
                        "code": "F01",
                        "node": "ms-measure",
                        "sentence": 1,
                        "message": "Contradicts ledger",
                        "evidence": ["f-mz"],
                    }
                ]
            }
        return {"findings": []}

    client = MockJudgeClient(responder)
    cache_path = tmp_path / "cache.json"
    report = run_judge(project, client, passes=["J1", "J4", "J5"], cache_path=cache_path)

    by_key = {(f.code, f.node): f for f in report.findings}
    assert ("L03", "need-calc") in by_key
    assert ("L07", "need-calc") in by_key
    assert ("F01", "ms-measure") in by_key
    assert by_key[("F01", "ms-measure")].severity == Severity.ERROR
    assert ("BOGUS99", "need-calc") not in by_key

    # Waiver applied to S08 on need-calc
    assert by_key[("S08", "need-calc")].waived is True
    assert report.has_errors is True

    # Re-running with same cache path should make zero LLM calls
    calls_before = len(client.calls)
    report_cached = run_judge(project, client, passes=["J1", "J4", "J5"], cache_path=cache_path)
    assert len(client.calls) == calls_before
    assert {(f.code, f.node) for f in report_cached.findings} == set(by_key.keys())

    # Baseline end-to-end
    baseline_client = MockJudgeClient(
        {
            "findings": [
                {
                    "code": "F01",
                    "node": "doc",
                    "sentence": 1,
                    "message": "Mass spectrometers measure m/z, not mass.",
                    "evidence": ["measure mass directly"],
                },
                {
                    "code": "INVALID_CODE",
                    "message": "Should be ignored",
                    "evidence": [],
                },
            ]
        }
    )
    base_report = run_baseline(
        text="Mass spectrometers measure mass directly. This tool parses FASTA.",
        facts=project.facts,
        glossary=project.glossary,
        client=baseline_client,
        node_id="case-1",
    )
    assert len(base_report.findings) == 1
    f0 = base_report.findings[0]
    assert f0.code == "F01"
    assert f0.severity == Severity.ERROR
    assert f0.source == "judge:baseline"
    assert f0.sentence == 1
    # Verify baseline prompt received facts, glossary, and fault catalog definitions
    sys_sent, usr_sent = baseline_client.calls[0]
    assert "F01 (contradicts-ledger" in sys_sent
    assert "S03 (claim-mismatch" in sys_sent
    assert "f-mz" in usr_sent
    assert "ProForma" in usr_sent


# ---------------------------------------------------------------------------
# 7. _extract_json Robustness
# ---------------------------------------------------------------------------


def test_extract_json_handles_raw_fenced_and_cli_envelopes() -> None:
    # Raw JSON
    assert _extract_json('{"findings": []}') == {"findings": []}

    # Fenced JSON surrounded by commentary
    fenced = 'Here is my analysis:\n```json\n{"findings": [{"code": "S05", "message": "vague"}]}\n```\nDone.'
    assert _extract_json(fenced)["findings"][0]["code"] == "S05"

    # Claude CLI envelope wrapping a fenced JSON string
    claude_env = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": '```json\n{"reconstructed_claim": "X does Y", "inferred_relation": "opens", "findings": []}\n```',
        }
    )
    extracted = _extract_json(claude_env)
    assert extracted["reconstructed_claim"] == "X does Y"
    assert extracted["inferred_relation"] == "opens"

    # Gemini CLI response envelope
    gemini_env = json.dumps({"response": '{"findings": [{"code": "L07", "message": "false so"}]}'})
    assert _extract_json(gemini_env)["findings"][0]["code"] == "L07"

    # OpenAI chat completion envelope
    openai_env = json.dumps(
        {
            "choices": [
                {"message": {"content": '{"findings": [{"code": "F03", "message": "universal"}]}'}}
            ]
        }
    )
    assert _extract_json(openai_env)["findings"][0]["code"] == "F03"

    # Error envelope raises ValueError
    with pytest.raises(ValueError):
        _extract_json(json.dumps({"type": "result", "is_error": True, "result": "quota exceeded"}))

    # Non-JSON text raises ValueError
    with pytest.raises(ValueError):
        _extract_json("No JSON anywhere here.")


# ---------------------------------------------------------------------------
# 8. Local Subscription CLI Clients, OpenAICompatClient, and Factory
# ---------------------------------------------------------------------------


def test_cli_clients_argument_construction_and_execution() -> None:
    # ClaudeCLIClient
    claude_stdout = json.dumps(
        {"type": "result", "subtype": "success", "result": '{"findings": []}'}
    )
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["claude"], returncode=0, stdout=claude_stdout, stderr=""
        )
        client = ClaudeCLIClient(model="sonnet")
        assert client.model_name == "claude:sonnet"
        res = client.complete_json("SYS", "USR")
        assert res == {"findings": []}

        cmd = mock_run.call_args.args[0]
        assert cmd[:4] == ["claude", "-p", "--output-format", "json"]
        assert "--model" in cmd and cmd[cmd.index("--model") + 1] == "sonnet"
        assert "--system-prompt" in cmd and cmd[cmd.index("--system-prompt") + 1] == "SYS"
        assert mock_run.call_args.kwargs["input"] == "USR"

    # CodexCLIClient
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["codex"], returncode=0, stdout='{"findings": []}', stderr=""
        )
        client_codex = CodexCLIClient(model="o3")
        assert client_codex.model_name == "codex:o3"
        assert client_codex.complete_json("SYS", "USR") == {"findings": []}

        cmd = mock_run.call_args.args[0]
        assert cmd[:2] == ["codex", "exec"]
        assert "--model" in cmd and cmd[cmd.index("--model") + 1] == "o3"
        assert cmd[-1] == "-"
        assert "SYS" in mock_run.call_args.kwargs["input"]
        assert "USR" in mock_run.call_args.kwargs["input"]

    # GeminiCLIClient
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["gemini"], returncode=0, stdout='```json\n{"findings": []}\n```', stderr=""
        )
        client_gem = GeminiCLIClient(model="gemini-2.5-pro")
        assert client_gem.model_name == "gemini:gemini-2.5-pro"
        assert client_gem.complete_json("SYS", "USR") == {"findings": []}

        cmd = mock_run.call_args.args[0]
        assert cmd[0] == "gemini"
        assert cmd[1] == "-p"
        assert "SYS" in cmd[2] and "USR" in cmd[2]
        assert "--model" in cmd and cmd[cmd.index("--model") + 1] == "gemini-2.5-pro"

    # Non-zero exit code raises RuntimeError
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["claude"], returncode=1, stdout="", stderr="not logged in"
        )
        with pytest.raises(RuntimeError, match="not logged in"):
            ClaudeCLIClient().complete_json("SYS", "USR")


def test_openai_compat_client_and_factory() -> None:
    resp_body = json.dumps(
        {
            "choices": [
                {"message": {"content": '{"findings": [{"code": "S05", "message": "vague"}]}'}}
            ]
        }
    ).encode("utf-8")

    fake_resp = MagicMock()
    fake_resp.__enter__.return_value = io.BytesIO(resp_body)
    fake_resp.__exit__.return_value = False

    with patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
        client = OpenAICompatClient(
            model="qwen2.5",
            base_url="http://localhost:11434/v1/",
            api_key="test-key",
            provider_name="ollama",
        )
        assert client.model_name == "ollama:qwen2.5"
        out = client.complete_json("SYS", "USR")
        assert out["findings"][0]["code"] == "S05"

        req = mock_open.call_args.args[0]
        assert req.full_url == "http://localhost:11434/v1/chat/completions"
        assert req.get_header("Authorization") == "Bearer test-key"
        sent_body = json.loads(req.data.decode("utf-8"))
        assert sent_body["model"] == "qwen2.5"
        assert sent_body["messages"][0]["content"] == "SYS"
        assert sent_body["messages"][1]["content"] == "USR"

    # detect_available_cli_providers + create_client
    with patch(
        "shutil.which", side_effect=lambda name: "/usr/bin/gemini" if name == "gemini" else None
    ):
        assert detect_available_cli_providers() == ["gemini"]
        auto_client = create_client("auto")
        assert isinstance(auto_client, GeminiCLIClient)

    assert isinstance(create_client("ollama"), OpenAICompatClient)
    assert isinstance(create_client("claude", model="opus"), ClaudeCLIClient)
    with pytest.raises(ValueError):
        create_client("nonexistent-provider")
