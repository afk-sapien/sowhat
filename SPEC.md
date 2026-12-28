# sowhat: structured prose with checkable intent

Working name is `sowhat`. Find and replace to rename. See "Names" at the end.

This file is the spec and the build plan. It is written for a coding agent and a human reviewer. Build milestone by milestone. Do not skip the eval in M0.

> Tool flags and APIs named here come from brief lookups. Verify each against current docs before wiring it in.

---

## 1. Problem

Language models write prose one sentence at a time. Each sentence sounds right next to its neighbor, and the paragraph still fails. The failures are faults of meaning:

- a sentence that is false but reads well
- a sentence that restates an earlier one
- a sentence that ignores what the previous sentence set up
- a paragraph that switches from argument to feature list halfway
- a claim in one section that contradicts another section

Pattern linters (Vale, slop-guard) do not see these. They match words. A model reviewing its own draft does not see them either, because it rates its own output too highly.

## 2. Idea

Treat prose like code.

1. Every unit of text is a **node** with declared intent: what it claims and what it adds.
2. Every node declares a **link** to an earlier node: a relation and a reason.
3. The same structure repeats at three levels: sentence, paragraph, section.
4. A **fault catalog** gives every known failure a stable code, like lint rules.
5. **Checks** run against the structure. Some are deterministic. Some use a model as an independent judge.
6. A **facts ledger** holds what is true. Claims cite it. Contradictions fail the build.
7. Renderers turn the source into Markdown, Typst, or LaTeX.

The declared intent has two uses. A human reviews claims and links, which is faster than reviewing prose. A judge compares the declared intent with what the text does.

## 3. Non-goals

- Not an AI-text detector. It checks whether prose works, whoever wrote it.
- Not a grammar checker. Delegate that.
- Not a WYSIWYG editor. The source is plain text in git.
- No automatic rewriting in v0. The tool reports faults. An agent or a human fixes them.

---

## 4. Data model

### 4.1 Hierarchy

```
Document
  Section            (may nest)
    Paragraph        (or a non-prose block: figure, table, equation, code, list)
      Sentence
```

Every level is a node. Every node has `id`, `claim`, and `link`.

### 4.2 Fields

**All nodes**

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Stable slug, unique in the document. Never positional. `s3` breaks on insert. Use `need-calcs`. |
| `claim` | yes | One plain sentence stating what this node asserts. A proposition, not a topic. "Digestion" is a topic. "Digestion drops the parent charge" is a claim. |
| `link` | yes | `{to, rel, why}`. See 4.3. |
| `status` | no | `planned`, `drafted`, `checked`, `approved`. Editing text resets it to `drafted`. |
| `author` | no | `human` or `agent`. |

**Sentence adds**

| Field | Required | Meaning |
|---|---|---|
| `text` | yes, unless `planned` | The prose. Markup passes through untouched. |
| `adds` | yes | What this sentence contributes that no earlier node did. |
| `facts` | no | IDs in the facts ledger that support the claim. |
| `cites` | no | Bibliography keys. |
| `defines` | no | Glossary terms this sentence defines. |

**Paragraph adds**

| Field | Required | Meaning |
|---|---|---|
| `role` | if the schema defines roles | The move this paragraph performs, e.g. `context`, `need`, `answer`. |
| `kind` | no | `prose` (default), `figure`, `table`, `equation`, `code`, `list`. Non-prose blocks carry `claim` and `link` too. |
| `sentences` | yes for strict prose | Ordered list. |
| `text` | no | Optional raw prose for lightweight paragraph-level sections (mutually exclusive with `sentences`). |
| `content` | yes for non-prose | Raw markup/content for `figure`, `table`, `equation`, `code`, `list` blocks. |
| `budget` | no | `{min_words, max_words}`. |

**Section adds**

| Field | Required | Meaning |
|---|---|---|
| `heading` | yes | Rendered heading. |
| `budget` | no | `{min_words, max_words}`. |
| `paragraphs` | yes | Ordered list. |
| `sections` | no | Nested sections. |

**Document adds**

| Field | Required | Meaning |
|---|---|---|
| `title` | no | Document title. |
| `schema` | no | Document type, e.g. `joss-paper`. |
| `audience` | yes | Who reads this and what they already know. |
| `takeaway` | yes | The one thing the reader should leave with. |
| `budget` | no | Word limits for the whole document. |
| `sections` | yes | Ordered list of section file paths (in `doc.yaml`) or inline sections. |
| `bibliography` | no | Path to bibliography file (e.g. `paper.bib`). |
| `exemplar` | no | One paragraph in the voice the document should have. Pass J10 compares each sentence with it. |
| `frontmatter` | no | Arbitrary YAML frontmatter passed through to rendered Markdown. |

### 4.3 Links

```yaml
link: {to: need-calcs, rel: answers, why: "need-calcs says the calculations are required. This names the software that does them."}
```

- `to` is the ID of an earlier node at the same level. The first node in a container uses `to: parent`.
- Every node has exactly one primary link. Optional `also:` holds secondary links.
- `why` must say something the relation name does not.

**Relations.** One small set serves all three levels.

| Relation | Meaning |
|---|---|
| `opens` | First unit. Sets the topic or context the parent's claim needs. |
| `raises` | States a problem, need, or question that the target creates. |
| `answers` | Resolves a problem, need, or question that the target raised. |
| `supports` | Gives evidence or a reason to believe the target. |
| `elaborates` | Adds detail to something the target already said. |
| `exemplifies` | Gives a concrete instance of the target. |
| `results` | States a consequence of the target. |
| `contrasts` | Opposes or qualifies the target. |
| `limits` | States where the target stops being true. |
| `continues` | Next item in a series the target started. |

`elaborates` and `continues` are the **weak relations**. A run of them means the text has become a catalog. Checks count them.

### 4.4 Source format

YAML, one file per section, plus a root file. Use block scalars for `text`.

```
paper/
  doc.yaml          # document fields, section order
  summary.yaml
  need.yaml
  facts.yaml
  glossary.yaml
  waivers.yaml      # human-only fault waivers
  verified.yaml     # human-only citation/status verification hashes
  sowhat.toml       # config
```

Parse with `ruamel.yaml` so comments and key order survive a round trip. Validate with pydantic models and publish a JSON Schema.

---

## Design Amendments (M0)

Agreed adjustments before implementation:

1. **Data model completions:** Added `content` for non-prose blocks, `budget` on `Paragraph`, optional raw `text` on `Paragraph` (for per-section strictness), and `title`/`sections`/`bibliography`/`frontmatter` on `Document`, plus a human-only `verified.yaml` lockfile for `F05` and status-reset hashes.
2. **Detect-mode adjustments:** `L06` (`answer-before-raise`) is `J` (since `link.to` only points backward); `S14` (`hidden-actor`) and `F06` (`stale-number`) are `H` (deterministic prefilter + judge confirmation) to avoid high false-positive rates on clean scientific prose; `S17` (`undefined-term`) is `H` when audience-dependent.
3. **Eval harness:** Supports both **structured YAML cases** (with realistic/deceptive agent metadata) and **raw-prose cases** (for `import`, blind passes, and the M2 baseline). Scores exact code recall, family/acceptable-code recall, and false positives per 100 sentences on clean cases.
4. **M2 gate:** Must beat a strong single-prompt baseline (given the same facts, glossary, and fault definitions) on recall at equal or lower false-positive rate on the clean cases.
5. **Judge batching:** J1 stays strictly blind (prefix-only, no metadata); J4 and J5 batch at paragraph level with per-sentence structured output to keep cost/latency practical.
6. **Style passes:** J8 (grouping, `S18`), J9 (reader test, `S19`), J10 (register, `S20`), and J11 (emphasis, `D05`) see the prose and never the sentence claims. J8 also gets the facts, J10 the exemplar, and J11 the takeaway. J10 runs only when `exemplar` is set.
7. **Deletion test:** J2 judges a sentence against the declared paragraph claim, which can be narrower than the paragraph's job. `S01` is dropped when J9, which never sees the claim, says the audience would notice the deletion.
8. **Term drift:** The deterministic `S15` check needs both names in the document. A confusable phrase used on its own can be correct, so J5 judges it.
9. **Paragraph openers:** J5 also gets the prose paragraph just before the one it reads, within the same section. A paragraph may open by pointing back to it, so that is not `S09`.
10. **Outside knowledge:** J8 reports where it learned that a grouping is false. When that is neither the prose nor the facts ledger, the code starts the message with `Check this fact:`. Asking the judge to write the label itself made it flag more correct groupings.
