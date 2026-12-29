# sowhat

**Structured prose with checkable intent** — a CLI, zero-dependency MCP server, and Agent Skill that treats technical writing like code.

Instead of pattern-matching AI vocabulary, `sowhat` attaches explicit `claim`, `adds`, and rhetorical `link` metadata to sentences, paragraphs, and sections, checks structure and factual ledgers deterministically, and runs **blind multi-pass judging** using your existing local coding-agent subscriptions (zero API keys required).

## What it finds

Each row is real output on an invented text from [evals/style/examples.yaml](evals/style/examples.yaml). Messages are shortened. The last column is a version that `sowhat` did not flag.

| Sentence | What `sowhat` said | Not flagged |
|---|---|---|
| "Patients over 65 should take half a dose, have their kidney function tested every year, and store the bottle below 25 °C." | `S18` misleading-grouping: "implies that younger patients need not store the bottle below 25 °C." | "Patients over 65 should take half a dose, have their kidney function tested every year, and be checked for dizziness at each visit." |
| "The correction does not imply that observers were careless." | `S19` answers-the-critic: "defends against a charge that observers were careless, which the text never raises." | "The correction assumes that birds do not move between counts, so mobile flocks are overcounted." |
| "It deals with gaps in the weight readings and comes up with a swarm date for each hive." | `S20` wrong-register: "'deals with' does not say how gaps are treated (e.g., interpolated or excluded)." | "It fills gaps in the weight readings and estimates a swarm date for each hive." |

It also misses things. A single run can miss a fault that the next run finds, and it does not catch sentences that are only hard to follow.

**One strong prompt may be enough for you.** It costs far less, and `sowhat` has not been shown to beat it. See [Benchmark Results](#benchmark-results).

## How it works

Each sentence declares what it claims, what it adds, and how it links to an earlier node:

```yaml
# summary.yaml
id: summary
heading: Summary
claim: latticekit reads, edits, and analyzes crystal structures stored in a standard format.
link: {to: parent, rel: opens, why: "States what the software is before any section argues for it."}
budget: {max_words: 120}
paragraphs:
  - id: summary-p1
    role: overview
    claim: latticekit reads, edits, and analyzes crystal structures stored in a standard format.
    link: {to: parent, rel: opens, why: "It carries the whole summary, from the subject to one example."}
    sentences:
      - id: what-it-is
        text: >-
          latticekit provides Python tools to read, edit, and analyze crystal structures.
        claim: "latticekit is a Python package for reading, editing, and analyzing crystal structures."
        adds: "Names the software and its main subject."
        link: {to: parent, rel: opens, why: "A reader needs the subject before any detail about it."}
        facts: [lk-edit, lk-properties]
      - id: operations
        text: >-
          Users can build supercells, substitute atoms, and compute properties that follow from the structure, such as density, cell volume, and space group.
        claim: "latticekit edits structures and computes properties of them."
        adds: "The operations behind the words edit and analyze."
        link: {to: what-it-is, rel: elaborates, why: "The opening names three kinds of work. This says what they consist of."}
        facts: [lk-edit, lk-properties]
      - id: diffraction
        text: >-
          A separate module predicts the peak positions and intensities of powder diffraction patterns.
        claim: "latticekit predicts powder diffraction patterns."
        adds: "The one specialized use, kept to one sentence."
        link: {to: operations, rel: continues, why: "Diffraction is a use beyond the general operations."}
        facts: [lk-diffraction]
```

Review the argument without reading a single line of prose (`sowhat outline`, shortened here):

```text
## Summary (summary)
  * summary-p1 [role=overview]
    - what-it-is   [opens -> parent]          latticekit is a Python package for reading, editing, and analyzing crystal structures.
    - operations   [elaborates -> what-it-is] latticekit edits structures and computes properties of them.
    - diffraction  [continues -> operations]  latticekit predicts powder diffraction patterns.
```

When a draft drifts, `sowhat check` + blind judges pinpoint exact fault codes and nodes (not vague advice):

```text
ERROR F01 [s0] (judge:J4): Claim asserts instruments measure mass directly; ledger fact 'ms-measures-mz' states instruments measure m/z.
WARN  L09 [s1] (judge:J2): Introduces three calculation inputs that sentences 3–5 never pick up.
WARN  P05 [p1] (deterministic:graph): Paragraph switches from argument to a trailing chain of 2 weak relations.
WARN  S09 [s3] (judge:J5): Demonstrative 'these fields' has no antecedent in the current or preceding sentence.
```

See the full worked example in [examples/latticekit/](examples/latticekit/summary.yaml). latticekit is an invented package.

### Style checks

Four judge passes look for faults that survive when every sentence is true and has a claim:

| Fault | Question the judge answers |
|---|---|
| `S18` misleading-grouping | What would a reader wrongly conclude from how these items are grouped? |
| `S19` answers-the-critic | Would the stated audience notice if this sentence were deleted? The judge never sees the claim. |
| `S20` wrong-register | Does this sentence sound like the exemplar? Runs only when `doc.yaml` sets `exemplar:`. |
| `D05` wrong-emphasis | Does the opening present the main subject of the takeaway, or only one use of it? |

An `S18` finding that starts with `Check this fact:` rests on the model's own knowledge, so verify it before you edit.

They were built on a few examples, and subtle cases still get through. See [evals/RESULTS.md](evals/RESULTS.md).

## Benchmark Results

**`sowhat` has not been shown to beat a single strong prompt.** On text it was never tuned on, one prompt found as many faults with far fewer model calls.

These numbers were measured before the style checks (`S18`, `S19`, `S20`, `D05`) and the changes to `S01`, `S09`, and `S15` were added. They have not been measured again.

The held-out set is 20 paragraphs from published JOSS papers, each in its original form and with two seeded faults (40 faults). Both systems used the same model, Claude Opus 5.6. Each cell gives run 1 / run 2.

| Held-out set | `sowhat` full | Single strong prompt |
|---|---:|---:|
| Exact fault found (of 40) | 36 / 35 | 37 / 38 |
| Same fault family found (of 40) | 39 / 39 | 40 / 40 |
| Findings per 100 original sentences | 93 / 97 | 47 / 47 |
| Model calls | 745 / 745 | 40 / 40 |

A later, smaller test did not settle it either. It used private drafts by one author, and the current `sowhat` with only the paragraph passes (`J5,J8,J9,J10,J11`):

| Private drafts | `sowhat` paragraph passes | Single strong prompt |
|---|---:|---:|
| Sentences the author wanted changed, flagged for any reason (of 9) | 7 | 4 |
| Findings on two current papers (120 sentences) | 9 | 11 to 16 |
| Model calls for those two papers | 94 | 2 |

The first row favors `sowhat`, because most of those 9 sentences came from its own findings. The author also looked at five findings that only the prompt raised, and clearly agreed with none. Nobody checked the findings of `sowhat` the same way.

What is not known:

- Only two of the three planned held-out runs finished.
- Nobody has labelled the findings on the original held-out text. Real prose has real faults, so they are not confirmed false alarms.
- Every held-out case is one paragraph, so the cross-section checks were not tested.

Figures from the development suite came from cases used during development, so they do not show how `sowhat` does on new text. Both sets are described in [evals/RESULTS.md](evals/RESULTS.md).

## Quick start

```bash
uv sync
uv run sowhat init my-paper --schema joss-paper      # scaffold planned skeleton
uv run sowhat audit existing.md --schema joss-paper  # quick prose/style/budget audit
uv run sowhat import existing.md --out my-paper      # import existing Markdown into YAML
uv run sowhat outline my-paper                       # human review view (claims + links only)
uv run sowhat check my-paper                         # deterministic + style checks + waivers
uv run sowhat brief my-paper                         # prioritized revision instructions
uv run sowhat render my-paper --to md|typst|latex    # prose + source map
uv run sowhat graph my-paper --to mermaid|dot|argdown
uv run sowhat diff v1/ v2/                           # claim & link diff
```

## Zero-API-key judging (local subscriptions)

1. **Host-agent subagent loop (CLI / MCP / Skill):**
   - `uv run sowhat annotate prepare my-paper --out ann.json` → subagent infers initial claims/links for imported Markdown → `uv run sowhat annotate apply my-paper --in annotations.json`
   - `uv run sowhat judge prepare my-paper --out blind.json` → emits deduplicated **blind** JSON task packets (J1 strips all declared claims/links)
   - Spawn a fresh subagent on your existing subscription → `uv run sowhat judge apply my-paper --verdicts verdicts.json`
   - Ready-to-use Agent Skill: [skills/sowhat/SKILL.md](skills/sowhat/SKILL.md)
2. **Local subscription CLI (cross-model judging):**
   ```bash
   uv run sowhat check my-paper --judge --provider claude   # or codex, gemini, ollama
   ```

## Cost & performance

- **Deterministic + style checks (`sowhat check`):** Free, runs locally in ~10 ms per 1,000 words.
- **Judge passes (`--judge` / subagent):**
  - **$0 extra** when run through an existing Claude, Codex, Gemini, or Ollama setup via the subagent loop or local CLI.
  - On metered APIs, the number of calls depends on which passes you select. `J1` to `J3` run once per sentence and make up most of them, and the price depends on the model. Measured on Claude Opus 5.6 at list price, the paragraph passes (`--passes J5,J8,J9,J10,J11`) took 94 calls and $1.80 for two papers with about 2,300 words in total. All passes on the same papers would be 582 calls. That was not run, but at the same price per call it would be about $11.
  - Subsequent edits only re-run changed/dependent nodes thanks to SHA-256 content caching (`.sowhat/judge_cache.json`).

## MCP server

Point Claude Code, Codex, Antigravity, or Cursor at the zero-dependency stdio MCP server:

```json
{
  "mcpServers": {
    "sowhat": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/sowhat", "sowhat", "mcp"]
    }
  }
}
```

## Development

```bash
uv run pytest
uv run ruff check .
uv run python evals/run.py --runner deterministic
```

## License

[MIT](LICENSE)
