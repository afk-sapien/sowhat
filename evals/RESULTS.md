# Evaluation Results

Tracks recall, clean-case false positives per 100 sentences, and runtime across milestones.

## Dataset Inventory

- **Seed fault cases:** 13 (`evals/cases/*.yaml`, 25 expected faults across 21 codes)
- **Clean control cases:** 13 (`evals/clean/*.yaml`, 61 sentences across 13 scientific domains, including 2 multi-section documents)
- **Total eval corpus:** 26 cases, 2,046 words. All cases are shuffled and anonymized (`case_01`..`case_26`) before blind judging.

## Benchmark Runs (26-case eval suite)

| Milestone | Runner | Exact Recall | Family Recall | Clean FP / 100 sents | Notes |
|---|---|---:|---:|---:|---|
| M0 | `noop` | 0.0% (0/25) | 0.0% (0/25) | 0.00 (0 / 61) | Harness, schema validation, and 26-case baseline established. |
| M1 | `deterministic` | 36.0% (9/25) | 44.0% (11/25) | 0.00 (0 / 61) | Pure Python (~0.01s / 1k words); `S11` demoted to prefilter-only after real-paper testing. |
| M2 | `baseline` (strong single-prompt, strict index) | 64.0% (16/25) | 68.0% (17/25) | 1.64 (1 / 61) | Single prompt given full prose + facts + glossary + all 70 fault definitions; lost 4 hits to raw-text sentence index drift. |
| M2 | `baseline` (strong single-prompt, lenient index) | 80.0% (20/25) | 88.0% (22/25) | 1.64 (1 / 61) | Same baseline ignoring sentence-index drift; still misses budget (`X07`) and emits 1 clean FP (`F02`). |
| **M2** | **`sowhat` (deterministic + J1–J7 blind subagent)** | **84.0% (21/25)** | **92.0% (23/25)** | **0.00 (0 / 61)** | **Passes M2 gate: higher exact & family recall than both strict and lenient baselines at 0.00 clean FP, with exact node-ID localization.** |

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
