# Changelog

## Unreleased

### Fixed

- **Output:** LaTeX escapes special characters in the visible text of `\href`, `\hyperref`, and `\textcolor`. Before, a `%` there cut off the rest of the line.

## 0.2.0 (2026-12-28)

### Added

- Four style checks: misleading-grouping (`S18`), answers-the-critic (`S19`), wrong-register (`S20`), and wrong-emphasis (`D05`).
- `exemplar:` in `doc.yaml`: a paragraph in the voice the document should have, used by `S20`.
- `S18` findings that rest on the model's own knowledge start with `Check this fact:`.
- `--force` for `sowhat init` and `sowhat import`.
- Tests run on GitHub for Linux, macOS, and Windows.

### Changed

- The close-reading pass sees the paragraph before the one it reads, so an opener such as "those steps" is not reported as `S09`.
- `S01` is dropped when a second pass, which never sees the claim, says the reader would notice the deletion.
- `sowhat init` and `sowhat import` stop when a project already exists. Before, they overwrote it.
- An incomplete judge run says how many tasks were not checked and exits with 1. In JSON it returns an object with `findings` and `unchecked`. Complete runs still return a list.
- A link to a paragraph or section from inside it is now `L01`, even when it uses the ID.
- An unknown table in `sowhat.toml` is an error.
- Blockquotes and raw HTML are imported unchanged, so their prose is no longer checked.

### Fixed

- **Judging:** one failed call no longer loses the whole run. Invalid replies and skipped tasks no longer count as clean. `--agree` no longer drops saved findings. `sowhat.toml` severities, `--only`, and `--level` now apply to judge findings.
- **Saving:** long indented code lines are no longer split, author comments survive, and annotations on sections written inside `doc.yaml` are saved.
- **Import:** a heading such as "Glossary" or "Facts" no longer breaks the project. Indented code, underlined headings, and `---` breaks are read correctly, and a wrapped line that starts with a number such as "2019." stays in its sentence.
- **Checks:** fixes to stale numbers (`F06`), universal claims (`F03`), term drift (`S15`), and single-file checks (`L01`). `banned_punctuation` in `sowhat.toml` works.
- **Output:** LaTeX and Typst escape characters that used to drop text or break the build. `--include-planned` works for both. `sowhat diff` reports moved and reordered nodes. `sowhat brief` no longer loses findings after a filtered check.

## 0.1.0 (2026-12-17)

First version.
