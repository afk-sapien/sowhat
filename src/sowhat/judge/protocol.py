"""Prepare-apply judge protocol, strict J1 blindness, deterministic J1 comparator, and consensus."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from sowhat.config import load_config
from sowhat.facts import Fact
from sowhat.faults import CATALOG
from sowhat.judge.cache import JudgeCache, compute_cache_key
from sowhat.judge.prompts.templates import (
    PROMPT_VERSION,
    PromptSpec,
    build_j1_blind_reconstruction_prompt,
    build_j2_deletion_prompt,
    build_j3_novelty_prompt,
    build_j4_cross_section_prompt,
    build_j4_ledger_prompt,
    build_j5_close_reading_prompt,
    build_j6_rollup_prompt,
    build_j7_role_and_shape_prompt,
    build_j8_grouping_prompt,
    build_j9_reader_prompt,
    build_j10_register_prompt,
    build_j11_emphasis_prompt,
)
from sowhat.model import NodeStatus, Paragraph, ParagraphKind, Project, Section, Sentence
from sowhat.report import Finding, Report
from sowhat.schemas.loader import DocumentSchema, SectionSchema, load_schema

ALL_PASSES: tuple[str, ...] = tuple(f"J{i}" for i in range(1, 12))
SKELETON_PASSES: frozenset[str] = frozenset({"J3", "J4", "J6"})

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "not",
        "of",
        "on",
        "onto",
        "or",
        "shall",
        "so",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "was",
        "were",
        "which",
        "who",
        "whom",
        "whose",
        "will",
        "with",
        "also",
    }
)

# Near-synonym / non-conflicting relation pairs that do not constitute an L03 fault.
_COMPATIBLE_RELATIONS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({"elaborates", "continues"}),
        frozenset({"elaborates", "results"}),
        frozenset({"elaborates", "supports"}),
        frozenset({"results", "supports"}),
        frozenset({"contrasts", "limits"}),
        frozenset({"contrasts", "raises"}),
        frozenset({"contrasts", "supports"}),
        frozenset({"supports", "exemplifies"}),
    }
)

J1_CLAIM_OVERLAP_THRESHOLD = 0.20

# Reply fields that sowhat reads. The other fields in a schema only make the judge show its work.
_FIELDS_READ: dict[str, type] = {
    "findings": list,
    "reconstructed_claim": str,
    "inferred_relation": str,
    "groupings": list,
    "reader_test": list,
}


def check_reply(schema: dict[str, Any], data: Any) -> None:
    """Raise ValueError when a judge reply lacks something sowhat needs to read from it."""
    if not isinstance(data, dict):
        raise ValueError("the reply is not a JSON object")
    for field, kind in _FIELDS_READ.items():
        if field not in schema.get("required", ["findings"]):
            continue
        value = data.get(field)
        if not isinstance(value, kind) or (isinstance(value, str) and not value.strip()):
            raise ValueError(f"the reply has no valid '{field}'")
    for entry in data["findings"]:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("code"), str)
            or not isinstance(entry.get("message"), str)
        ):
            raise ValueError("the reply has a finding without a code or message")


class JudgeFindingItem(BaseModel):
    """A single raw finding returned by a judge pass."""

    model_config = ConfigDict(extra="ignore")

    code: str
    node: str | None = None
    message: str
    evidence: list[str] = Field(default_factory=list)
    sentence: int | None = None


class JudgeTask(BaseModel):
    """A self-contained judge evaluation packet."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    pass_name: str
    node_id: str
    cache_key: str
    system_prompt: str
    user_prompt: str
    expected_json_schema: dict[str, Any]
    declared_context: dict[str, Any] = Field(default_factory=dict)

    def to_blind_payload(self) -> dict[str, Any]:
        """Serialize the task for an external/subagent judge, stripping declared_context."""
        return {
            "task_id": self.task_id,
            "pass_name": self.pass_name,
            "node_id": self.node_id,
            "cache_key": self.cache_key,
            "system_prompt": self.system_prompt,
            "user_prompt": self.user_prompt,
            "expected_json_schema": self.expected_json_schema,
        }


class ReaderTestItem(BaseModel):
    """J9's answer for one sentence: would the audience notice its deletion?"""

    model_config = ConfigDict(extra="ignore")

    node: str
    would_notice: bool


class JudgeVerdict(BaseModel):
    """Structured verdict produced by evaluating a JudgeTask."""

    model_config = ConfigDict(extra="ignore")

    task_id: str
    pass_name: str
    node_id: str
    findings: list[JudgeFindingItem] = Field(default_factory=list)
    reconstructed_claim: str | None = None
    inferred_relation: str | None = None
    reader_test: list[ReaderTestItem] = Field(default_factory=list)
    raw_response: str | None = None

    @classmethod
    def from_raw_dict(
        cls,
        task: JudgeTask,
        data: dict[str, Any],
        *,
        raw_response: str | None = None,
    ) -> JudgeVerdict:
        """Build a JudgeVerdict from a parsed LLM reply. Raises ValueError if it is not valid."""
        check_reply(task.expected_json_schema, data)
        items: list[JudgeFindingItem] = []
        for entry in data["findings"]:
            ev_raw = entry.get("evidence", [])
            if isinstance(ev_raw, str):
                evidence = [ev_raw]
            elif isinstance(ev_raw, list):
                evidence = [str(x) for x in ev_raw if x is not None]
            else:
                evidence = []
            node_val = entry.get("node")
            node = str(node_val) if isinstance(node_val, str) and node_val.strip() else None
            sent_val = entry.get("sentence")
            sentence = sent_val if isinstance(sent_val, int) else None
            items.append(
                JudgeFindingItem(
                    code=entry["code"].strip().upper(),
                    node=node,
                    message=entry["message"].strip(),
                    evidence=evidence,
                    sentence=sentence,
                )
            )

        groupings = data.get("groupings")
        outside = {
            entry.get("node")
            for entry in (groupings if isinstance(groupings, list) else [])
            if isinstance(entry, dict) and entry.get("known_from") == "outside"
        }
        for item in items:
            if item.code == "S18" and item.node in outside:
                item.message = f"Check this fact: {item.message}"

        reader_raw = data.get("reader_test")
        reader_test = [
            ReaderTestItem(node=entry["node"], would_notice=entry["would_notice"])
            for entry in (reader_raw if isinstance(reader_raw, list) else [])
            if isinstance(entry, dict)
            and isinstance(entry.get("node"), str)
            and isinstance(entry.get("would_notice"), bool)
        ]

        reconstructed = data.get("reconstructed_claim")
        inferred = data.get("inferred_relation")
        return cls(
            task_id=task.task_id,
            pass_name=task.pass_name,
            node_id=task.node_id,
            findings=items,
            reconstructed_claim=str(reconstructed).strip()
            if isinstance(reconstructed, str)
            else None,
            inferred_relation=str(inferred).strip().lower() if isinstance(inferred, str) else None,
            reader_test=reader_test,
            raw_response=raw_response,
        )


class JudgeTaskBundle(BaseModel):
    """Serializable bundle of pending judge tasks plus any cache-hit verdicts."""

    model_config = ConfigDict(extra="forbid")

    prompt_version: str = PROMPT_VERSION
    model: str = "subagent"
    tasks: list[JudgeTask] = Field(default_factory=list)
    cached_verdicts: list[JudgeVerdict] = Field(default_factory=list)
    cached_tasks: list[JudgeTask] = Field(default_factory=list)

    def to_blind_json(self, *, indent: int = 2) -> str:
        """Export pending tasks as deduplicated blind JSON (declared_context stripped)."""
        prompt_defs: dict[str, dict[str, Any]] = {}
        key_to_ref: dict[tuple[str, str, str], str] = {}
        pass_counters: dict[str, int] = defaultdict(int)
        slim_tasks: list[dict[str, Any]] = []

        for task in self.tasks:
            schema_key = json.dumps(task.expected_json_schema, sort_keys=True)
            sig = (task.pass_name, task.system_prompt, schema_key)
            ref = key_to_ref.get(sig)
            if ref is None:
                pass_counters[task.pass_name] += 1
                idx = pass_counters[task.pass_name]
                ref = task.pass_name if idx == 1 else f"{task.pass_name}_{idx}"
                key_to_ref[sig] = ref
                prompt_defs[ref] = {
                    "pass_name": task.pass_name,
                    "system_prompt": task.system_prompt,
                    "expected_json_schema": task.expected_json_schema,
                }
            slim_tasks.append(
                {
                    "task_id": task.task_id,
                    "pass_name": task.pass_name,
                    "prompt_ref": ref,
                    "node_id": task.node_id,
                    "cache_key": task.cache_key,
                    "user_prompt": task.user_prompt,
                }
            )

        payload = {
            "prompt_version": self.prompt_version,
            "model": self.model,
            "prompts": prompt_defs,
            "tasks": slim_tasks,
        }
        return json.dumps(payload, indent=indent, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Helpers for traversing projects and detecting skeleton (planned) nodes
# ---------------------------------------------------------------------------


def _iter_sections(sections: list[Section]) -> list[Section]:
    ordered: list[Section] = []
    for sec in sections:
        ordered.append(sec)
        if sec.sections:
            ordered.extend(_iter_sections(sec.sections))
    return ordered


def _is_sentence_planned(sent: Sentence, para: Paragraph, sec: Section) -> bool:
    if (
        sent.status == NodeStatus.PLANNED
        or para.status == NodeStatus.PLANNED
        or sec.status == NodeStatus.PLANNED
    ):
        return True
    return sent.text is None or not sent.text.strip()


def _is_paragraph_planned(para: Paragraph, sec: Section) -> bool:
    if para.status == NodeStatus.PLANNED or sec.status == NodeStatus.PLANNED:
        return True
    if para.kind == ParagraphKind.PROSE:
        if para.sentences:
            return all(_is_sentence_planned(s, para, sec) for s in para.sentences)
        return para.text is None or not para.text.strip()
    return para.content is None or not para.content.strip()


def _drafted_sentences(para: Paragraph, sec: Section) -> list[dict[str, Any]]:
    """Return the prose of a paragraph as numbered entries, without any declared metadata."""
    if para.kind != ParagraphKind.PROSE or _is_paragraph_planned(para, sec):
        return []
    if not para.sentences:
        return [{"id": para.id, "sentence": 1, "text": para.text}]
    return [
        {"id": s.id, "sentence": i, "text": s.text}
        for i, s in enumerate(para.sentences, start=1)
        if not _is_sentence_planned(s, para, sec)
    ]


def _preceding_prose(sec: Section, index: int) -> str:
    """Return the nearest drafted prose paragraph before `index` in the section, or ''."""
    for para in reversed(sec.paragraphs[:index]):
        text = " ".join(entry["text"] for entry in _drafted_sentences(para, sec))
        if text:
            return text
    return ""


def _is_section_planned(sec: Section) -> bool:
    if sec.status == NodeStatus.PLANNED:
        return True
    if not sec.paragraphs:
        return False
    return all(_is_paragraph_planned(p, sec) for p in sec.paragraphs)


def _normalize_passes(passes: list[str] | None) -> list[str]:
    if passes is None:
        return list(ALL_PASSES)
    normalized: list[str] = []
    for p in passes:
        code = p.strip().upper()
        if code not in ALL_PASSES:
            raise ValueError(f"Unknown judge pass {p!r}. Valid passes: {', '.join(ALL_PASSES)}")
        if code not in normalized:
            normalized.append(code)
    return normalized


def _load_project_schema(project: Project) -> DocumentSchema | None:
    if not project.document.schema_name:
        return None
    try:
        return load_schema(project.document.schema_name)
    except FileNotFoundError:
        return None


def _select_relevant_facts(
    para: Paragraph,
    all_facts: list[Fact],
    *,
    max_all_facts: int = 40,
) -> list[Fact]:
    if not all_facts:
        return []
    if len(all_facts) <= max_all_facts:
        return list(all_facts)

    cited_ids: set[str] = set()
    para_tokens: set[str] = _content_tokens(para.claim)
    for sent in para.sentences:
        cited_ids.update(sent.facts)
        para_tokens.update(_content_tokens(sent.claim))
        if sent.text:
            para_tokens.update(_content_tokens(sent.text))
    if para.text:
        para_tokens.update(_content_tokens(para.text))

    selected: list[Fact] = []
    others: list[tuple[int, Fact]] = []
    for fact in all_facts:
        if fact.id in cited_ids:
            selected.append(fact)
        else:
            fact_tokens = _content_tokens(fact.statement)
            overlap = len(para_tokens & fact_tokens)
            if overlap > 0:
                others.append((overlap, fact))
    others.sort(key=lambda pair: pair[0], reverse=True)
    for _, fact in others[: max(0, max_all_facts - len(selected))]:
        selected.append(fact)
    return selected


# ---------------------------------------------------------------------------
# J1 deterministic blind-vs-declared comparator
# ---------------------------------------------------------------------------


def _stem_light(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("ing"):
        return token[:-3]
    if len(token) > 4 and token.endswith("ed"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _content_tokens(text: str) -> set[str]:
    raw = _TOKEN_RE.findall(text.lower())
    filtered = {_stem_light(tok) for tok in raw if tok not in _STOPWORDS}
    if filtered:
        return filtered
    return set(raw)


def _token_overlap(text_a: str, text_b: str) -> float:
    """Symmetric containment overlap with light prefix stemming (handles concise vs verbose paraphrases)."""
    tokens_a = _content_tokens(text_a)
    tokens_b = _content_tokens(text_b)
    if not tokens_a and not tokens_b:
        return 1.0
    denom = min(len(tokens_a), len(tokens_b))
    if denom == 0:
        return 0.0
    prefixes_a = {t[:5] for t in tokens_a}
    prefixes_b = {t[:5] for t in tokens_b}
    shared = len(prefixes_a & prefixes_b)
    return min(1.0, shared / denom)


def compare_j1_blind(task: JudgeTask, verdict: JudgeVerdict) -> list[Finding]:
    """Deterministically compare blind J1 reconstruction against declared claim and relation."""
    findings: list[Finding] = []
    ctx = task.declared_context
    node_id = task.node_id
    sentence_idx = ctx.get("sentence_index")
    sentence_num = sentence_idx if isinstance(sentence_idx, int) else None

    # 1. Relation mismatch -> L03
    declared_rel = str(ctx.get("declared_rel") or "").strip().lower()
    inferred_rel = str(verdict.inferred_relation or "").strip().lower()
    is_first = bool(ctx.get("is_first_sentence", False))

    if declared_rel and inferred_rel:
        opens_allowed = is_first and declared_rel == "opens" and inferred_rel in {"opens", "none"}
        same_or_compatible = inferred_rel == declared_rel or (
            inferred_rel != "none"
            and frozenset({declared_rel, inferred_rel}) in _COMPATIBLE_RELATIONS
        )
        if not opens_allowed and not same_or_compatible:
            findings.append(
                Finding(
                    code="L03",
                    node=node_id,
                    severity=CATALOG["L03"].default_severity,
                    message=(
                        f"Declared relation '{declared_rel}' conflicts with blind inferred "
                        f"relation '{inferred_rel}'."
                    ),
                    evidence=[
                        f"declared_rel={declared_rel}",
                        f"inferred_rel={inferred_rel}",
                    ],
                    source="judge:J1",
                    sentence=sentence_num,
                )
            )

    # 2. Claim mismatch -> S03
    declared_claim = str(ctx.get("declared_claim") or "").strip()
    reconstructed_claim = str(verdict.reconstructed_claim or "").strip()
    if declared_claim and reconstructed_claim:
        overlap = _token_overlap(declared_claim, reconstructed_claim)
        if overlap < J1_CLAIM_OVERLAP_THRESHOLD:
            findings.append(
                Finding(
                    code="S03",
                    node=node_id,
                    severity=CATALOG["S03"].default_severity,
                    message=(
                        f"Blind reconstructed claim diverges from declared claim "
                        f"(token overlap={overlap:.2f} < {J1_CLAIM_OVERLAP_THRESHOLD:.2f})."
                    ),
                    evidence=[
                        f"declared_claim={declared_claim}",
                        f"reconstructed_claim={reconstructed_claim}",
                    ],
                    source="judge:J1",
                    sentence=sentence_num,
                )
            )

    return findings


# ---------------------------------------------------------------------------
# Prepare judge tasks
# ---------------------------------------------------------------------------


def _prose_task(pass_name: str, node_id: str, spec: PromptSpec, model: str) -> JudgeTask:
    """Wrap a prose-only prompt. The whole user prompt is the input, so it is the cache payload."""
    return JudgeTask(
        task_id=f"{pass_name}:{node_id}",
        pass_name=pass_name,
        node_id=node_id,
        cache_key=compute_cache_key(
            pass_name, PROMPT_VERSION, model, {"user_prompt": spec.user_prompt}
        ),
        system_prompt=spec.system_prompt,
        user_prompt=spec.user_prompt,
        expected_json_schema=spec.expected_json_schema,
    )


def prepare_judge_tasks(
    project: Project,
    *,
    passes: list[str] | None = None,
    model: str = "subagent",
    cache: JudgeCache | None = None,
    include_cached: bool = False,
) -> JudgeTaskBundle:
    """Build serializable judge tasks for a project, honoring cache and skeleton mode."""
    selected_passes = set(_normalize_passes(passes))
    all_sections = _iter_sections(project.document.sections)
    doc_schema = _load_project_schema(project)

    pending_tasks: list[JudgeTask] = []
    cached_verdicts: list[JudgeVerdict] = []
    cached_tasks: list[JudgeTask] = []

    def _register_task(task: JudgeTask) -> None:
        if cache is not None and not include_cached:
            cached = cache.get(task.cache_key)
            if cached is not None:
                verdict = JudgeVerdict.model_validate(
                    {
                        **cached,
                        "task_id": task.task_id,
                        "pass_name": task.pass_name,
                        "node_id": task.node_id,
                    }
                )
                cached_verdicts.append(verdict)
                cached_tasks.append(task)
                return
        pending_tasks.append(task)

    earlier_section_claims: list[dict[str, str]] = []
    earlier_paragraph_claims: list[dict[str, str]] = []
    defined_terms_so_far: list[str] = []

    # Identify summary / introduction section if present for J6 X05/X06 context
    summary_section: Section | None = None
    for sec in all_sections:
        heading_l = sec.heading.strip().lower()
        if heading_l in {"summary", "introduction", "abstract", "overview"}:
            summary_section = sec
            break

    for sec in all_sections:
        sec_planned = _is_section_planned(sec)
        sec_schema: SectionSchema | None = (
            doc_schema.section_by_heading(sec.heading) if doc_schema is not None else None
        )

        # J3 (section novelty -> X03) — runs in both drafted and skeleton modes
        if "J3" in selected_passes and earlier_section_claims:
            prompt = build_j3_novelty_prompt(
                level="section",
                candidate_id=sec.id,
                candidate_claim=sec.claim,
                earlier_claims=list(earlier_section_claims),
            )
            payload_for_key = {
                "level": "section",
                "candidate_id": sec.id,
                "candidate_claim": sec.claim,
                "earlier_claims": list(earlier_section_claims),
            }
            _register_task(
                JudgeTask(
                    task_id=f"J3:section:{sec.id}",
                    pass_name="J3",
                    node_id=sec.id,
                    cache_key=compute_cache_key("J3", PROMPT_VERSION, model, payload_for_key),
                    system_prompt=prompt.system_prompt,
                    user_prompt=prompt.user_prompt,
                    expected_json_schema=prompt.expected_json_schema,
                )
            )
        earlier_section_claims.append({"id": sec.id, "claim": sec.claim})

        sibling_para_claims = [
            {"id": p.id, "claim": p.claim, "role": p.role} for p in sec.paragraphs
        ]

        for para_idx, para in enumerate(sec.paragraphs):
            preceding = _preceding_prose(sec, para_idx)
            para_planned = _is_paragraph_planned(para, sec)

            # J3 (paragraph novelty -> P07) — runs in both drafted and skeleton modes
            if "J3" in selected_passes and earlier_paragraph_claims:
                prompt = build_j3_novelty_prompt(
                    level="paragraph",
                    candidate_id=para.id,
                    candidate_claim=para.claim,
                    earlier_claims=list(earlier_paragraph_claims),
                )
                payload_for_key = {
                    "level": "paragraph",
                    "candidate_id": para.id,
                    "candidate_claim": para.claim,
                    "earlier_claims": list(earlier_paragraph_claims),
                }
                _register_task(
                    JudgeTask(
                        task_id=f"J3:paragraph:{para.id}",
                        pass_name="J3",
                        node_id=para.id,
                        cache_key=compute_cache_key("J3", PROMPT_VERSION, model, payload_for_key),
                        system_prompt=prompt.system_prompt,
                        user_prompt=prompt.user_prompt,
                        expected_json_schema=prompt.expected_json_schema,
                    )
                )
            earlier_paragraph_claims.append({"id": para.id, "claim": para.claim})

            # Sentence-level passes inside prose paragraphs with explicit sentences
            if para.kind == ParagraphKind.PROSE and para.sentences:
                drafted_texts: list[str] = []
                earlier_sent_claims: list[dict[str, str]] = []

                for idx, sent in enumerate(para.sentences):
                    sent_planned = _is_sentence_planned(sent, para, sec)
                    sent_num = idx + 1

                    # J1 (strictly blind reconstruction) — prose-only, skipped if planned
                    if "J1" in selected_passes and not sent_planned and sent.text is not None:
                        prefix = list(drafted_texts)
                        prompt = build_j1_blind_reconstruction_prompt(
                            prefix_sentences=prefix,
                            target_sentence=sent.text,
                        )
                        # Cache key uses ONLY blind prose inputs so metadata edits re-compare cheaply.
                        blind_key_payload = {
                            "prefix_sentences": prefix,
                            "target_sentence": sent.text,
                            "is_first_sentence": idx == 0,
                        }
                        _register_task(
                            JudgeTask(
                                task_id=f"J1:{sent.id}",
                                pass_name="J1",
                                node_id=sent.id,
                                cache_key=compute_cache_key(
                                    "J1", PROMPT_VERSION, model, blind_key_payload
                                ),
                                system_prompt=prompt.system_prompt,
                                user_prompt=prompt.user_prompt,
                                expected_json_schema=prompt.expected_json_schema,
                                declared_context={
                                    "declared_claim": sent.claim,
                                    "declared_adds": sent.adds,
                                    "declared_rel": sent.link.rel.value,
                                    "declared_to": sent.link.to,
                                    "declared_why": sent.link.why,
                                    "is_first_sentence": idx == 0,
                                    "sentence_index": sent_num,
                                },
                            )
                        )

                    # J2 (deletion test) — prose-only, skipped if planned
                    if "J2" in selected_passes and not sent_planned and sent.text is not None:
                        all_para_texts = [
                            s.text.strip()
                            for s in para.sentences
                            if s.text is not None and s.text.strip()
                        ]
                        without_texts = [
                            s.text.strip()
                            for j, s in enumerate(para.sentences)
                            if j != idx and s.text is not None and s.text.strip()
                        ]
                        following_texts = [
                            s.text.strip()
                            for s in para.sentences[idx + 1 :]
                            if s.text is not None and s.text.strip()
                        ]
                        with_str = " ".join(all_para_texts)
                        without_str = (
                            " ".join(without_texts) if without_texts else "(empty paragraph)"
                        )
                        prompt = build_j2_deletion_prompt(
                            paragraph_id=para.id,
                            paragraph_claim=para.claim,
                            target_id=sent.id,
                            target_sentence=sent.text,
                            paragraph_with_target=with_str,
                            paragraph_without_target=without_str,
                            following_sentences=following_texts,
                        )
                        payload_for_key = {
                            "paragraph_id": para.id,
                            "paragraph_claim": para.claim,
                            "target_id": sent.id,
                            "target_sentence": sent.text,
                            "with": with_str,
                            "without": without_str,
                        }
                        _register_task(
                            JudgeTask(
                                task_id=f"J2:{sent.id}",
                                pass_name="J2",
                                node_id=sent.id,
                                cache_key=compute_cache_key(
                                    "J2", PROMPT_VERSION, model, payload_for_key
                                ),
                                system_prompt=prompt.system_prompt,
                                user_prompt=prompt.user_prompt,
                                expected_json_schema=prompt.expected_json_schema,
                                declared_context={"sentence_index": sent_num},
                            )
                        )

                    # J3 (sentence novelty -> S02) — runs in both drafted and skeleton modes
                    if "J3" in selected_passes and earlier_sent_claims:
                        prompt = build_j3_novelty_prompt(
                            level="sentence",
                            candidate_id=sent.id,
                            candidate_claim=sent.claim,
                            candidate_adds=sent.adds,
                            candidate_text=sent.text if not sent_planned else None,
                            earlier_claims=list(earlier_sent_claims),
                        )
                        payload_for_key = {
                            "level": "sentence",
                            "candidate_id": sent.id,
                            "candidate_claim": sent.claim,
                            "candidate_adds": sent.adds,
                            "candidate_text": sent.text if not sent_planned else None,
                            "earlier_claims": list(earlier_sent_claims),
                        }
                        _register_task(
                            JudgeTask(
                                task_id=f"J3:sentence:{sent.id}",
                                pass_name="J3",
                                node_id=sent.id,
                                cache_key=compute_cache_key(
                                    "J3", PROMPT_VERSION, model, payload_for_key
                                ),
                                system_prompt=prompt.system_prompt,
                                user_prompt=prompt.user_prompt,
                                expected_json_schema=prompt.expected_json_schema,
                                declared_context={"sentence_index": sent_num},
                            )
                        )

                    earlier_sent_claims.append({"id": sent.id, "claim": sent.claim})
                    if not sent_planned and sent.text is not None:
                        drafted_texts.append(sent.text.strip())

                # J4 (paragraph-batched facts ledger & internal contradiction) — works in skeleton mode too
                if "J4" in selected_passes:
                    sent_entries: list[dict[str, Any]] = []
                    for idx, sent in enumerate(para.sentences, start=1):
                        entry: dict[str, Any] = {
                            "id": sent.id,
                            "sentence": idx,
                            "claim": sent.claim,
                            "facts": list(sent.facts),
                            "cites": list(sent.cites),
                        }
                        if not _is_sentence_planned(sent, para, sec) and sent.text is not None:
                            entry["text"] = sent.text
                        sent_entries.append(entry)
                    relevant_facts = _select_relevant_facts(para, project.facts)
                    prompt = build_j4_ledger_prompt(
                        paragraph_id=para.id,
                        paragraph_claim=para.claim,
                        sentences=sent_entries,
                        facts=relevant_facts,
                    )
                    payload_for_key = {
                        "paragraph_id": para.id,
                        "paragraph_claim": para.claim,
                        "sentences": sent_entries,
                        "facts": [f.model_dump(mode="json") for f in relevant_facts],
                    }
                    _register_task(
                        JudgeTask(
                            task_id=f"J4:paragraph:{para.id}",
                            pass_name="J4",
                            node_id=para.id,
                            cache_key=compute_cache_key(
                                "J4", PROMPT_VERSION, model, payload_for_key
                            ),
                            system_prompt=prompt.system_prompt,
                            user_prompt=prompt.user_prompt,
                            expected_json_schema=prompt.expected_json_schema,
                        )
                    )

                # J5 (paragraph-batched close reading) — prose-only, skipped if planned
                if "J5" in selected_passes and not para_planned:
                    drafted_entries: list[dict[str, Any]] = []
                    for idx, sent in enumerate(para.sentences, start=1):
                        if not _is_sentence_planned(sent, para, sec) and sent.text is not None:
                            drafted_entries.append(
                                {
                                    "id": sent.id,
                                    "sentence": idx,
                                    "text": sent.text,
                                    "defines": list(sent.defines),
                                }
                            )
                    if drafted_entries:
                        prompt = build_j5_close_reading_prompt(
                            paragraph_id=para.id,
                            paragraph_claim=para.claim,
                            audience=project.document.audience,
                            sentences=drafted_entries,
                            glossary=project.glossary,
                            previously_defined_terms=list(defined_terms_so_far),
                            preceding_paragraph=preceding,
                        )
                        payload_for_key = {
                            "paragraph_id": para.id,
                            "paragraph_claim": para.claim,
                            "audience": project.document.audience,
                            "sentences": drafted_entries,
                            "glossary": [g.model_dump(mode="json") for g in project.glossary],
                            "previously_defined_terms": list(defined_terms_so_far),
                            "preceding_paragraph": preceding,
                        }
                        _register_task(
                            JudgeTask(
                                task_id=f"J5:{para.id}",
                                pass_name="J5",
                                node_id=para.id,
                                cache_key=compute_cache_key(
                                    "J5", PROMPT_VERSION, model, payload_for_key
                                ),
                                system_prompt=prompt.system_prompt,
                                user_prompt=prompt.user_prompt,
                                expected_json_schema=prompt.expected_json_schema,
                            )
                        )

                # Track defined terms in document order for subsequent paragraphs' S17 checks
                for sent in para.sentences:
                    for term in sent.defines:
                        if term not in defined_terms_so_far:
                            defined_terms_so_far.append(term)

                # J6 (paragraph rollup: P01, P02, P03, P04, P08) — works in skeleton mode
                if "J6" in selected_passes:
                    child_claims = [
                        {
                            "id": s.id,
                            "claim": s.claim,
                            "adds": s.adds,
                            "rel": s.link.rel.value,
                        }
                        for s in para.sentences
                    ]
                    other_siblings = [p for p in sibling_para_claims if p["id"] != para.id]
                    prompt = build_j6_rollup_prompt(
                        level="paragraph",
                        parent_id=para.id,
                        parent_claim=para.claim,
                        child_claims=child_claims,
                        sibling_claims=other_siblings,
                    )
                    payload_for_key = {
                        "level": "paragraph",
                        "parent_id": para.id,
                        "parent_claim": para.claim,
                        "child_claims": child_claims,
                        "sibling_claims": other_siblings,
                    }
                    _register_task(
                        JudgeTask(
                            task_id=f"J6:paragraph:{para.id}",
                            pass_name="J6",
                            node_id=para.id,
                            cache_key=compute_cache_key(
                                "J6", PROMPT_VERSION, model, payload_for_key
                            ),
                            system_prompt=prompt.system_prompt,
                            user_prompt=prompt.user_prompt,
                            expected_json_schema=prompt.expected_json_schema,
                        )
                    )

            elif (
                para.kind == ParagraphKind.PROSE
                and para.text is not None
                and para.text.strip()
                and not para_planned
            ):
                # Lightweight paragraph-level prose (raw text without sentences)
                if "J4" in selected_passes:
                    relevant_facts = _select_relevant_facts(para, project.facts)
                    sent_entries = [
                        {
                            "id": para.id,
                            "sentence": 1,
                            "claim": para.claim,
                            "text": para.text,
                            "facts": [],
                            "cites": [],
                        }
                    ]
                    prompt = build_j4_ledger_prompt(
                        paragraph_id=para.id,
                        paragraph_claim=para.claim,
                        sentences=sent_entries,
                        facts=relevant_facts,
                    )
                    payload_for_key = {
                        "paragraph_id": para.id,
                        "paragraph_claim": para.claim,
                        "sentences": sent_entries,
                        "facts": [f.model_dump(mode="json") for f in relevant_facts],
                    }
                    _register_task(
                        JudgeTask(
                            task_id=f"J4:paragraph:{para.id}",
                            pass_name="J4",
                            node_id=para.id,
                            cache_key=compute_cache_key(
                                "J4", PROMPT_VERSION, model, payload_for_key
                            ),
                            system_prompt=prompt.system_prompt,
                            user_prompt=prompt.user_prompt,
                            expected_json_schema=prompt.expected_json_schema,
                        )
                    )
                if "J5" in selected_passes:
                    drafted_entries = [
                        {"id": para.id, "sentence": 1, "text": para.text, "defines": []}
                    ]
                    prompt = build_j5_close_reading_prompt(
                        paragraph_id=para.id,
                        paragraph_claim=para.claim,
                        audience=project.document.audience,
                        sentences=drafted_entries,
                        glossary=project.glossary,
                        previously_defined_terms=list(defined_terms_so_far),
                        preceding_paragraph=preceding,
                    )
                    payload_for_key = {
                        "paragraph_id": para.id,
                        "paragraph_claim": para.claim,
                        "audience": project.document.audience,
                        "sentences": drafted_entries,
                        "glossary": [g.model_dump(mode="json") for g in project.glossary],
                        "previously_defined_terms": list(defined_terms_so_far),
                        "preceding_paragraph": preceding,
                    }
                    _register_task(
                        JudgeTask(
                            task_id=f"J5:{para.id}",
                            pass_name="J5",
                            node_id=para.id,
                            cache_key=compute_cache_key(
                                "J5", PROMPT_VERSION, model, payload_for_key
                            ),
                            system_prompt=prompt.system_prompt,
                            user_prompt=prompt.user_prompt,
                            expected_json_schema=prompt.expected_json_schema,
                        )
                    )

            # J7 (paragraph role, ending, ordering, link why) — skipped if planned
            if "J7" in selected_passes and not para_planned:
                para_context: dict[str, Any] = {
                    "section_heading": sec.heading,
                    "paragraph_claim": para.claim,
                    "declared_role": para.role,
                    "link": para.link.model_dump(mode="json"),
                    "allowed_roles": list(sec_schema.roles) if sec_schema else [],
                    "excludes": list(sec_schema.excludes) if sec_schema else [],
                    "siblings": [p for p in sibling_para_claims if p["id"] != para.id],
                    "sentences": [
                        {
                            "id": s.id,
                            "sentence": i,
                            "claim": s.claim,
                            "text": s.text,
                            "link": s.link.model_dump(mode="json"),
                        }
                        for i, s in enumerate(para.sentences, start=1)
                        if not _is_sentence_planned(s, para, sec)
                    ],
                }
                if para.text is not None:
                    para_context["text"] = para.text
                prompt = build_j7_role_and_shape_prompt(
                    level="paragraph",
                    node_id=para.id,
                    payload_context=para_context,
                )
                _register_task(
                    JudgeTask(
                        task_id=f"J7:paragraph:{para.id}",
                        pass_name="J7",
                        node_id=para.id,
                        cache_key=compute_cache_key(
                            "J7", PROMPT_VERSION, model, {"level": "paragraph", **para_context}
                        ),
                        system_prompt=prompt.system_prompt,
                        user_prompt=prompt.user_prompt,
                        expected_json_schema=prompt.expected_json_schema,
                    )
                )

            # J8-J10 (grouping, reader test, register) — prose-only, no declared claims shown
            prose = _drafted_sentences(para, sec)
            if prose:
                audience = project.document.audience
                specs: list[tuple[str, PromptSpec]] = []
                if "J8" in selected_passes:
                    facts = _select_relevant_facts(para, project.facts)
                    specs.append(
                        (
                            "J8",
                            build_j8_grouping_prompt(
                                audience=audience, sentences=prose, facts=facts
                            ),
                        )
                    )
                if "J9" in selected_passes:
                    specs.append(("J9", build_j9_reader_prompt(audience=audience, sentences=prose)))
                if "J10" in selected_passes and project.document.exemplar:
                    exemplar = project.document.exemplar
                    specs.append(
                        ("J10", build_j10_register_prompt(exemplar=exemplar, sentences=prose))
                    )
                for pass_name, spec in specs:
                    _register_task(_prose_task(pass_name, para.id, spec, model))

        # J6 (section rollup: X05, X06, X10) — works in skeleton mode
        if "J6" in selected_passes and (sec.paragraphs or sec.sections):
            child_claims = [
                {"id": p.id, "claim": p.claim, "role": p.role, "rel": p.link.rel.value}
                for p in sec.paragraphs
            ] + [
                {
                    "id": sub.id,
                    "claim": sub.claim,
                    "heading": sub.heading,
                    "rel": sub.link.rel.value,
                }
                for sub in sec.sections
            ]
            extra: dict[str, Any] = {
                "section_heading": sec.heading,
                "document_takeaway": project.document.takeaway,
            }
            if summary_section is not None and summary_section.id != sec.id:
                extra["summary_section"] = {
                    "id": summary_section.id,
                    "claim": summary_section.claim,
                    "paragraph_claims": [
                        {"id": p.id, "claim": p.claim} for p in summary_section.paragraphs
                    ],
                }
            prompt = build_j6_rollup_prompt(
                level="section",
                parent_id=sec.id,
                parent_claim=sec.claim,
                child_claims=child_claims,
                extra_context=extra,
            )
            payload_for_key = {
                "level": "section",
                "parent_id": sec.id,
                "parent_claim": sec.claim,
                "child_claims": child_claims,
                "extra": extra,
            }
            _register_task(
                JudgeTask(
                    task_id=f"J6:section:{sec.id}",
                    pass_name="J6",
                    node_id=sec.id,
                    cache_key=compute_cache_key("J6", PROMPT_VERSION, model, payload_for_key),
                    system_prompt=prompt.system_prompt,
                    user_prompt=prompt.user_prompt,
                    expected_json_schema=prompt.expected_json_schema,
                )
            )

        # J7 (section shape, detail level, link why, ordering: X02, X08, L04, L06) — skipped if planned
        if "J7" in selected_passes and not sec_planned and sec.paragraphs:
            sec_context: dict[str, Any] = {
                "heading": sec.heading,
                "section_claim": sec.claim,
                "link": sec.link.model_dump(mode="json"),
                "audience": project.document.audience,
                "allowed_roles": list(sec_schema.roles) if sec_schema else [],
                "excludes": list(sec_schema.excludes) if sec_schema else [],
                "paragraphs": [
                    {
                        "id": p.id,
                        "role": p.role,
                        "kind": p.kind.value,
                        "claim": p.claim,
                        "link": p.link.model_dump(mode="json"),
                    }
                    for p in sec.paragraphs
                ],
            }
            prompt = build_j7_role_and_shape_prompt(
                level="section",
                node_id=sec.id,
                payload_context=sec_context,
            )
            _register_task(
                JudgeTask(
                    task_id=f"J7:section:{sec.id}",
                    pass_name="J7",
                    node_id=sec.id,
                    cache_key=compute_cache_key(
                        "J7", PROMPT_VERSION, model, {"level": "section", **sec_context}
                    ),
                    system_prompt=prompt.system_prompt,
                    user_prompt=prompt.user_prompt,
                    expected_json_schema=prompt.expected_json_schema,
                )
            )

    # J4 cross-section contradiction check (X04) — works in skeleton mode too
    if "J4" in selected_passes and len(all_sections) >= 2:
        section_summaries = [
            {
                "id": sec.id,
                "heading": sec.heading,
                "claim": sec.claim,
                "paragraph_claims": [{"id": p.id, "claim": p.claim} for p in sec.paragraphs],
            }
            for sec in all_sections
        ]
        prompt = build_j4_cross_section_prompt(
            document_id=project.document.id,
            sections=section_summaries,
        )
        payload_for_key = {
            "level": "cross-section",
            "document_id": project.document.id,
            "sections": section_summaries,
        }
        _register_task(
            JudgeTask(
                task_id=f"J4:cross-section:{project.document.id}",
                pass_name="J4",
                node_id=project.document.id,
                cache_key=compute_cache_key("J4", PROMPT_VERSION, model, payload_for_key),
                system_prompt=prompt.system_prompt,
                user_prompt=prompt.user_prompt,
                expected_json_schema=prompt.expected_json_schema,
            )
        )

    # J6 document-level rollup (D02, X05, X06, X10) — works in skeleton mode too
    if "J6" in selected_passes and all_sections:
        sec_claims = [
            {
                "id": sec.id,
                "heading": sec.heading,
                "claim": sec.claim,
                "paragraph_claims": [{"id": p.id, "claim": p.claim} for p in sec.paragraphs],
            }
            for sec in all_sections
        ]
        prompt = build_j6_rollup_prompt(
            level="document",
            parent_id=project.document.id,
            parent_claim=project.document.takeaway,
            child_claims=sec_claims,
            extra_context={
                "audience": project.document.audience,
                "title": project.document.title,
            },
        )
        payload_for_key = {
            "level": "document",
            "parent_id": project.document.id,
            "parent_claim": project.document.takeaway,
            "child_claims": sec_claims,
            "audience": project.document.audience,
        }
        _register_task(
            JudgeTask(
                task_id=f"J6:document:{project.document.id}",
                pass_name="J6",
                node_id=project.document.id,
                cache_key=compute_cache_key("J6", PROMPT_VERSION, model, payload_for_key),
                system_prompt=prompt.system_prompt,
                user_prompt=prompt.user_prompt,
                expected_json_schema=prompt.expected_json_schema,
            )
        )

    # J11 (does the opening paragraph present the main subject of the takeaway?)
    if "J11" in selected_passes:
        openings = (
            (para, prose)
            for sec in all_sections
            for para in sec.paragraphs
            if (prose := _drafted_sentences(para, sec))
        )
        opening = next(openings, None)
        if opening is not None:
            para, prose = opening
            spec = build_j11_emphasis_prompt(
                paragraph_id=para.id,
                takeaway=project.document.takeaway,
                audience=project.document.audience,
                sentences=prose,
            )
            _register_task(_prose_task("J11", para.id, spec, model))

    return JudgeTaskBundle(
        prompt_version=PROMPT_VERSION,
        model=model,
        tasks=pending_tasks,
        cached_verdicts=cached_verdicts,
        cached_tasks=cached_tasks,
    )


# ---------------------------------------------------------------------------
# Apply verdicts, run J1 blind comparator, cache, and consensus filter
# ---------------------------------------------------------------------------


def _build_sentence_context_index(project: Project) -> dict[str, dict[str, Any]]:
    """Index of sentence declared_context keyed by sentence id (0-based doc sentence_index)."""
    index: dict[str, dict[str, Any]] = {}
    doc_sent_idx = 0
    for sec in _iter_sections(project.document.sections):
        for para in sec.paragraphs:
            for idx, sent in enumerate(para.sentences):
                index[sent.id] = {
                    "declared_claim": sent.claim,
                    "declared_adds": sent.adds,
                    "declared_rel": sent.link.rel.value,
                    "declared_to": sent.link.to,
                    "declared_why": sent.link.why,
                    "is_first_sentence": idx == 0,
                    "sentence_index": doc_sent_idx,
                }
                doc_sent_idx += 1
    return index


def _findings_from_verdict(
    verdict: JudgeVerdict,
    task: JudgeTask | None,
    sentence_ctx_index: dict[str, dict[str, Any]],
) -> list[Finding]:
    """Convert a single JudgeVerdict into validated, per-run deduplicated Findings."""
    pass_upper = verdict.pass_name.strip().upper()
    source = f"judge:{pass_upper}"

    raw_findings: list[Finding] = []
    for item in verdict.findings:
        code = item.code.strip().upper()
        if code not in CATALOG:
            continue
        spec = CATALOG[code]
        node = (item.node or verdict.node_id).strip()
        resolved_sentence: int | None = None
        if node in sentence_ctx_index:
            resolved_sentence = sentence_ctx_index[node]["sentence_index"]
        elif item.sentence is not None:
            resolved_sentence = max(0, item.sentence - 1) if item.sentence >= 1 else item.sentence
        raw_findings.append(
            Finding(
                code=code,
                node=node,
                severity=spec.default_severity,
                message=item.message,
                evidence=list(item.evidence),
                source=source,
                sentence=resolved_sentence,
            )
        )

    if pass_upper == "J1":
        j1_task = task
        if j1_task is None and verdict.node_id in sentence_ctx_index:
            j1_task = JudgeTask(
                task_id=verdict.task_id,
                pass_name="J1",
                node_id=verdict.node_id,
                cache_key="",
                system_prompt="",
                user_prompt="",
                expected_json_schema={},
                declared_context=sentence_ctx_index[verdict.node_id],
            )
        elif j1_task is not None and verdict.node_id in sentence_ctx_index:
            # Ensure 0-based doc sentence_index aligns with deterministic checks
            merged_ctx = dict(j1_task.declared_context)
            merged_ctx["sentence_index"] = sentence_ctx_index[verdict.node_id]["sentence_index"]
            j1_task = j1_task.model_copy(update={"declared_context": merged_ctx})
        if j1_task is not None:
            raw_findings.extend(compare_j1_blind(j1_task, verdict))

    # Deduplicate within a single run of a task so one run casts at most 1 vote per (code, node)
    deduped: list[Finding] = []
    seen_keys: set[tuple[str, str]] = set()
    for f in raw_findings:
        key = (f.code, f.node)
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append(f)
    return deduped


def parse_verdicts(
    bundle: JudgeTaskBundle, payload: Any
) -> tuple[list[JudgeVerdict], dict[str, str]]:
    """Read a subagent's answers into valid verdicts, plus the reason for each rejected answer."""
    if isinstance(payload, dict):
        payload = payload.get("verdicts", payload)
    if isinstance(payload, dict):
        payload = [{"task_id": k, **v} for k, v in payload.items() if isinstance(v, dict)]

    tasks_by_id = {t.task_id: t for t in [*bundle.cached_tasks, *bundle.tasks]}
    verdicts: list[JudgeVerdict] = []
    failures: dict[str, str] = {}
    for item in payload if isinstance(payload, list) else []:
        if not isinstance(item, dict):
            continue
        task_id = str(item.get("task_id", ""))
        task = tasks_by_id.get(task_id)
        try:
            if task is not None:
                verdicts.append(JudgeVerdict.from_raw_dict(task, item))
            else:
                verdicts.append(JudgeVerdict.model_validate(item))
        except ValueError as exc:
            failures[task_id] = str(exc)
    return verdicts, failures


def apply_judge_verdicts(
    project: Project,
    bundle: JudgeTaskBundle,
    verdicts: list[JudgeVerdict],
    *,
    cache: JudgeCache | None = None,
    agree_min: int = 1,
    failures: dict[str, str] | None = None,
) -> Report:
    """Apply judge verdicts (plus cached verdicts), run J1 blind comparator, and return Report.

    A pending task with fewer than `agree_min` verdicts is listed in `Report.unchecked`, with its
    reason from `failures` when there is one.
    """
    if agree_min < 1:
        raise ValueError(f"agree_min must be >= 1, got {agree_min}")

    tasks_by_id: dict[str, JudgeTask] = {t.task_id: t for t in bundle.cached_tasks}
    tasks_by_id.update({t.task_id: t for t in bundle.tasks})
    pending_by_id: dict[str, JudgeTask] = {t.task_id: t for t in bundle.tasks}

    # Cache single-run verdicts for pending tasks when cache is provided
    if cache is not None and agree_min == 1:
        wrote = False
        for verdict in verdicts:
            task = pending_by_id.get(verdict.task_id)
            if task is not None and task.cache_key:
                cache.set(task.cache_key, verdict.model_dump(mode="json"))
                wrote = True
        if wrote:
            cache.save()

    verdict_counts = Counter(v.task_id for v in verdicts)
    unchecked: dict[str, str] = {}
    for task_id in pending_by_id:
        count = verdict_counts[task_id]
        if count < agree_min:
            default = f"{count} of {agree_min} verdicts" if count else "no verdict"
            unchecked[task_id] = (failures or {}).get(task_id, default)

    # Cached tasks are not sent out again, so their single verdict has to meet agree_min alone.
    weighted_verdicts: list[tuple[JudgeVerdict, int]] = [
        (v, agree_min) for v in bundle.cached_verdicts if verdict_counts[v.task_id] < agree_min
    ]
    weighted_verdicts.extend((v, 1) for v in verdicts)

    sentence_ctx_index = _build_sentence_context_index(project)
    waived_pairs = {(w.node, w.code) for w in project.waivers}

    # Count votes per (task_id, code, node) so consensus requires agreement across runs of a task.
    vote_counts: dict[tuple[str, str, str], int] = defaultdict(int)
    representative: dict[tuple[str, str, str], Finding] = {}
    ordered_vote_keys: list[tuple[str, str, str]] = []

    for verdict, weight in weighted_verdicts:
        task = tasks_by_id.get(verdict.task_id)
        per_run_findings = _findings_from_verdict(verdict, task, sentence_ctx_index)
        for finding in per_run_findings:
            vkey = (verdict.task_id, finding.code, finding.node)
            if vkey not in representative:
                representative[vkey] = finding
                ordered_vote_keys.append(vkey)
            vote_counts[vkey] += weight

    # J2 judges deletion against the declared claim, which can be narrower than the paragraph's job.
    # Drop its S01 when most J9 runs say the audience would notice the sentence is gone.
    reader_votes: dict[str, int] = defaultdict(int)
    for verdict, weight in weighted_verdicts:
        for item in verdict.reader_test:
            reader_votes[item.node] += weight if item.would_notice else -weight

    config = load_config(project.root_dir)
    final_findings: list[Finding] = []
    seen_final: set[tuple[str, str]] = set()
    for vkey in ordered_vote_keys:
        if vote_counts[vkey] < agree_min:
            continue
        finding = representative[vkey]
        if finding.code == "S01" and reader_votes[finding.node] > 0:
            continue
        dedupe_key = (finding.code, finding.node)
        if dedupe_key in seen_final:
            continue
        seen_final.add(dedupe_key)
        final_findings.append(
            finding.model_copy(
                update={
                    "severity": config.severity_for(finding.code),
                    "waived": (finding.node, finding.code) in waived_pairs,
                }
            )
        )

    return Report(findings=final_findings, unchecked=unchecked)
