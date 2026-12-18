"""Tests for the sowhat fault catalog."""

import pytest

from sowhat.faults import (
    CATALOG,
    FaultLevel,
    Severity,
    all_faults,
    faults_by_level,
    get_fault,
    render_catalog_markdown,
)


def test_catalog_completeness() -> None:
    faults = all_faults()
    assert len(faults) == 70
    assert len(CATALOG) == 70
    assert len(faults_by_level(FaultLevel.SENTENCE)) == 17
    assert len(faults_by_level(FaultLevel.LINK)) == 11
    assert len(faults_by_level(FaultLevel.PARAGRAPH)) == 11
    assert len(faults_by_level(FaultLevel.SECTION)) == 10
    assert len(faults_by_level(FaultLevel.DOCUMENT)) == 4
    assert len(faults_by_level(FaultLevel.FACT)) == 7
    assert len(faults_by_level(FaultLevel.STYLE)) == 10


def test_default_severities() -> None:
    for spec in all_faults():
        if spec.level == FaultLevel.FACT or spec.code == "L01":
            assert spec.default_severity == Severity.ERROR
        elif spec.code == "X06":
            assert spec.default_severity == Severity.INFO
        else:
            assert spec.default_severity == Severity.WARN


def test_get_fault_case_insensitive_and_missing() -> None:
    assert get_fault("s02").name == "restates"
    assert get_fault("F01").default_severity == Severity.ERROR
    with pytest.raises(KeyError):
        get_fault("Z99")


def test_render_catalog_markdown() -> None:
    md = render_catalog_markdown()
    assert "| S01 | no-job |" in md
    assert "| Y10 | meta-commentary |" in md
