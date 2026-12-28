# Evaluation Results

Tracks recall, clean-case false positives per 100 sentences, and runtime across milestones.

## Held-out Set

20 paragraphs from published JOSS papers, never used to tune `sowhat`. Each appears in its original form and with two seeded faults: 40 cases, 40 faults. Both systems got the same text, facts, and glossary, and used Claude Opus 5.6.

| Runner | Run | Exact Recall | Family Recall | Findings / 100 original sents | Model calls | API list price |
|---|---:|---:|---:|---:|---:|---:|
| `sowhat` (deterministic + J1–J7) | 1 | 36/40 | 39/40 | 93 | 745 | $12.24 |
| `sowhat` (deterministic + J1–J7) | 2 | 35/40 | 39/40 | 97 | 745 | $12.32 |
| Single strong prompt | 1 | 37/40 | 40/40 | 47 | 40 | $1.02 |
| Single strong prompt | 2 | 38/40 | 40/40 | 47 | 40 | $1.03 |

**A single strong prompt found as many faults with far fewer calls.** The recall gap of one to three faults is too small to rank the two systems.

Limits:

- Three runs were planned and two finished. The partial third run is not counted.
- The findings on original text are unlabelled. Real prose has real faults, so they are not confirmed false alarms.
- An agent wrote the seeded faults, and some are blunter than faults that occur naturally.
- Every case is one paragraph, so the cross-section checks (X and D codes) were not tested.
- `F07` (fact not verified by a human) is excluded, because an agent wrote every fact in this set.
- The judge was given the expected JSON format, as `sowhat judge prepare` does. `sowhat check --judge` in v0.1.0 did not send it and can lose findings, so these scores do not describe that command.
- The cases are not in this repository.

## Development Suite Inventory

These cases were used while building `sowhat`, so their scores do not show how it does on new text.

- **Seed fault cases:** 13 (`evals/cases/*.yaml`, 25 expected faults across 22 codes)
- **Clean control cases:** 13 (`evals/clean/*.yaml`, 61 sentences across 13 scientific domains, including 2 multi-section documents)
- **Total eval corpus:** 26 cases, 2,046 words. All cases are shuffled and anonymized (`case_01`..`case_26`) before blind judging.

## Development Runs (26-case suite)

| Milestone | Runner | Exact Recall | Family Recall | Clean FP / 100 sents | Notes |
|---|---|---:|---:|---:|---|
| M0 | `noop` | 0.0% (0/25) | 0.0% (0/25) | 0.00 (0 / 61) | Harness, schema validation, and 26-case baseline established. |
| M1 | `deterministic` | 36.0% (9/25) | 44.0% (11/25) | 0.00 (0 / 61) | Pure Python (~0.01s / 1k words); `S11` demoted to prefilter-only after real-paper testing. |
| M2 | `baseline` (strong single-prompt, sentence position ignored) | 80.0% (20/25) | 88.0% (22/25) | 1.64 (1 / 61) | Single prompt given full prose + facts + glossary + all 70 fault definitions. Misses budget (`X07`) and emits 1 clean FP (`F02`). |
| M2 | `sowhat` (deterministic + J1–J7 blind subagent) | 84.0% (21/25) | 92.0% (23/25) | 0.00 (0 / 61) | Scored with sentence position required, so not directly comparable to the row above. |

A stricter `baseline` score was removed because `evals/run.py` could count correct answers as misses. The scorer is fixed, but the score needs a new model run, so it is not reported.

### What the M2 eval caught and fixed
- **Bug 1 (indexing):** `apply_judge_verdicts` originally emitted 1-based sentence indices while deterministic checks and eval cases use 0-based indices; fixed by resolving 0-based `sentence_index` directly from the document graph.
- **Bug 2 (`compare_j1_blind`):** Initial Jaccard bag-of-words overlap (`< 0.25`) caused false `S03` mismatches on concise-vs-verbose paraphrases; switching to light-stemmed symmetric containment (`< 0.20`) and compatible near-synonym relation pairs dropped clean-case FPs from 17 to **0** while preserving recall.
- **Remaining 4 exact misses (`sowhat`):** 3 secondary codes on the densely packed 5-fault `bad-closer` sentence (`S02`, `S13`, `S09`, where `S06`, `S10`, `S15`, `P06` were caught) and `F04` alongside `F01` on `false-fluent` (family hit).

## Real-World Case Study (JOSS paper before/after editing)

Blind A/B run on two real revisions of a JOSS paper (~10 hours of human editing apart): **Draft 1 (2,208 words)** vs. **Draft 2 (1,785 words)** using `sowhat import` → `sowhat annotate` → deterministic checks + 4 independent blind judge passes (`J1`, `J5`, `J6`, `J7`):

- **Fixed between Draft 1 and Draft 2 (caught on Draft 1, gone on Draft 2):**
  - JOSS word budget (`D04`: 2,083 → 1,630 body words)
  - Long-reach links (`L10`: 4 → 1)
  - Category errors (`S10`: 2 → 0)
  - Kitchen-sink multi-job paragraph (`P08`: 1 → 0)
  - Close-reading faults (`J5`: 7 → 4) and passive-voice prefilters (`S14`: 20 → 3, -85%)
- **Real subtle faults surfaced in Draft 2 across multi-pass judging:**
  - Unannounced subsystem (`X06`, `J6`): a dedicated `Software design` subsection had been dropped from `Summary`.
  - Weak closing aside (`P06`, `J7` + `L02`, `J1`): both judges independently flagged a brief administrative non-duplication aside at the end of `Research impact statement`.
  - Compression cramming (`S04`, `J1`): 4 sentences combined unrelated claims after cutting 450 words, plus 3 pronoun/demonstrative slips (`S09`, `J5`) and 1 flat 8-item plot list (`S11`, `J5`).
