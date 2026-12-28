"""Offline checks on the style examples and their scorer. Makes no model calls."""

from collections import Counter

from evals.style.run import format_results, load_examples
from sowhat.judge.protocol import prepare_judge_tasks
from sowhat.report import Report


def test_every_style_fault_has_flagged_and_near_miss_examples() -> None:
    examples = load_examples()
    assert len({ex.id for ex in examples}) == len(examples)
    counts = Counter((ex.code, ex.flag) for ex in examples)
    assert counts == {
        ("S18", True): 2,
        ("S18", False): 2,
        ("S19", True): 3,
        ("S19", False): 3,
        ("S20", True): 3,
        ("S20", False): 3,
        ("D05", True): 2,
        ("D05", False): 2,
        ("S01", True): 6,
        ("S01", False): 4,
    }


def test_examples_import_as_written_and_reach_their_pass() -> None:
    pass_for = {"S01": "J2", "S18": "J8", "S19": "J9", "S20": "J10", "D05": "J11"}
    for ex in load_examples():
        project = ex.project()
        paragraph = project.document.sections[0].paragraphs[0]
        assert [s.text for s in paragraph.sentences] == ex.sentences, ex.id
        if ex.claim is not None:
            assert paragraph.claim == ex.claim
        tasks = prepare_judge_tasks(project, passes=ex.passes).tasks
        assert pass_for[ex.code] in {t.pass_name for t in tasks}, ex.id


def test_scorer_counts_silence_as_a_miss() -> None:
    text = format_results((ex, Report(findings=[])) for ex in load_examples())
    assert "S18 (misleading-grouping): caught 0/2, flagged 0/2 near misses" in text
    assert "WRONG grouping-weather: nothing" in text
    assert "ok    grouping-weather-ok: nothing" in text
