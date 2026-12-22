<div align="center">

# ClearWrite · 맑은글

**See what changed. Understand why. Keep your voice.**

[Download Windows beta](https://github.com/xoxo787/clearwrite/releases/download/v0.5.0/ClearWrite-0.5.0-Windows-x64.zip) · [한국어](README.md) · [Desktop guide](docs/DESKTOP.md) · [Report an issue](https://github.com/xoxo787/clearwrite/issues)

</div>

ClearWrite is a Korean/English prose editor that connects original text, edited text and explanations. Select a highlight or a reason to navigate all three panes together. Use your installed, logged-in Codex CLI or Claude Code for rewriting and optional style assessment.

![Linked original, edited text and explanations](docs/images/editor-preview.png)

*The screenshot uses the built-in public example. It replays a saved edit plan without a model request. Style scores appear after an explicitly requested analysis.*

## Start on Windows

1. Install and sign in to [Codex CLI](https://developers.openai.com/codex/cli/) or [Claude Code](https://code.claude.com/docs/en/overview). A desktop-app login alone does not set up the CLI.
2. Download the Windows x64 ZIP and extract the **whole folder**.
3. Run `ClearWrite/ClearWrite.exe`, keeping `_internal` beside it. No Python installation is required.
4. Try the built-in example, or enter text, select a model, consent to transmission and click **윤문하기** (Rewrite).
5. To assess style, consent again and click **AI 문체 분석**. It evaluates the source and current accepted output without rewriting them again.

This is an unsigned portable beta. Do not disable OS security protections to run it. Save your result before closing the app: writing is not automatically saved.

## What you can inspect

- Yellow highlights for additions/changes, pink strikethrough for removed/original wording.
- Original wording, replacement and explanation linked to the same edit.
- Model style scores with actual quotation evidence, checked against the input.
- Actual applied-character change rates and counts.
- TXT export and a JSON report containing source, edits, checks and completed assessments.
- Editor personas that set intervention strength and register: `proofreader` (light), `editor` (default), `formal`, `columnist`, `plain`, `friendly` and `natural` (restructures sentences and drops information-free teaser or wrap-up sentences; number, scope and claim checks stay, and the document keeps at least 75% of its length). Stronger personas allow up to 50% change and keep passing edits when one is gated; every persona keeps the same preservation checks.
- A separate grammar style (`--style keep|hamnida|haeyo|handa`) unifies Korean sentence endings; reports show how many sentences end in the target register (a rule-based count that skips quotes, code and headings).
- The skill reviews paragraph roles, references, grammar and terminology, then checks the applied text for omissions and unsupported additions. [Decision examples](skills/clearwrite/references/editing_examples.md) include valid edits and cases to leave unchanged. Expanded mechanical guards catch common unit/magnitude changes and selected scope, approximation, exception and correlation/causation changes; they do not prove semantic equivalence or better reader comprehension.

## What the scores mean

**Model style score:** four uncalibrated 0–25 judgments, totaling 0–100: repetition, formulaic phrasing, uniform flow and unsupported abstraction. This is **not an AI authorship probability, AI-written fraction or proof of who wrote the text**. Genre, model and repeated runs can affect results. Invalid quotes, hashes or scores are rejected. Failed, cancelled or stale assessments are not replaced with zero.

**Actual change rate:** `(removed + added) / (source characters + result characters) * 100`, calculated from applied-edit character diffs, including whitespace and Unicode codepoints. No applied change means 0%. Counts and method are exported.

The legacy local `ai_style_score` is a separate rule-candidate density, not the new model score. Pangram integration was removed in 0.3.0.

## Your account and your text

The interface runs on loopback. Model work is a **new request to the selected CLI's provider**, consuming your own account's usage. Source and accepted output are transmitted only after consent. ClearWrite does not read or copy CLI login files. It restricts tools/MCP/plugins, uses bounded temporary workspaces and supports cancellation. The provider/CLI has its own processing and retention policies.

Since 0.3.1, ClearWrite uses bounded stdin/stdout/stderr pipes rather than prompt or response files. Only a static response schema is written to its temporary workspace. Completed, failed and cancelled server records expire automatically 15 minutes after completion, including while idle; shutdown clears them too. Text open in the editor and files you explicitly saved are retained. This does not delete older-version leftovers or CLI/provider-owned storage.

The example, local rule analysis and preserve mode do not call a model. JSON exports contain the original text. Read [SECURITY.md](SECURITY.md) for scope and limitations.

## Source and CLI

Python 3.10+ with standard-library runtime dependencies:

```sh
git clone https://github.com/xoxo787/clearwrite.git
cd clearwrite
python rewrite.py
python rewrite.py rewrite input.txt --backend codex --allow-model -o edited.txt --report report.json
python rewrite.py rewrite input.txt --backend claude --allow-model --persona columnist -o edited.txt
python rewrite.py detect input.txt --provider codex --candidate edited.txt --allow-model -o style.json
python rewrite.py analyze input.txt
```

First run: `python rewrite.py` opens the browser editor. Try the built-in example first (no sign-in needed). To edit your own text, install Codex CLI or Claude Code (either one), sign in from a terminal with `codex login` or `claude auth login`, then press the connection check button (**연결 점검**).

Use `--backend claude` or `--provider claude` for Claude Code. The default CLI rewrite path remains a narrow builtin rule editor. It is not an LLM. Legacy Ollama CLI compatibility is retained; browser rewriting uses Codex/Claude. See [CLI and skill setup](docs/CLI.md).

## Verification and development

Windows x64 EXE startup, single-instance reuse and shutdown were tested on the 0.5.0 build. Codex CLI 0.147.0 was called for real rewriting and style assessment; Codex CLI 0.178.0 was used to check the connection check and model list. Claude Code 2.1.304 real responses were checked for 0.4.0; Claude Code 2.1.351 was used to check the connection check and model menu. GitHub Actions passed all 12 combinations of Ubuntu, Windows and macOS with Python 3.10–3.13. The local Windows/Python 3.14 suite ran 622 tests: 617 passed, 2 skipped, and 3 are expected failures that record distortions the checks do not catch yet. Browser QA covered linked navigation, scores/reasons, downloads, failures, cancellation, stale inputs, responsive layouts, per-edit accept/reject and disclosure drafts including failed requests. The 0.5.0 wheel was installed in a clean environment without network downloads and ran `rewrite`, `disclose` and `export`. Academic mode and author notes were run with Claude Code 2.1.355 on five Korean papers written for the test: numbers, citations and terms were kept, and no sentence with a changed meaning was found. The sample is small, and Codex and English papers were not tried. The tracked-changes `.docx` was opened in Word for Windows, where tracked changes, comments, accept all and reject all worked. Headings (levels 1–3), lists, tables, footnotes, bold and italic now appear as Word formatting. Marks whose meaning is unclear, and tables or lists whose shape an edit changed, stay as plain symbols, and the app says why. LibreOffice, Hancom Office and Word for macOS were not tried. See the reports (Korean) on [academic mode](reports/academic-word/REPORT.md) and [Word formatting](reports/word-format/REPORT.md).

These checks do not validate authorship detection, reader cognition or universal semantic preservation. Current CI results are available in [Actions](https://github.com/xoxo787/clearwrite/actions).

```sh
python scripts/build_bundles.py
python scripts/build_bundles.py --check
python -m unittest discover -s tests -v
python scripts/benchmark.py --out reports/reproduced
```

`src/clearwrite` is authoritative; generated bundles must stay synchronized. See [contributing](CONTRIBUTING.md), [architecture](docs/ARCHITECTURE.md), [compatibility](docs/COMPATIBILITY.md) and [changelog](CHANGELOG.md).

The builder preserves unknown files instead of recursively deleting generated directories. Its `--check` mode compares code, skill resources and source hashes without writing. The [2026-11-04 audit](reports/EDITORIAL-AUDIT-2026-11-04.md) records the current local checks separately from earlier release testing.

## License

Code and documentation are under [MIT](LICENSE). Preserve the original notices for reused code. Corpus materials have their own provenance and licenses: [third-party notices](THIRD_PARTY_NOTICES.md), [licenses](licenses/), [data notice](data/NOTICE.md).
