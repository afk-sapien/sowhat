"""Versioned system and user prompt templates for judge passes J1-J11 and baseline."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sowhat.facts import Fact, GlossaryEntry
from sowhat.faults import CATALOG, all_faults
from sowhat.importer import split_sentences

# Part of the judge cache key. Bump it when what the judge is sent changes.
PROMPT_VERSION = "v3"

_RELATION_GLOSSARY = """\
Valid discourse relations between the target sentence and the preceding prose:
- opens: First unit in a paragraph; sets the topic or context the paragraph needs.
- raises: States a problem, need, or question created by earlier text.
- answers: Resolves a problem, need, or question raised earlier.
- supports: Gives evidence or a reason to believe an earlier claim.
- elaborates: Adds detail to something already said.
- exemplifies: Gives a concrete instance of an earlier statement.
- results: States a consequence or outcome of an earlier statement.
- contrasts: Opposes or qualifies an earlier statement.
- limits: States a boundary where an earlier statement stops being true.
- continues: Next item in a list or series started earlier.
- none: No clear discourse relation connects this sentence to the preceding prose."""

_PRECISION_DISCIPLINE = """\
Precision rules:
- Return ONLY valid JSON matching the requested schema, with no markdown prose outside the JSON.
- Report a finding ONLY when there is concrete, unambiguous textual evidence.
- When the text is clean and no fault applies, return an empty "findings" list: [].
- Never invent fault codes outside the allowed list for this pass."""


@dataclass(frozen=True, slots=True)
class PromptSpec:
    """Rendered prompts and expected JSON schema for a single judge task."""

    system_prompt: str
    user_prompt: str
    expected_json_schema: dict[str, Any]


def _format_fault_definitions(codes: list[str]) -> str:
    lines: list[str] = []
    for code in codes:
        spec = CATALOG[code]
        lines.append(f"- {spec.code} ({spec.name}): {spec.definition} Example: {spec.example}")
    return "\n".join(lines)


def _findings_array_schema(
    allowed_codes: list[str], *, include_node: bool = True
) -> dict[str, Any]:
    props: dict[str, Any] = {
        "code": {"type": "string", "enum": allowed_codes},
        "message": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
    }
    required = ["code", "message", "evidence"]
    if include_node:
        props["node"] = {"type": ["string", "null"]}
        props["sentence"] = {"type": ["integer", "null"]}
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": props,
            "required": required,
        },
    }


def _serialize_facts(facts: list[Fact]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for f in facts:
        entry: dict[str, Any] = {
            "id": f.id,
            "statement": f.statement,
            "source": f.source,
            "verified_by": f.verified_by.value,
        }
        if f.scope is not None:
            entry["scope"] = f.scope
        if f.value is not None:
            entry["value"] = (
                f.value.model_dump(exclude_none=True) if hasattr(f.value, "model_dump") else f.value
            )
        serialized.append(entry)
    return serialized


def _serialize_glossary(glossary: list[GlossaryEntry]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for g in glossary:
        entry: dict[str, Any] = {
            "term": g.term,
            "definition": g.definition,
        }
        if g.must_not_reduce_to:
            entry["must_not_reduce_to"] = list(g.must_not_reduce_to)
        if g.aliases_allowed:
            entry["aliases_allowed"] = list(g.aliases_allowed)
        if g.not_the_same_as:
            entry["not_the_same_as"] = list(g.not_the_same_as)
        serialized.append(entry)
    return serialized


# ---------------------------------------------------------------------------
# J1: Blind Reconstruction (STRICTLY BLIND — prose prefix + target sentence ONLY)
# ---------------------------------------------------------------------------

J1_CODES = ["S04", "S06", "S07", "L02", "L07", "L08"]


def build_j1_blind_reconstruction_prompt(
    *,
    prefix_sentences: list[str],
    target_sentence: str,
) -> PromptSpec:
    """Build strictly blind J1 prompt with ONLY prose prefix and target sentence."""
    system_prompt = (
        "You are an independent, blind prose analyst performing Pass J1 (Blind Reconstruction).\n"
        "You are shown ONLY the preceding prose in a paragraph (if any) and one target sentence.\n"
        "You have NO access to any author-declared intent, claims, or links.\n\n"
        "Your tasks:\n"
        "1. Reconstruct in ONE plain declarative sentence what the target sentence actually asserts "
        "(reconstructed_claim).\n"
        "2. Identify the grammatical subject / topic (subject_topic) and the information placed in "
        "the end/stress position (stress_position_info).\n"
        "3. Infer the discourse relation (inferred_relation) connecting the target sentence to the "
        "preceding prose (use 'opens' if it is the first sentence of the paragraph), and explain "
        "briefly (relation_rationale).\n"
        "4. Check ONLY the following faults in the target sentence:\n"
        f"{_format_fault_definitions(J1_CODES)}\n\n"
        f"{_RELATION_GLOSSARY}\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    if prefix_sentences:
        prefix_block = "\n".join(
            f"[{i}] {sent}" for i, sent in enumerate(prefix_sentences, start=1)
        )
    else:
        prefix_block = "(none — this is the first sentence of the paragraph)"

    user_prompt = (
        "Preceding prose in this paragraph:\n"
        f"{prefix_block}\n\n"
        "Target sentence:\n"
        f"{target_sentence}\n\n"
        "Respond with JSON containing keys: reconstructed_claim, subject_topic, "
        "stress_position_info, inferred_relation, relation_rationale, findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "reconstructed_claim": {"type": "string"},
            "subject_topic": {"type": "string"},
            "stress_position_info": {"type": "string"},
            "inferred_relation": {
                "type": "string",
                "enum": [
                    "opens",
                    "raises",
                    "answers",
                    "supports",
                    "elaborates",
                    "exemplifies",
                    "results",
                    "contrasts",
                    "limits",
                    "continues",
                    "none",
                ],
            },
            "relation_rationale": {"type": "string"},
            "findings": _findings_array_schema(J1_CODES, include_node=False),
        },
        "required": [
            "reconstructed_claim",
            "subject_topic",
            "stress_position_info",
            "inferred_relation",
            "relation_rationale",
            "findings",
        ],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


# ---------------------------------------------------------------------------
# J2: Deletion Test (S01, L09)
# ---------------------------------------------------------------------------

J2_CODES = ["S01", "L09"]


def build_j2_deletion_prompt(
    *,
    paragraph_id: str,
    paragraph_claim: str,
    target_id: str,
    target_sentence: str,
    paragraph_with_target: str,
    paragraph_without_target: str,
    following_sentences: list[str],
) -> PromptSpec:
    """Build J2 deletion test prompt comparing paragraph with vs. without target sentence."""
    system_prompt = (
        "You are an independent prose judge performing Pass J2 (Deletion Test).\n"
        "Compare a paragraph WITH the target sentence against the same paragraph WITHOUT it, "
        "relative to the paragraph's declared claim.\n\n"
        "Check ONLY the following faults:\n"
        f"{_format_fault_definitions(J2_CODES)}\n\n"
        "Guidance:\n"
        "- Flag S01 ONLY if deleting the target sentence loses no needed premise, evidence, "
        "qualification, or logical step for the paragraph claim.\n"
        "- Flag L09 ONLY if the target sentence explicitly sets up a list, question, or concept "
        "that later sentences in the paragraph fail to pick up.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    following_block = (
        "\n".join(f"- {s}" for s in following_sentences)
        if following_sentences
        else "(none — target is the final sentence)"
    )

    user_prompt = (
        f"Paragraph ID: {paragraph_id}\n"
        f"Paragraph claim: {paragraph_claim}\n"
        f"Target sentence ID: {target_id}\n"
        f"Target sentence: {target_sentence}\n\n"
        f"Paragraph WITH target sentence:\n{paragraph_with_target}\n\n"
        f"Paragraph WITHOUT target sentence:\n{paragraph_without_target}\n\n"
        f"Sentences following the target:\n{following_block}\n\n"
        "Respond with JSON containing keys: needed_for_paragraph_claim (bool), "
        "loss_on_deletion (string), findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "needed_for_paragraph_claim": {"type": "boolean"},
            "loss_on_deletion": {"type": "string"},
            "findings": _findings_array_schema(J2_CODES),
        },
        "required": ["needed_for_paragraph_claim", "loss_on_deletion", "findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


# ---------------------------------------------------------------------------
# J3: Novelty Check (S02, P07, X03) — works in both drafted and skeleton modes
# ---------------------------------------------------------------------------

J3_CODES_BY_LEVEL: dict[str, list[str]] = {
    "sentence": ["S02"],
    "paragraph": ["P07"],
    "section": ["X03"],
}


def build_j3_novelty_prompt(
    *,
    level: str,
    candidate_id: str,
    candidate_claim: str,
    earlier_claims: list[dict[str, str]],
    candidate_adds: str | None = None,
    candidate_text: str | None = None,
) -> PromptSpec:
    """Build J3 novelty prompt checking whether earlier claims already entail the candidate."""
    allowed_codes = J3_CODES_BY_LEVEL[level]
    system_prompt = (
        f"You are an independent prose judge performing Pass J3 (Novelty Check at {level} level).\n"
        "Determine whether the candidate claim adds genuinely new substantive information beyond "
        "the earlier claims, or whether earlier claims already entail or duplicate it.\n\n"
        "Check ONLY the following fault:\n"
        f"{_format_fault_definitions(allowed_codes)}\n\n"
        "Guidance:\n"
        "- A sentence/paragraph/section that refines, provides new evidence for, or narrows an "
        "earlier claim is NOVEL (do not flag).\n"
        "- Flag ONLY when the candidate essentially restates or duplicates what earlier nodes "
        "already asserted.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    payload: dict[str, Any] = {
        "level": level,
        "candidate_id": candidate_id,
        "candidate_claim": candidate_claim,
        "earlier_claims": earlier_claims,
    }
    if candidate_adds is not None:
        payload["candidate_adds"] = candidate_adds
    if candidate_text is not None:
        payload["candidate_text"] = candidate_text

    user_prompt = (
        "Evaluate novelty for the candidate node against earlier nodes:\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        "Respond with JSON containing keys: is_novel (bool), entailed_by (list of node IDs), findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "is_novel": {"type": "boolean"},
            "entailed_by": {"type": "array", "items": {"type": "string"}},
            "findings": _findings_array_schema(allowed_codes),
        },
        "required": ["is_novel", "entailed_by", "findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


# ---------------------------------------------------------------------------
# J4: Facts Ledger & Contradiction Checks (F01, F02, F03, F04, P09; X04)
# ---------------------------------------------------------------------------

J4_PARAGRAPH_CODES = ["F01", "F02", "F03", "F04", "F06", "P09"]
J4_CROSS_SECTION_CODES = ["X04"]


def build_j4_ledger_prompt(
    *,
    paragraph_id: str,
    paragraph_claim: str,
    sentences: list[dict[str, Any]],
    facts: list[Fact],
) -> PromptSpec:
    """Build paragraph-batched J4 prompt checking sentences against the facts ledger."""
    system_prompt = (
        "You are an independent fact-checking judge performing Pass J4 (Facts Ledger & Consistency).\n"
        "Inspect every sentence in the paragraph against the supplied facts ledger and against "
        "each other.\n\n"
        "Check ONLY the following faults:\n"
        f"{_format_fault_definitions(J4_PARAGRAPH_CODES)}\n\n"
        "Guidance:\n"
        "- For F01/F02/F03/F04/F06, set finding.node to the specific sentence id and sentence to its 1-based index.\n"
        "- For P09 (contradiction between two sentences in the paragraph), set finding.node to the "
        "paragraph id and cite both sentence ids in evidence.\n"
        "- Background domain definitions or structural framing sentences do not require a fact "
        "citation; flag F02 ONLY for empirical, quantitative, or capability claims lacking support.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    payload = {
        "paragraph_id": paragraph_id,
        "paragraph_claim": paragraph_claim,
        "sentences": sentences,
        "facts_ledger": _serialize_facts(facts),
    }
    user_prompt = (
        "Check the paragraph sentences against the facts ledger and for internal contradiction:\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        "Respond with JSON containing key: findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "findings": _findings_array_schema(J4_PARAGRAPH_CODES),
        },
        "required": ["findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


def build_j4_cross_section_prompt(
    *,
    document_id: str,
    sections: list[dict[str, Any]],
) -> PromptSpec:
    """Build cross-section J4 prompt checking for contradictions across sections (X04)."""
    system_prompt = (
        "You are an independent consistency judge performing Pass J4 (Cross-Section Consistency).\n"
        "Compare section and paragraph claims across the document to detect contradictions.\n\n"
        "Check ONLY the following fault:\n"
        f"{_format_fault_definitions(J4_CROSS_SECTION_CODES)}\n\n"
        "Guidance:\n"
        "- Set finding.node to the later conflicting section or paragraph id, and list both "
        "conflicting node ids in evidence.\n"
        "- Flag ONLY genuine logical or factual contradictions, not mere differences in emphasis.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    payload = {
        "document_id": document_id,
        "sections": sections,
    }
    user_prompt = (
        "Inspect section and paragraph claims for cross-section contradictions:\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        "Respond with JSON containing key: findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "findings": _findings_array_schema(J4_CROSS_SECTION_CODES),
        },
        "required": ["findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


# ---------------------------------------------------------------------------
# J5: Close Reading (paragraph-batched: S05, S08, S09, S10, S11, S12, S13, S15, S17)
# ---------------------------------------------------------------------------

J5_CODES = ["S05", "S08", "S09", "S10", "S11", "S12", "S13", "S15", "S17"]


def build_j5_close_reading_prompt(
    *,
    paragraph_id: str,
    paragraph_claim: str,
    audience: str,
    sentences: list[dict[str, Any]],
    glossary: list[GlossaryEntry],
    previously_defined_terms: list[str],
    preceding_paragraph: str = "",
) -> PromptSpec:
    """Build paragraph-batched J5 close-reading prompt."""
    system_prompt = (
        "You are an independent technical prose editor performing Pass J5 (Close Reading).\n"
        "Inspect each sentence in the paragraph for clarity, precision, reference, and glossary "
        "compliance relative to the declared audience.\n\n"
        "Check ONLY the following faults:\n"
        f"{_format_fault_definitions(J5_CODES)}\n\n"
        "Guidance:\n"
        "- Set finding.node to the specific sentence id and sentence to its 1-based index in the paragraph.\n"
        "- Respect the declared audience when judging S17 (undefined-term): terms assumed familiar "
        "to the audience or already in previously_defined_terms do not need re-definition.\n"
        "- Check S13 (reductive-definition) and S15 (term-drift) strictly against the glossary's "
        "must_not_reduce_to, aliases_allowed, and not_the_same_as fields.\n"
        "- preceding_paragraph is the prose just before this paragraph in the same section. It is "
        "context only: report no findings about it. A paragraph may open by pointing back to it "
        "('those steps', 'that gap'). When the referent is clear there, do NOT flag S09 and do not "
        "ask the author to repeat the names.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    payload = {
        "paragraph_id": paragraph_id,
        "paragraph_claim": paragraph_claim,
        "audience": audience,
        "previously_defined_terms": previously_defined_terms,
        "preceding_paragraph": preceding_paragraph,
        "sentences": sentences,
        "glossary": _serialize_glossary(glossary),
    }
    user_prompt = (
        "Perform close reading on each sentence in this paragraph:\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        "Respond with JSON containing key: findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "findings": _findings_array_schema(J5_CODES),
        },
        "required": ["findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


# ---------------------------------------------------------------------------
# J6: Rollup Checks (paragraph, section, document) — works in skeleton mode
# ---------------------------------------------------------------------------

J6_PARAGRAPH_CODES = ["P01", "P02", "P03", "P04", "P08"]
J6_SECTION_CODES = ["X05", "X06", "X10"]
J6_DOCUMENT_CODES = ["D02", "X05", "X06", "X10"]


def build_j6_rollup_prompt(
    *,
    level: str,
    parent_id: str,
    parent_claim: str,
    child_claims: list[dict[str, Any]],
    sibling_claims: list[dict[str, Any]] | None = None,
    extra_context: dict[str, Any] | None = None,
) -> PromptSpec:
    """Build J6 rollup prompt for paragraph, section, or document levels."""
    if level == "paragraph":
        allowed_codes = J6_PARAGRAPH_CODES
    elif level == "section":
        allowed_codes = J6_SECTION_CODES
    elif level == "document":
        allowed_codes = J6_DOCUMENT_CODES
    else:
        raise ValueError(f"Unsupported J6 rollup level: {level!r}")

    system_prompt = (
        f"You are an independent structural judge performing Pass J6 (Claim Rollup at {level} level).\n"
        "Verify that the child claims coherently establish the parent claim (or takeaway), that the "
        "parent claim is a single checkable proposition, and that no child is off-topic or missing.\n\n"
        "Check ONLY the following faults:\n"
        f"{_format_fault_definitions(allowed_codes)}\n\n"
        "Guidance:\n"
        "- For P04 (stray-sentence), set finding.node to the stray sentence id.\n"
        "- For X05/X06/X10, set finding.node to the relevant section id.\n"
        "- For P01/P02/P03/P08/D02, set finding.node to parent_id.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    payload: dict[str, Any] = {
        "level": level,
        "parent_id": parent_id,
        "parent_claim": parent_claim,
        "child_claims": child_claims,
    }
    if sibling_claims:
        payload["sibling_claims"] = sibling_claims
    if extra_context:
        payload.update(extra_context)

    user_prompt = (
        f"Evaluate claim rollup at the {level} level:\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        "Respond with JSON containing key: findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "findings": _findings_array_schema(allowed_codes),
        },
        "required": ["findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


# ---------------------------------------------------------------------------
# J7: Role, Shape, Ordering & Link Rationale (P06, P11, X02, X08, L04, L06)
# ---------------------------------------------------------------------------

J7_PARAGRAPH_CODES = ["P06", "P11", "L04", "L06"]
J7_SECTION_CODES = ["X02", "X08", "L04", "L06"]


def build_j7_role_and_shape_prompt(
    *,
    level: str,
    node_id: str,
    payload_context: dict[str, Any],
) -> PromptSpec:
    """Build J7 prompt checking role fidelity, shape, ordering, and link rationales."""
    if level == "paragraph":
        allowed_codes = J7_PARAGRAPH_CODES
    elif level == "section":
        allowed_codes = J7_SECTION_CODES
    else:
        raise ValueError(f"Unsupported J7 level: {level!r}")

    system_prompt = (
        f"You are an independent editorial judge performing Pass J7 (Role, Shape & Ordering at {level} level).\n"
        "Inspect the node's role fidelity, ending strength, section shape/detail level, problem-before-solution "
        "ordering, and whether declared link.why rationales actually say more than the relation name.\n\n"
        "Check ONLY the following faults:\n"
        f"{_format_fault_definitions(allowed_codes)}\n\n"
        "Guidance:\n"
        "- For L04 (empty-why) and L06 (answer-before-raise), set finding.node to the specific offending "
        "sentence, paragraph, or section id.\n"
        "- For P06/P11/X02/X08, set finding.node to node_id.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    payload = {
        "level": level,
        "node_id": node_id,
        **payload_context,
    }
    user_prompt = (
        f"Evaluate role, shape, ordering, and link rationales for this {level}:\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        "Respond with JSON containing key: findings."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "findings": _findings_array_schema(allowed_codes),
        },
        "required": ["findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


# ---------------------------------------------------------------------------
# J8: Grouping (S18) — what the placement of items implies
# ---------------------------------------------------------------------------

J8_CODES = ["S18"]


def _paragraph_pass_spec(
    *,
    system_prompt: str,
    instruction: str,
    payload: dict[str, Any],
    codes: list[str],
    work_key: str,
    work_props: dict[str, Any],
) -> PromptSpec:
    """Build a pass that writes out its reasoning per item before it reports findings."""
    user_prompt = (
        f"{instruction}\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        f"Respond with JSON containing keys: {work_key}, findings. Fill in {work_key} first."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            work_key: {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": work_props,
                    "required": list(work_props),
                },
            },
            "findings": _findings_array_schema(codes),
        },
        "required": [work_key, "findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )


def build_j8_grouping_prompt(
    *, audience: str, sentences: list[dict[str, Any]], facts: list[Fact]
) -> PromptSpec:
    """Build the J8 prompt. It shows no declared claims, only the prose and the facts."""
    system_prompt = (
        "You are an independent prose judge performing Pass J8 (Grouping).\n"
        "A sentence can be true item by item and still mislead, because putting items together says "
        "they belong together. For each sentence that lists items, or places them under a purpose, "
        "user, condition, or category, ask: what would a reader wrongly conclude from how these are "
        "grouped?\n\n"
        "Check ONLY the following fault:\n"
        f"{_format_fault_definitions(J8_CODES)}\n\n"
        "Guidance:\n"
        "- First write down what the grouping implies about its items (implied). Then name any item "
        "for which that is false (false_for), or write 'none'.\n"
        "- Use the facts ledger and ordinary knowledge of the field to decide what is false.\n"
        "- A typical case: a purpose, user, or condition fits some items, but others are general, so "
        "the reader takes a general item for a special one.\n"
        "- Do NOT flag a group whose items all fit the stated purpose or condition, and do NOT flag a "
        "list only because it is incomplete.\n"
        "- Set finding.node to the sentence id and sentence to its 1-based index.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )
    return _paragraph_pass_spec(
        system_prompt=system_prompt,
        instruction="Check what the grouping of items implies in this paragraph:",
        payload={
            "audience": audience,
            "sentences": sentences,
            "facts_ledger": _serialize_facts(facts),
        },
        codes=J8_CODES,
        work_key="groupings",
        work_props={
            "node": {"type": "string"},
            "implied": {"type": "string"},
            "false_for": {"type": "string"},
            # Where the judge learned that the grouping is false. Outside knowledge gets a label.
            "known_from": {"type": "string", "enum": ["paragraph", "facts_ledger", "outside"]},
        },
    )


# ---------------------------------------------------------------------------
# J9: Reader Test (S19) — deletion judged by the audience, with no declared claim
# ---------------------------------------------------------------------------

J9_CODES = ["S19"]


def build_j9_reader_prompt(*, audience: str, sentences: list[dict[str, Any]]) -> PromptSpec:
    """Build the J9 prompt. J2 judges deletion against the claim; J9 never sees the claim."""
    system_prompt = (
        "You are an independent prose judge performing Pass J9 (Reader Test).\n"
        "Read the paragraph as a member of the stated audience who has never spoken to its author. "
        "For each sentence ask: if this were deleted, would I notice that something is missing?\n\n"
        "Check ONLY the following fault:\n"
        f"{_format_fault_definitions(J9_CODES)}\n\n"
        "Guidance:\n"
        "- Fill in reader_test for every sentence. Judge would_notice from the remaining text alone: "
        "cover the sentence, read the rest, and ask what question you are left with, such as what "
        "the subject is or does, who it serves, how to read a result, or where it stops working "
        "(loss).\n"
        "- would_notice is false when you would not have that question unless the sentence had "
        "raised it. Being true, or handy to someone, is not enough.\n"
        "- Flag S19 only when would_notice is false AND the sentence reads as a reply to someone who "
        "is not in the text: it reassures, defends, or settles a special case that only the author "
        "had in mind.\n"
        "- A limit, assumption, or requirement that changes what the reader does is NOT S19.\n"
        "- Set finding.node to the sentence id and sentence to its 1-based index.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )
    return _paragraph_pass_spec(
        system_prompt=system_prompt,
        instruction="Apply the reader test to each sentence in this paragraph:",
        payload={"audience": audience, "sentences": sentences},
        codes=J9_CODES,
        work_key="reader_test",
        work_props={
            "node": {"type": "string"},
            "loss": {"type": "string"},
            "would_notice": {"type": "boolean"},
        },
    )


# ---------------------------------------------------------------------------
# J10: Register (S20) — runs only when the document names an exemplar
# ---------------------------------------------------------------------------

J10_CODES = ["S20"]


def build_j10_register_prompt(*, exemplar: str, sentences: list[dict[str, Any]]) -> PromptSpec:
    """Build the J10 prompt comparing the register of each sentence with the exemplar."""
    system_prompt = (
        "You are an independent prose judge performing Pass J10 (Register).\n"
        "The author has approved the exemplar paragraph as the voice this document should have. "
        "Compare each sentence with it. Ignore subject matter, length, and vocabulary that belongs "
        "to a field.\n\n"
        "Check ONLY the following fault:\n"
        f"{_format_fault_definitions(J10_CODES)}\n\n"
        "Guidance:\n"
        "- For each sentence, first describe its register against the exemplar in a few words "
        "(comparison).\n"
        "- Flag a sentence that an editor would have to rewrite for tone before it could stand in "
        "the exemplar's document. Look at how exact its verbs are, whether it talks to or sells to "
        "the reader, and whether it offers a saying or image in place of a checkable statement.\n"
        "- Do NOT flag a sentence for being short, simple, or different from the exemplar when its "
        "verbs name what is done. A verb that names no action fails if the exemplar would name it.\n"
        "- Set finding.node to the sentence id and sentence to its 1-based index.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )
    return _paragraph_pass_spec(
        system_prompt=system_prompt,
        instruction="Compare the register of each sentence with the exemplar:",
        payload={"exemplar": exemplar, "sentences": sentences},
        codes=J10_CODES,
        work_key="comparisons",
        work_props={"node": {"type": "string"}, "comparison": {"type": "string"}},
    )


# ---------------------------------------------------------------------------
# J11: Emphasis (D05) — does the opening present the main subject of the takeaway?
# ---------------------------------------------------------------------------

J11_CODES = ["D05"]


def build_j11_emphasis_prompt(
    *, paragraph_id: str, takeaway: str, audience: str, sentences: list[dict[str, Any]]
) -> PromptSpec:
    """Build the J11 prompt comparing the opening paragraph with the document takeaway."""
    system_prompt = (
        "You are an independent structural judge performing Pass J11 (Emphasis).\n"
        "Read only the opening paragraph and decide what a reader would say the document is about. "
        "Then compare that with the main subject of the takeaway.\n\n"
        "Check ONLY the following fault:\n"
        f"{_format_fault_definitions(J11_CODES)}\n\n"
        "Guidance:\n"
        "- In subjects, give one entry: opening_subject (from the opening alone), main_subject (from "
        "the takeaway alone), and relation ('same', 'background', or 'narrower').\n"
        "- 'background' means the opening states the situation or problem that the main subject as a "
        "whole exists to address. This is a normal opening and is NOT a fault.\n"
        "- 'narrower' means the opening is built around one use, user, or part of the main subject, "
        "so the rest reads as an extra. Flag D05 only then.\n"
        "- Set finding.node to paragraph_id and sentence to 1.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )
    return _paragraph_pass_spec(
        system_prompt=system_prompt,
        instruction="Compare the subject of the opening with the takeaway:",
        payload={
            "paragraph_id": paragraph_id,
            "takeaway": takeaway,
            "audience": audience,
            "opening": sentences,
        },
        codes=J11_CODES,
        work_key="subjects",
        work_props={
            "opening_subject": {"type": "string"},
            "main_subject": {"type": "string"},
            "relation": {"type": "string", "enum": ["same", "background", "narrower"]},
        },
    )


# ---------------------------------------------------------------------------
# Single-Prompt Baseline (honest M2 gate comparison)
# ---------------------------------------------------------------------------


def _number_sentences(text: str) -> list[dict[str, Any]]:
    """Split prose into numbered sentences for localization in baseline review."""
    return [{"sentence": i, "text": s} for i, s in enumerate(split_sentences(text), start=1)]


def build_baseline_prompt(
    *,
    text: str,
    facts: list[Fact],
    glossary: list[GlossaryEntry],
    audience: str | None = None,
    takeaway: str | None = None,
) -> PromptSpec:
    """Build a strong single-prompt reviewer given prose, facts, glossary, and full catalog."""
    catalog_lines = [
        f"- {f.code} ({f.name}, level={f.level.value}): {f.definition} Example: {f.example}"
        for f in all_faults()
    ]
    all_codes = [f.code for f in all_faults()]

    system_prompt = (
        "You are an expert technical prose reviewer conducting a comprehensive single-pass audit.\n"
        "You are given the full prose text (with numbered sentences), a facts ledger, a terminology "
        "glossary, and the complete fault catalog below.\n\n"
        "Review methodically across all dimensions:\n"
        "1. Sentence-level faults (S01-S20): redundancy, claim-vs-text mismatch, multi-claim, "
        "vagueness, wrong subject, buried point, hedge-patch, dangling reference, category error, "
        "list overload, trailing/reductive definition, hidden actor, term drift, double/undefined term.\n"
        "2. Discourse link & coherence faults (L02-L11): lexical-only transitions, relation mismatch, "
        "answer-before-raise, false connectives ('so'/'then'/'thus'/'therefore'), missing contrast/result "
        "signals, unused setups, weak chains.\n"
        "3. Paragraph, section, and document faults (P01-P11, X01-X10, D01-D05): missing/unsupported "
        "claims, mode-switch to feature catalog, weak endings, duplicate claims, contradictions, "
        "feature tours, wrong detail level.\n"
        "4. Factual accuracy faults (F01-F07): contradictions with the facts ledger, unsupported "
        "quantitative/empirical claims, unsupported universal quantifiers ('every'/'all'/'always'/'never'), "
        "scope drift, stale numbers.\n"
        "5. Style patterns (Y01-Y10) only if clearly egregious.\n\n"
        "Fault Catalog:\n" + "\n".join(catalog_lines) + "\n\n"
        "Calibration:\n"
        "- Be thorough on genuine structural, logical, terminological, and factual faults.\n"
        "- Be disciplined on clean prose: do NOT manufacture nitpicks when the text is clear, "
        "coherent, and accurate.\n"
        "- Always provide the 1-based sentence number when a fault is localized to a sentence, "
        "plus concrete verbatim evidence.\n\n"
        f"{_PRECISION_DISCIPLINE}"
    )

    payload: dict[str, Any] = {
        "prose": text,
        "numbered_sentences": _number_sentences(text),
        "facts_ledger": _serialize_facts(facts),
        "glossary": _serialize_glossary(glossary),
    }
    if audience:
        payload["audience"] = audience
    if takeaway:
        payload["takeaway"] = takeaway

    user_prompt = (
        "Audit the following document against the fault catalog, facts ledger, and glossary:\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        "Respond with JSON containing key: findings (array of {code, node, sentence, message, evidence})."
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "findings": _findings_array_schema(all_codes),
        },
        "required": ["findings"],
    }
    return PromptSpec(
        system_prompt=system_prompt, user_prompt=user_prompt, expected_json_schema=schema
    )
