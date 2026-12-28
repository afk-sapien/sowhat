# sowhat

**Structured prose with checkable intent** — a CLI, zero-dependency MCP server, and Agent Skill that treats technical writing like code.

Instead of pattern-matching AI vocabulary, `sowhat` attaches explicit `claim`, `adds`, and rhetorical `link` metadata to sentences, paragraphs, and sections, checks structure and factual ledgers deterministically, and runs **blind multi-pass judging** using your existing local coding-agent subscriptions (zero API keys required).

## Example

Each sentence declares what it claims, what it adds, and how it links to an earlier node:

```yaml
# summary.yaml
id: summary
heading: Summary
claim: peptacular performs the sequence calculations that proteomics needs on one shared ProForma 2.1 model.
link: {to: parent, rel: opens, why: "States what the software is before arguing for it."}
budget: {max_words: 120}
paragraphs:
  - id: summary-p1
    role: overview
    claim: Proteomics needs calculations on sequences, and peptacular performs them on one shared representation.
    link: {to: parent, rel: opens, why: "Single overview paragraph."}
    sentences:
      - id: field-measures
        text: >-
          Mass spectrometry-based proteomics identifies peptides and proteins
          from the mass-to-charge ratios (m/z) of their ions and fragments.
        claim: The field identifies peptides and proteins from m/z values of ions and fragments.
        adds: Names the field and what instruments measure.
        link: {to: parent, rel: opens, why: "Non-specialists need what is measured before hearing what software does."}
        facts: [ms-measures-mz]
        defines: [m/z]
      - id: need-calcs
        text: >-
          Relating those values to an amino acid sequence requires calculations
          that account for chemical modifications, charge states, and isotope
          composition [@angel-2012].
        claim: Connecting m/z values to a sequence requires calculations depending on three properties.
        adds: States the calculation need and its three inputs.
        link: {to: field-measures, rel: raises, why: "Measured m/z values are useless until related to sequences."}
        cites: [angel-2012]
      - id: what-it-is
        text: >-
          peptacular is a Python library that performs these calculations,
          returning the mass, m/z, isotope envelope, and fragment ions of a sequence.
        claim: peptacular performs the calculations that need-calcs requires.
        adds: Names the software and what its calculations return.
        link: {to: need-calcs, rel: answers, why: "Names the software meeting the need raised above."}
        facts: [pt-mass, pt-fragment, pt-isotope]
```

Review the argument without reading a single line of prose (`sowhat outline`):

```text
## Summary (summary)
  * summary-p1 [role=overview]
    - field-measures  [opens -> parent]      The field identifies peptides and proteins from m/z values.
    - need-calcs      [raises -> field-measures]  Connecting m/z values to a sequence requires 3 inputs.
    - what-it-is      [answers -> need-calcs]     peptacular performs the calculations need-calcs requires.
```

When a draft drifts, `sowhat check` + blind judges pinpoint exact fault codes and nodes (not vague advice):

```text
ERROR F01 [s0] (judge:J4): Claim asserts instruments measure mass directly; ledger fact 'ms-measures-mz' states instruments measure m/z.
WARN  L09 [s1] (judge:J2): Introduces three calculation inputs that sentences 3–5 never pick up.
WARN  P05 [p1] (deterministic:graph): Paragraph switches from argument to a trailing chain of 2 weak relations.
WARN  S09 [s3] (judge:J5): Demonstrative 'these fields' has no antecedent in the current or preceding sentence.
```

See the full worked example in [examples/peptacular/](examples/peptacular/summary.yaml).

## Benchmark Results

**`sowhat` has not been shown to beat a single strong prompt.** On text it was never tuned on, one prompt found as many faults with far fewer model calls.

The held-out set is 20 paragraphs from published JOSS papers, each in its original form and with two seeded faults (40 faults). Both systems used the same model, Claude Opus 5.6. Each cell gives run 1 / run 2.

| Held-out set | `sowhat` full | Single strong prompt |
|---|---:|---:|
| Exact fault found (of 40) | 36 / 35 | 37 / 38 |
| Same fault family found (of 40) | 39 / 39 | 40 / 40 |
| Findings per 100 original sentences | 93 / 97 | 47 / 47 |
| Model calls | 745 / 745 | 40 / 40 |

What is not known:

- Only two of the three planned runs finished.
- Nobody has labelled the findings on the original text. Real prose has real faults, so they are not confirmed false alarms.
- Every case is one paragraph, so the cross-section checks were not tested.

Earlier figures from the 26-case suite came from cases used during development, so they do not show how `sowhat` does on new text. Both sets are described in [evals/RESULTS.md](evals/RESULTS.md).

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
  - On metered APIs, a full ~1,750-word JOSS paper runs ~30–180 deduplicated tasks depending on which passes you select (`J4`+`J5`+`J6`+`J7` paragraph/section passes ≈ 60–80 KB total; adding per-sentence `J1`–`J3` ≈ 250–350 KB total), roughly **$0.15–$1.00** on a mid-tier model cold.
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
