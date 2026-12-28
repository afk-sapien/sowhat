"""Tests for deterministic checks, config, graph, waivers, and external adapters."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.run import load_eval_cases  # noqa: E402
from sowhat.checks import (  # noqa: E402
    apply_waivers,
    collect_prefilter_candidates,
    run_deterministic_checks,
)
from sowhat.config import SowhatConfig, load_config  # noqa: E402
from sowhat.external import run_external_checks, run_slopguard, run_vale  # noqa: E402
from sowhat.facts import (  # noqa: E402
    Fact,
    FactValueRange,
    GlossaryEntry,
    VerificationRecord,
    Verifier,
    Waiver,
    hash_text,
)
from sowhat.faults import Severity  # noqa: E402
from sowhat.graph import DocumentGraph  # noqa: E402
from sowhat.load import load_project  # noqa: E402
from sowhat.model import (  # noqa: E402
    Budget,
    Document,
    Link,
    Paragraph,
    Project,
    Relation,
    Section,
    Sentence,
)


def _sent(
    sid: str,
    text: str,
    *,
    claim: str | None = None,
    adds: str = "Adds a concrete proposition.",
    to: str = "parent",
    rel: Relation = Relation.OPENS,
    why: str = "Establishes the point clearly.",
    facts: list[str] | None = None,
    cites: list[str] | None = None,
    defines: list[str] | None = None,
    also: list[Link] | None = None,
) -> Sentence:
    return Sentence(
        id=sid,
        text=text,
        claim=claim or text,
        adds=adds,
        link=Link(to=to, rel=rel, why=why),
        also=also or [],
        facts=facts or [],
        cites=cites or [],
        defines=defines or [],
    )


def _para(
    pid: str,
    sentences: list[Sentence],
    *,
    claim: str = "This paragraph states a clear testable proposition.",
    to: str = "parent",
    rel: Relation = Relation.OPENS,
    why: str = "Develops the section claim.",
    role: str | None = None,
    budget: Budget | None = None,
) -> Paragraph:
    return Paragraph(
        id=pid,
        role=role,
        claim=claim,
        link=Link(to=to, rel=rel, why=why),
        budget=budget,
        sentences=sentences,
    )


def _sec(
    sec_id: str,
    heading: str,
    paragraphs: list[Paragraph] | None = None,
    *,
    sections: list[Section] | None = None,
    claim: str = "This section advances the main argument.",
    to: str = "parent",
    rel: Relation = Relation.OPENS,
    why: str = "Contributes directly to the takeaway.",
    budget: Budget | None = None,
) -> Section:
    return Section(
        id=sec_id,
        heading=heading,
        claim=claim,
        link=Link(to=to, rel=rel, why=why),
        budget=budget,
        paragraphs=paragraphs or [],
        sections=sections or [],
    )


def _project(
    sections: list[Section],
    *,
    doc_id: str = "doc",
    schema_name: str | None = None,
    audience: str = "Computational scientists.",
    takeaway: str = "The library solves the target problem reliably.",
    budget: Budget | None = None,
    facts: list[Fact] | None = None,
    glossary: list[GlossaryEntry] | None = None,
    waivers: list[Waiver] | None = None,
    verified: list[VerificationRecord] | None = None,
) -> Project:
    doc = Document(
        id=doc_id,
        schema=schema_name,
        audience=audience,
        takeaway=takeaway,
        budget=budget,
        sections=sections,
    )
    return Project(
        document=doc,
        facts=facts or [],
        glossary=glossary or [],
        waivers=waivers or [],
        verified=verified or [],
    )


# --- Config tests ---


def test_load_config_defaults_and_toml(tmp_path: Path) -> None:
    default_cfg = load_config(None)
    assert default_cfg.max_reach == 4
    assert default_cfg.max_weak_chain == 2
    assert default_cfg.max_list_items == 5
    assert default_cfg.max_sentence_share == pytest.approx(0.55)
    assert default_cfg.min_paragraph_sentences_for_share == 3
    assert default_cfg.feature_tour_min_run == 4
    assert default_cfg.external_vale is True
    assert default_cfg.external_slopguard is True
    assert load_config(tmp_path) == default_cfg

    (tmp_path / "sowhat.toml").write_text(
        """
max_reach = 3
banned_punctuation = ["em-dash", ";"]

[checks]
max_weak_chain = 1
max_list_items = 4

[severity]
l10 = "error"
P10 = "info"

[external]
vale = false
slopguard = false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)
    assert cfg.max_reach == 3
    assert cfg.max_weak_chain == 1
    assert cfg.max_list_items == 4
    assert cfg.banned_punctuation == ["em-dash", ";"]
    assert cfg.severity_for("L10") == Severity.ERROR
    assert cfg.severity_for("P10") == Severity.INFO
    assert cfg.severity_for("S16") == Severity.WARN
    assert cfg.external_vale is False
    assert cfg.external_slopguard is False


def test_config_rejects_unknown_severity_override_code() -> None:
    with pytest.raises(KeyError):
        SowhatConfig(severity_overrides={"Z99": Severity.ERROR})


# --- Graph tests ---


def test_document_graph_indexing_reach_adjacency_and_weak_runs() -> None:
    p1 = _para(
        "p1",
        [
            _sent("s0", "First sentence.", to="parent", rel=Relation.OPENS),
            _sent("s1", "Second sentence.", to="s0", rel=Relation.ELABORATES),
            _sent("s2", "Third sentence.", to="s1", rel=Relation.CONTINUES),
            _sent("s3", "Fourth sentence.", to="s2", rel=Relation.CONTINUES),
            _sent(
                "s4",
                "Fifth sentence.",
                to="s0",
                rel=Relation.RESULTS,
                also=[Link(to="s1", rel=Relation.SUPPORTS, why="Also supports s1.")],
            ),
        ],
    )
    doc = Document(
        id="doc",
        audience="Engineers.",
        takeaway="Graph indexing works.",
        sections=[_sec("sec1", "Summary", [p1])],
    )
    graph = DocumentGraph(doc)

    assert graph.duplicate_ids == []
    assert [s.id for s in graph.sentences] == ["s0", "s1", "s2", "s3", "s4"]
    assert graph.sentence_index("s4") == 4
    assert graph.sentence_index("p1") is None
    assert len(graph.siblings_of("s2")) == 5

    s4_entry = graph.get("s4")
    assert s4_entry is not None
    assert graph.reach_distance(s4_entry, "s0") == 4
    assert graph.reach_distance(s4_entry, "s3") == 1
    assert graph.reach_distance(s4_entry, "s4") == 0
    assert graph.reach_distance(s4_entry, "sec1") is None

    # Adjacency
    assert [t for t, _ in graph.outgoing["s4"]] == ["s0", "s1"]
    assert any(src == "s4" for src, _ in graph.incoming["s0"])

    # Weak runs
    runs = graph.weak_runs(min_length=3)
    assert len(runs) == 1
    assert [e.id for e in runs[0].entries] == ["s1", "s2", "s3"]


# --- Structure checks (L01, L10, D01, X01, D03) ---


def test_structure_checks_links_duplicates_reach_and_reader() -> None:
    p1 = _para(
        "p1",
        [
            _sent("s0", "First sentence.", to="missing", rel=Relation.OPENS),
            _sent("s1", "Second sentence.", to="parent", rel=Relation.ELABORATES),
            _sent("s2", "Third sentence.", to="s3", rel=Relation.SUPPORTS),
            _sent("s3", "Fourth sentence.", to="ghost", rel=Relation.RESULTS),
            _sent("s4", "Fifth sentence.", to="s0", rel=Relation.RESULTS),
            _sent("s5", "Sixth sentence.", to="s0", rel=Relation.RESULTS),
            _sent("s1", "Duplicate ID sentence.", to="s5", rel=Relation.SUPPORTS),
        ],
    )
    proj = _project(
        [_sec("sec1", "Summary", [p1])],
        audience="   ",
        takeaway="TBD",
    )
    report = run_deterministic_checks(proj, config=SowhatConfig(max_reach=4))
    codes_by_node = {(f.code, f.node) for f in report.findings}

    assert ("L01", "s0") in codes_by_node  # first node not linking to parent
    assert ("L01", "s1") in codes_by_node  # later node linking to parent + duplicate ID
    assert ("L01", "s2") in codes_by_node  # forward target s3
    assert ("L01", "s3") in codes_by_node  # dangling target ghost
    assert ("L10", "s5") in codes_by_node  # reach 5 > max_reach 4
    assert ("L10", "s4") not in codes_by_node  # reach 4 == max_reach 4
    assert ("D01", "doc") in codes_by_node


def test_structure_schema_checks_x01_and_d03() -> None:
    p_bad_role = _para(
        "p1",
        [_sent("s0", "The software computes exact masses.")],
        role="api-reference",
    )
    p_ok = _para(
        "p2",
        [_sent("s1", "Researchers face incompatible file formats.")],
        role="problem",
    )
    # Statement of need placed BEFORE Summary (D03), bad role in Summary (D03),
    # and remaining joss-paper required sections absent (X01).
    proj = _project(
        [
            _sec("need", "Statement of need", [p_ok], to="parent", rel=Relation.OPENS),
            _sec("summary", "Summary", [p_bad_role], to="need", rel=Relation.ANSWERS),
        ],
        schema_name="joss-paper",
    )
    report = run_deterministic_checks(proj)
    codes = {f.code for f in report.findings}
    assert "X01" in codes
    assert ("D03", "summary") in {(f.code, f.node) for f in report.findings}
    assert ("D03", "p1") in {(f.code, f.node) for f in report.findings}
    assert "D04" in codes  # below joss-paper 750-word minimum


def test_worked_example_triggers_expected_joss_schema_checks() -> None:
    proj = load_project(REPO_ROOT / "examples" / "latticekit")
    report = run_deterministic_checks(proj)
    codes = {f.code for f in report.findings}
    # latticekit example only contains Summary so far -> missing sections + under doc budget
    assert "X01" in codes
    assert "D04" in codes
    # Summary itself is clean: no sentence/link/paragraph faults
    assert not any(f.code[0] in {"S", "L", "P", "F"} for f in report.findings)


# --- Graph checks (L05, L11, P05, X02) ---


def test_graph_checks_l05_l11_p05_x02() -> None:
    # Unanswered raise + weak chain of 3 + mode-switch
    p1 = _para(
        "p1",
        [
            _sent("s0", "Context sentence.", to="parent", rel=Relation.OPENS),
            _sent("s1", "Raises a question.", to="s0", rel=Relation.RAISES),
            _sent("s2", "Elaborates only.", to="s1", rel=Relation.ELABORATES),
            _sent("s3", "Continues feature A.", to="s2", rel=Relation.CONTINUES),
            _sent("s4", "Continues feature B.", to="s3", rel=Relation.CONTINUES),
        ],
    )
    proj = _project([_sec("sec1", "Summary", [p1])])
    report = run_deterministic_checks(proj)
    pairs = {(f.code, f.node) for f in report.findings}
    assert ("L05", "s1") in pairs
    assert ("L11", "s4") in pairs
    assert ("P05", "p1") in pairs

    # Raise answered in immediately following paragraph should NOT trigger L05
    p_raise = _para(
        "p-raise",
        [
            _sent("r0", "Context.", to="parent", rel=Relation.OPENS),
            _sent("r1", "Problem statement.", to="r0", rel=Relation.RAISES),
        ],
    )
    p_ans = _para(
        "p-ans",
        [_sent("a0", "Solution statement.", to="parent", rel=Relation.OPENS)],
        to="p-raise",
        rel=Relation.ANSWERS,
    )
    proj_answered = _project([_sec("sec1", "Summary", [p_raise, p_ans])])
    rep_answered = run_deterministic_checks(proj_answered)
    assert not any(f.code == "L05" for f in rep_answered.findings)

    # Feature tour via 4 consecutive `continues` paragraphs
    paras = [
        _para("fp0", [_sent("fs0", "Module zero computes A.")], to="parent", rel=Relation.OPENS),
        _para("fp1", [_sent("fs1", "Module one computes B.")], to="fp0", rel=Relation.CONTINUES),
        _para("fp2", [_sent("fs2", "Module two computes C.")], to="fp1", rel=Relation.CONTINUES),
        _para("fp3", [_sent("fs3", "Module three computes D.")], to="fp2", rel=Relation.CONTINUES),
        _para("fp4", [_sent("fs4", "Module four computes E.")], to="fp3", rel=Relation.CONTINUES),
    ]
    proj_tour = _project([_sec("tour", "Design", paras)])
    rep_tour = run_deterministic_checks(proj_tour)
    assert ("X02", "tour") in {(f.code, f.node) for f in rep_tour.findings}


# --- Budget checks (P10, X07, D04) ---


def test_budget_checks_p10_x07_d04() -> None:
    p_dominant = _para(
        "p1",
        [
            _sent("s0", "Short opener here.", to="parent", rel=Relation.OPENS),
            _sent(
                "s1",
                "This single sprawling sentence packs twenty five distinct words together "
                "so that it dominates well over half of the entire paragraph word count today.",
                to="s0",
                rel=Relation.SUPPORTS,
            ),
            _sent("s2", "Short closer here.", to="s1", rel=Relation.RESULTS),
        ],
        budget=Budget(max_words=20),
    )
    sub = _sec(
        "sub1",
        "Sub",
        [
            _para(
                "p-sub",
                [_sent("ss0", "Nested subsection words count toward parent section budget.")],
            )
        ],
    )
    proj = _project(
        [_sec("sec1", "Summary", [p_dominant], sections=[sub], budget=Budget(max_words=25))],
        budget=Budget(max_words=30),
    )
    report = run_deterministic_checks(proj)
    p10_findings = [f for f in report.findings if f.code == "P10" and f.node == "p1"]
    assert len(p10_findings) == 2  # both max_words and dominant sentence share
    assert ("X07", "sec1") in {(f.code, f.node) for f in report.findings}
    assert ("D04", "doc") in {(f.code, f.node) for f in report.findings}


# --- Terminology checks (S16, X09, S15, S17 prefilter) ---


def test_terms_checks_s16_x09_s15_and_s17_prefilter() -> None:
    p_sec1 = _para(
        "p1",
        [
            _sent(
                "s0",
                "Analysts compute mass-to-charge ratio (m/z) and isotope composition from ProForma.",
                to="parent",
                rel=Relation.OPENS,
            ),
            _sent(
                "s1",
                "Later they repeat mass-to-charge ratio (m/z) without needing defines.",
                to="s0",
                rel=Relation.SUPPORTS,
            ),
        ],
    )
    p_sec2 = _para(
        "p2",
        [
            _sent(
                "s2",
                "ProForma is defined only here, and it tracks isotope labels incorrectly.",
                to="parent",
                rel=Relation.OPENS,
                defines=["ProForma"],
            ),
            _sent(
                "s3",
                "Unlike isotope labels, natural abundance varies by element.",
                to="s2",
                rel=Relation.CONTRASTS,
            ),
        ],
    )
    glossary = [
        GlossaryEntry(term="ProForma", definition="Standard sequence notation."),
        GlossaryEntry(
            term="isotope composition",
            definition="Natural isotope distribution.",
            not_the_same_as=["isotope labels"],
        ),
        GlossaryEntry(term="m/z", definition="Mass-to-charge ratio."),
    ]
    proj = _project(
        [
            _sec("sec1", "Summary", [p_sec1], to="parent", rel=Relation.OPENS),
            _sec("sec2", "Design", [p_sec2], to="sec1", rel=Relation.SUPPORTS),
        ],
        glossary=glossary,
    )
    report = run_deterministic_checks(proj)
    pairs = {(f.code, f.node) for f in report.findings}
    assert ("S16", "s1") in pairs  # parenthetical m/z defined twice without defines:
    assert ("X09", "sec1") in pairs  # ProForma used in sec1 before defined in sec2
    assert ("S15", "s2") in pairs  # isotope labels used in s2
    assert ("S15", "s3") not in pairs  # explicit contrast "Unlike isotope labels" is skipped

    # Drift needs both names. The phrase alone is correct use, and one sentence with both contrasts them.
    for text, drifts in [
        ("It records isotope labels.", False),
        ("It predicts isotope composition and records isotope labels.", False),
        ("It predicts isotope composition. It then reports the isotope labels.", True),
    ]:
        parts = [f"{t.rstrip('.')}." for t in text.split(". ")]
        sents = [
            _sent(f"d{i}", t, to="parent" if i == 0 else "d0", rel=Relation.OPENS)
            for i, t in enumerate(parts)
        ]
        section = _sec("sec1", "Summary", [_para("p1", sents)], to="parent", rel=Relation.OPENS)
        drift_report = run_deterministic_checks(_project([section], glossary=glossary))
        assert any(f.code == "S15" for f in drift_report.findings) is drifts, text

    # S17 prefilter on undefined glossary term
    p_undef = _para(
        "pu",
        [_sent("su0", "We model ProForma sequences directly in memory.")],
    )
    proj_undef = _project([_sec("sec1", "Summary", [p_undef])], glossary=[glossary[0]])
    assert not any(f.code == "S17" for f in run_deterministic_checks(proj_undef).findings)
    prefilters = collect_prefilter_candidates(proj_undef)
    assert any(f.code == "S17" and f.node == "su0" for f in prefilters)


# --- Surface checks (S11, S08, F03, Y02) and prefilters ---


def test_surface_checks_and_prefilters() -> None:
    p1 = _para(
        "p1",
        [
            _sent(
                "s0",
                "It parses fasta, mzml, mgf, proforma, csv, and tsv files—most often in batch.",
                to="parent",
                rel=Relation.OPENS,
            ),
            _sent(
                "s1",
                "The pipeline plays a crucial role and validation is performed before export.",
                to="s0",
                rel=Relation.CONTRASTS,
            ),
            _sent(
                "s2",
                "Engineers then debug this bookkeeping across every stage.",
                to="s1",
                rel=Relation.RESULTS,
                facts=["narrow-fact"],
            ),
        ],
        claim="Pipeline summary",
    )
    proj = _project(
        [_sec("sec1", "Summary", [p1])],
        facts=[
            Fact(
                id="narrow-fact",
                statement="Stage 1 parses files.",
                source="docs",
                scope="stage 1 only",
                verified_by=Verifier.HUMAN,
            )
        ],
    )
    cfg = SowhatConfig(banned_punctuation=["em-dash"])
    det = run_deterministic_checks(proj, config=cfg)
    det_pairs = {(f.code, f.node) for f in det.findings}
    assert ("S11", "s0") not in det_pairs  # S11 is prefilter-only (confirmed by J5)
    assert ("S08", "s0") in det_pairs
    assert ("Y02", "s0") in det_pairs
    assert ("F03", "s2") in det_pairs

    prefilters = collect_prefilter_candidates(proj, config=cfg)
    pf_pairs = {(f.code, f.node) for f in prefilters}
    assert ("S11", "s0") in pf_pairs
    assert ("P01", "p1") in pf_pairs
    assert ("S05", "s1") in pf_pairs
    assert ("S14", "s1") in pf_pairs
    assert ("L08", "s1") in pf_pairs
    assert ("S09", "s2") in pf_pairs
    assert ("L07", "s2") in pf_pairs


# --- Ledger checks (F07, F05, F06, F02 prefilter) ---


def test_ledger_checks_f07_f05_f06_and_f02() -> None:
    s0_text = "A paper must be 500 to 1,500 words [@joss-guide]."
    s1_text = "The engine uses 4 threads by default."
    s2_text = "The solver is 10x faster than baselines on benchmark grids."
    p1 = _para(
        "p1",
        [
            _sent(
                "s0",
                s0_text,
                to="parent",
                rel=Relation.OPENS,
                facts=["joss-length", "agent-fact", "missing-fact"],
                cites=["joss-guide"],
            ),
            _sent(
                "s1",
                s1_text,
                to="s0",
                rel=Relation.SUPPORTS,
                facts=["exact-threads"],
                cites=["docs"],
            ),
            _sent("s2", s2_text, to="s1", rel=Relation.RESULTS),
        ],
    )
    facts = [
        Fact(
            id="joss-length",
            statement="A JOSS paper should be 750 to 1750 words.",
            source="joss",
            value=FactValueRange(min=750, max=1750),
            verified_by=Verifier.HUMAN,
        ),
        Fact(
            id="agent-fact",
            statement="Drafted by agent.",
            source="notes",
            verified_by=Verifier.AGENT,
        ),
        Fact(
            id="exact-threads",
            statement="Default worker count is 8.",
            source="code",
            value=8,
            verified_by=Verifier.HUMAN,
        ),
    ]
    verified = [
        VerificationRecord(
            node="s0",
            text_hash=hash_text("Old sentence text before edit."),
            cites=["joss-guide"],
            by="alice",
        ),
        VerificationRecord(
            node="s1",
            text_hash=hash_text(s1_text),
            cites=["docs"],
            by="alice",
        ),
    ]
    proj = _project([_sec("sec1", "Summary", [p1])], facts=facts, verified=verified)
    report = run_deterministic_checks(proj)
    pairs = {(f.code, f.node) for f in report.findings}
    assert ("F05", "s0") in pairs
    assert ("F05", "s1") not in pairs  # hash still matches
    assert ("F06", "s0") in pairs  # 500..1500 != 750..1750
    assert ("F06", "s1") in pairs  # 4 != 8
    f07_s0 = [f for f in report.findings if f.code == "F07" and f.node == "s0"]
    assert len(f07_s0) == 2  # agent-fact + missing-fact

    pf = collect_prefilter_candidates(proj)
    assert any(f.code == "F02" and f.node == "s2" for f in pf)


# --- Waivers, filters, and repetition prefilters ---


def test_waivers_and_filtering() -> None:
    p1 = _para(
        "p1",
        [
            _sent(
                "s0",
                "It seamlessly parses inputs, most often at startup.",
                to="parent",
                rel=Relation.OPENS,
            )
        ],
    )
    proj = _project(
        [_sec("sec1", "Summary", [p1])],
        waivers=[Waiver(node="s0", code="y09", why="Accepted phrasing.", by="human")],
    )
    report = run_deterministic_checks(proj)
    assert any(f.code == "Y09" and f.waived for f in report.findings)
    assert any(f.code == "S08" and not f.waived for f in report.findings)
    assert [f.code for f in report.active_findings] == ["S08"]

    # apply_waivers works standalone without mutating original
    raw = run_deterministic_checks(_project([_sec("sec1", "Summary", [p1])]))
    waived = apply_waivers(raw, [Waiver(node="s0", code="S08", why="OK", by="human")])
    assert not any(f.waived for f in raw.findings)
    assert any(f.code == "S08" and f.waived for f in waived.findings)

    # levels & only filters
    only_s08 = run_deterministic_checks(proj, only={"S08"})
    assert [f.code for f in only_s08.findings] == ["S08"]
    only_l = run_deterministic_checks(proj, levels={"L"})
    assert only_l.findings == []


def test_repetition_prefilters_l04_p07_x05_x06() -> None:
    p1 = _para(
        "p1",
        [
            _sent(
                "s0",
                "Our GPU kernel accelerates matrix factorizations rapidly.",
                claim="GPU acceleration speeds up factorizations.",
                to="parent",
                rel=Relation.OPENS,
                why="Opens the section.",
            )
        ],
        claim="Immutable objects simplify parallel caching.",
    )
    p2 = _para(
        "p2",
        [
            _sent(
                "s1",
                "Immutable objects simplify parallel caching across threads.",
                to="parent",
                rel=Relation.OPENS,
            )
        ],
        claim="Immutable objects simplify parallel caching.",
    )
    proj = _project(
        [
            _sec("summary", "Summary", [p1], claim="GPU acceleration speeds up workloads."),
            _sec(
                "design",
                "Software design",
                [p2],
                claim="Immutable cache layers prevent threading races.",
                to="summary",
                rel=Relation.SUPPORTS,
            ),
        ]
    )
    pf = collect_prefilter_candidates(proj)
    codes = {f.code for f in pf}
    assert "L04" in codes
    assert "P07" in codes
    assert "X05" in codes
    assert "X06" in codes


# --- External adapters (Vale & slop-guard) ---


def test_external_adapters_absent_binaries_return_empty() -> None:
    proj = _project([_sec("sec1", "Summary", [_para("p1", [_sent("s0", "Clean prose.")])])])
    cfg = SowhatConfig()
    with patch("shutil.which", return_value=None):
        assert run_vale(proj, cfg) == []
        assert run_slopguard(proj, cfg) == []
        assert run_external_checks(proj, cfg) == []


def test_external_adapters_mocked_subprocess_mapping() -> None:
    p1 = _para(
        "p1",
        [
            _sent("s0", "First clean sentence here.", to="parent", rel=Relation.OPENS),
            _sent(
                "s1",
                "It is worth noting that we delve into a truly transformative pipeline.",
                to="s0",
                rel=Relation.SUPPORTS,
            ),
        ],
    )
    proj = _project([_sec("sec1", "Summary", [p1])])
    cfg = SowhatConfig()

    # In render_markdown(sembr=True):
    # line 1: "# Summary"
    # line 2: ""
    # line 3: "First clean sentence here." (s0)
    # line 4: "It is worth noting that we delve into a truly transformative pipeline." (s1)
    vale_payload = {
        "document.md": [
            {
                "Check": "Style.Signposting",
                "Message": "Avoid signposting phrase 'It is worth noting'.",
                "Line": 4,
                "Span": [1, 18],
                "Match": "It is worth noting",
                "Severity": "warning",
            },
            {
                "Check": "Style.Intensifier",
                "Message": "Avoid intensifier 'truly'.",
                "Line": 4,
                "Span": [41, 46],
                "Match": "truly",
                "Severity": "suggestion",
            },
        ]
    }
    slop_payload = {
        "findings": [
            {
                "rule": "stock-phrase",
                "message": "Overused stock phrase 'delve into'.",
                "line": 4,
                "column": 28,
                "match": "delve into",
            },
            {
                "rule": "promotional-tone",
                "message": "Promotional adjective 'transformative'.",
                "line": 4,
                "column": 47,
                "match": "transformative",
            },
        ]
    }

    def _fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"vale", "slop-guard"} else None

    def _fake_run(cmd: list[str], **_kwargs) -> subprocess.CompletedProcess[str]:
        if "vale" in cmd[0]:
            return subprocess.CompletedProcess(cmd, 1, stdout=json.dumps(vale_payload), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(slop_payload), stderr="")

    with (
        patch("shutil.which", side_effect=_fake_which),
        patch("subprocess.run", side_effect=_fake_run),
    ):
        report = run_deterministic_checks(proj, config=cfg, run_external=True)

    ext = [f for f in report.findings if f.source in {"vale", "slop-guard"}]
    assert {(f.code, f.node, f.sentence, f.source) for f in ext} == {
        ("Y05", "s1", 1, "vale"),
        ("Y06", "s1", 1, "vale"),
        ("Y01", "s1", 1, "slop-guard"),
        ("Y09", "s1", 1, "slop-guard"),
    }


# --- Eval suite verification: 0 FP on all 14 clean cases + deterministic seed recall ---


def test_eval_suite_zero_false_positives_on_clean_and_hits_deterministic_seeds() -> None:
    fault_cases, clean_cases = load_eval_cases()
    assert len(clean_cases) == 14

    for rc in clean_cases:
        assert rc.project is not None
        report = run_deterministic_checks(rc.project)
        assert report.active_findings == [], (
            f"Unexpected false positive(s) on clean case {rc.case.id!r}:\n{report.to_text()}"
        )

    by_id = {rc.case.id: rc for rc in fault_cases}
    expected_deterministic_hits: dict[str, set[tuple[str, str]]] = {
        "ignored-setup": {("P05", "p1")},
        "double-define": {("S16", "s3")},
        "feature-tour": {("X02", "design"), ("X07", "design")},
        "triple-list": {("X03", "need"), ("X03", "design")},
        "hedge-patch": {("S08", "s0")},
        "bad-closer": {("S15", "s3")},
        "overclaim": {("F03", "s1")},
    }
    for case_id, must_hit in expected_deterministic_hits.items():
        rc = by_id[case_id]
        assert rc.project is not None
        report = run_deterministic_checks(rc.project)
        actual = {(f.code, f.node) for f in report.active_findings}
        assert must_hit.issubset(actual), (
            f"Case {case_id!r} missed expected deterministic hit(s) {must_hit - actual}; "
            f"got {actual}"
        )

    # S11 is verified via prefilter nomination on eight-item-list
    eight_pf = collect_prefilter_candidates(by_id["eight-item-list"].project)  # type: ignore[arg-type]
    assert ("S11", "s0") in {(f.code, f.node) for f in eight_pf}


def test_todo_links_skipped_in_graph_checks_and_builtin_style_rules() -> None:
    # Unannotated imported links (why='TODO: ...') should not fire L11/P05/X02
    p_todo = _para(
        "p-todo",
        [
            _sent("t0", "First sentence.", to="parent", rel=Relation.OPENS, why="TODO: specify"),
            _sent("t1", "Second sentence.", to="t0", rel=Relation.CONTINUES, why="TODO: specify"),
            _sent("t2", "Third sentence.", to="t1", rel=Relation.CONTINUES, why="TODO: specify"),
            _sent("t3", "Fourth sentence.", to="t2", rel=Relation.CONTINUES, why="TODO: specify"),
        ],
    )
    rep_todo = run_deterministic_checks(_project([_sec("sec1", "Summary", [p_todo])]))
    assert not any(f.code in {"L11", "P05", "X02"} for f in rep_todo.findings)

    # Built-in style rules catch Y01, Y03, Y05, Y06, Y09, Y10
    p_slop = _para(
        "p-slop",
        [
            _sent(
                "y0",
                "In this section, we delve into a seamless, truly transformative tool.",
                to="parent",
                rel=Relation.OPENS,
            ),
            _sent(
                "y1",
                "It is worth noting that it is not just a parser, but a complete platform.",
                to="y0",
                rel=Relation.SUPPORTS,
            ),
        ],
    )
    rep_slop = run_deterministic_checks(_project([_sec("sec1", "Summary", [p_slop])]))
    codes = {f.code for f in rep_slop.findings}
    assert {"Y01", "Y03", "Y05", "Y06", "Y09", "Y10"} <= codes
