# Evaluation Results

Tracks recall, clean-case false positives per 100 sentences, and runtime across milestones.

## Held-out Set

Measured before the style checks (`S18`, `S19`, `S20`, `D05`) and the changes to `S01` and `S15` below. Not measured again since.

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

## Single Prompt on Private Drafts

A small follow-up on five texts by one author, not published here. The single prompt had the full fault list, the takeaway, the audience, and a paragraph in the approved voice. It ran three times on each text (15 calls, $1.34 at list price). `sowhat` ran the paragraph passes only (`J5,J8,J9,J10,J11`). Both used Claude Opus 5.6.

| Measure | `sowhat` paragraph passes | Single strong prompt |
|---|---:|---:|
| Sentences the author wanted changed, flagged for any reason | 7/9 | 4/9 in each run |
| Findings on two current papers (120 sentences) | 9 | 11, 15, 16 |
| Model calls for those two papers | 94 | 2 per run |

**This does not show that either one is better.**

- Most of the 9 sentences are known because `sowhat` flagged them first, so that row favors `sowhat`. Two were found another way. `sowhat` flagged neither and the prompt flagged one.
- "For any reason" is lenient. Some findings gave a different reason from the author's.
- The author was shown five findings that only the prompt raised, picked by an agent from those it repeated. The author rejected three, one of them with some doubt, called one a possible issue, and could not judge one from the excerpt shown. None was a clear yes.
- The other findings, including those of `sowhat`, were not labelled in this way. Five labels from one author are too few for a false alarm rate.
- Some of these texts were used to develop `sowhat`, so this is development data, not a held-out result.

## Development Suite Inventory

These cases were used while building `sowhat`, so their scores do not show how it does on new text.

- **Fault cases:** 20 (`evals/cases/*.yaml`, 33 expected faults)
- **Clean cases:** 14 (`evals/clean/*.yaml`, 68 sentences, including 2 multi-section documents)
- **Style examples:** 30 short texts (`evals/style/examples.yaml`), described under Style Checks

The runs in the next table used an earlier suite of 26 cases. One of its clean cases has since been replaced, because its summary opened on one use of the package and not on the package itself. That is now a fault (`D05`).

## Development Runs (earlier 26-case suite)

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

## Style Checks

Passes J8 to J11 look for four faults: misleading-grouping (`S18`), answers-the-critic (`S19`), wrong-register (`S20`), and wrong-emphasis (`D05`). **Everything in this section is development data.** All runs used Claude Opus 5.6, once per text.

**Style examples for the new faults.** The first 16 of these 20 texts were written before the prompts. Four subtler ones were added before the only prompt revision, which changed J9 and J10.

| Fault | Caught, first prompts | Caught, after the revision | Near misses flagged, first | After |
|---|---:|---:|---:|---:|
| `S18` | 2/2 | 2/2 | 1/2 | 0/2 |
| `S19` | 2/3 | 3/3 | 0/3 | 0/3 |
| `S20` | 3/3 | 3/3 | 0/3 | 0/3 |
| `D05` | 2/2 | 2/2 | 0/2 | 0/2 |

The `S18` near miss was a mistake in the example, which gave one reason for three separate instructions. The example was corrected, not the prompt.

**Public cases.** All 8 expected faults in the 7 new fault cases were caught. These cases were written after the prompts and are blunter than real drafts. The new clean summary had no findings. The new clean statement of need had 5 warnings, one of them from a new check: `D05` treats the section as the opening of a paper when it is judged alone.

**Private examples.** Six passages that an author rejected in a real draft, which are not published here. Judged inside their paragraph, 3 of 6 were caught for the author's reason, 1 in part, and 2 were missed. Before the change it was 1 of 6, with 1 more in part. The two approved paragraphs got no new findings, and two false warnings on one of them are gone.

**Clean cases.** The 12 clean cases that did not change had 49 findings before and 49 after. One `S01` went away and one `S18` appeared. The saved J1 to J7 answers were reused, since those prompts did not change. The M2 row above reports 0 on the earlier suite. That run used a different judge setup, and the result did not repeat here.

What changed besides the new passes:

- **`S01`:** J2 compares a sentence with the declared paragraph claim, so it could call a sentence about the audience deletable. The finding is now dropped when J9, which never sees the claim, says the reader would notice. J9 says that about most sentences, so ten more texts test whether the rule hides real `S01` faults:

  | Target sentence | Texts | `S01` raised by J2 | Dropped by the rule |
  |---|---:|---:|---:|
  | True, on topic, and deletable | 6 | 6 | 0 |
  | Useful to the reader but outside the claim | 4 | 3 | 3 |

  All ten were written before either pass ran on them, and no prompt was changed. The deletable sentences are blunt, so this does not show what happens with subtle padding.
- **`S15`:** The deterministic check flagged a confusable phrase even when it was the right word. It now needs both names in the document. A wrong name used alone is left to J5.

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
