---
name: sowhat
description: Write, check, judge, and revise structured technical prose with checkable claims, rhetorical links, and zero-API-key blind subagent judging.
---

# sowhat Agent Skill

Use `sowhat` whenever drafting or editing technical prose (papers, design docs, RFCs, READMEs) so every sentence, paragraph, and section carries a checkable `claim`, explicit `adds`, and rhetorical `link`.

This workflow requires **zero external API keys**. It works directly inside subscription-based coding agents (Claude Code, Codex, Gemini/Antigravity) using deterministic checks + blind subagent judging or cross-model CLI judging.

## Hard Rules (Never Violate)

1. **NEVER edit `waivers.yaml`** — fault waivers are human-only.
2. **NEVER edit `verified.yaml` or set `verified_by: human`** in `facts.yaml` — verification locks are human-only.
3. **NEVER use positional node IDs** (`s1`, `p2`). Use stable semantic slugs (`need-calcs`, `one-representation`).
4. **NEVER let a blind judge subagent read project YAML files** (`doc.yaml`, section YAMLs, `facts.yaml`). Hand it ONLY the blind JSON task bundle from `sowhat judge prepare` / `sowhat_prepare_judge`.
5. **NEVER patch wording without checking the claim first.** Fix broken structure (`claim`, `adds`, `link`) before rewriting `text`.

---

## Six-Step Workflow

### 1. Frame the Document
Create or verify the root project files before writing any prose:
- `doc.yaml`: declare `audience` (who reads this and what they already know), `takeaway` (the single conclusion the reader should leave with), optional `schema` (e.g. `joss-paper`), and `budget`. Add `exemplar` when the human has approved a paragraph whose voice the document should match.
- `facts.yaml`: record verifiable claims with `id`, `statement`, `source`, and `verified_by: agent` (a human upgrades to `verified_by: human` after checking).
- `glossary.yaml`: declare canonical `term`, `definition`, and `forbidden_aliases`.

If starting from an existing Markdown draft, bootstrap the project first:
```bash
sowhat import draft.md --out ./paper
```
(Or MCP tool `sowhat_import`.)

### 2. Build the Skeleton (`status: planned`)
Draft the argument **without prose**:
- Write every section, paragraph, and sentence node with `status: planned`, `claim`, `adds`, and `link: {to, rel, why}`.
- Pick strong relations (`opens`, `raises`, `answers`, `supports`, `exemplifies`, `results`, `contrasts`, `limits`). Avoid chains of weak relations (`elaborates`, `continues`).
- Validate and check the skeleton:
  ```bash
  sowhat validate ./paper
  sowhat check ./paper
  sowhat outline ./paper
  ```
- Show the `sowhat outline` output to the human reviewer so structural flaws are caught before spending effort on prose.

### 3. Draft Prose Sentence-by-Sentence
Once the skeleton is approved:
- Fill in `text` for each sentence so it delivers its exact `claim` and `adds` (nothing more, nothing less).
- Attach supporting `facts`, `cites`, and `defines` lists.
- Change `status: planned` to `status: drafted`.

### 4. Run Deterministic Checks
Run fast, zero-cost structural, link, fact-verification, glossary, and budget checks:
```bash
sowhat check ./paper
```
(Or MCP tool `sowhat_check`.)

Fix all deterministic errors (`L01`, `L05`, `L10`, `L11`, `P05`, `P10`, `S16`, `X01`, `X07`, `X09`, `D01`, `D03`, `D04`, `F05`, `F07`) before invoking a judge.

### 5. Run the Blind Judge Loop (Zero API Keys)

Choose either the **Blind Subagent Loop** (in-host, works in Claude Code, Codex, and Gemini/Antigravity) or **Cross-Model CLI Judging**:

#### Option A: Blind Subagent Loop (Recommended in-host)
1. **Prepare blind judge tasks** (strips author metadata/claims/links from J1 coherence tasks):
   - CLI: `sowhat judge prepare ./paper --out .sowhat/judge_tasks.json`
   - MCP: call `sowhat_prepare_judge(path="./paper", model="subagent")`
2. **Spawn a fresh, isolated subagent** (e.g., Claude Code `Agent` tool, Codex subagent, or Antigravity `invoke_subagent`) with:
   - ONLY the blind JSON task bundle (paste or point only to the bundle — explicitly instruct the subagent NOT to read the project YAML files).
   - Instructions to evaluate each task strictly against the provided criteria and return valid JSON verdicts matching the requested schema.
3. **Apply verdicts & generate brief**:
   - CLI: `sowhat judge apply ./paper --verdicts .sowhat/verdicts.json`
   - MCP: call `sowhat_apply_judge(path="./paper", verdicts_json=<subagent JSON>)`
   This merges judge verdicts with deterministic checks, saves `.sowhat/last_report.json`, and returns the revision brief.

#### Option B: Cross-Model CLI Judging
Use a separate subscription CLI as an independent judge (e.g., draft in Claude, judge with Codex or Gemini):
```bash
sowhat check ./paper --judge --provider <claude|codex|gemini>
```

### 6. Revise from `sowhat brief`
Generate or read the prioritized revision brief:
```bash
sowhat brief ./paper
```
(Or MCP tool `sowhat_brief`.)

For each reported fault:
1. Inspect the fault definition if unsure: `sowhat explain <CODE>` (or `sowhat_explain`).
2. **Rebuild the node's `claim`, `adds`, and `link` first** if the fault is structural (`S01`–`S04`, `L02`–`L09`, `P01`–`P08`, `X02`–`X06`).
3. Rewrite `text` to match the updated `claim` and reset `status: drafted`.
4. **If a human or a check rejects the same paragraph twice, stop patching it.** Delete its sentences, write down what its reader needs, and rebuild its claims from scratch. Fixing the last flagged sentence tends to create the next fault.
5. **Check dependent nodes**: inspect any later node whose `link.to` or `also` points to the node you edited, and update their `link.why` or prose if the premise shifted.
6. Re-run Steps 4–5 until no unwaived errors or target warnings remain.
7. Render final output:
   ```bash
   sowhat render ./paper --to md --out paper.md
   sowhat render ./paper --to typst --out paper.typ
   sowhat render ./paper --to latex --out paper.tex
   ```

---

## Quick Reference

### Link Relations
- **Strong**: `opens`, `raises`, `answers`, `supports`, `exemplifies`, `results`, `contrasts`, `limits`
- **Weak** (avoid chains): `elaborates`, `continues`

### Fault Prefixes
- `S01`–`S20`: Sentence clarity, fidelity, redundancy, terminology, grouping, register
- `L01`–`L11`: Link structure, coherence, connectives, reach, weak chains
- `P01`–`P11`: Paragraph claim rollup, mode-switch, contradictions, budgets
- `X01`–`X10`: Section schema, feature-tour, cross-section consistency
- `D01`–`D05`: Document audience, takeaway, schema order, total budget, emphasis
- `F01`–`F07`: Fact ledger accuracy, scope, citations, human verification locks
- `Y01`–`Y10`: Style patterns (external linters)

### MCP Tools (`sowhat mcp`)
| Tool | Purpose |
|---|---|
| `sowhat_validate` | Validate YAML files against pydantic schemas |
| `sowhat_outline` | Print claims and links without prose |
| `sowhat_render` | Render to `md`, `typst`, or `latex` |
| `sowhat_explain` | Look up fault catalog definitions |
| `sowhat_check` | Run deterministic checks |
| `sowhat_prepare_judge` | Build blind JSON judge task bundle for a fresh subagent |
| `sowhat_apply_judge` | Apply subagent verdicts, merge with deterministic checks, emit brief |
| `sowhat_brief` | Generate revision brief from `.sowhat/last_report.json` |
| `sowhat_graph` | Export link graph (`mermaid`, `dot`, `argdown`) |
| `sowhat_import` | Import Markdown into a new sowhat project |
