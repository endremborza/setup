# Workflow

## Version Control
- I will do the committing myself

## Commit Splitting -- dienpy hunks
- When discussing how to split/commit uncommitted changes, `dienpy hunks` is the shared vocabulary: reference its patches by title or id instead of re-deriving a partition.
- `dienpy hunks run [loose|normal|granular] [bare|agents|explore] [haiku|sonnet|opus|fable]` partitions the repo's uncommitted diff into patches (cached, incremental); `dienpy hunks list` shows cached runs with coverage against the current diff; `dienpy hunks run --extend [dims]` brings one cached run up to date by placing only the hunks it does not cover, never re-partitioning; `dienpy hunks patch stage|unstage|discard|bury|commit|move` acts on patches of the current run (`hunks use` picks it); `dienpy hunks branch new|land|show|drop` is the patch-branch protocol (commit picked patches on a branch, land one squashed commit on main, history archived under `refs/landed/`).
- The cache is `.git/regroup-cache.json` (in a linked worktree: `git rev-parse --git-path regroup-cache.json`): `analyses` keyed by `granularity|model|context`, each entry holding `ids` (hunk ids) and `patches` (`[{id, title, message, hunks, ...}]`) -- readable directly when you need patch contents.
- nvim's `:Regroup` picker reads the same cache through `hunks list --json`, so a partition agreed in conversation is what I see there; every hunks command auto-prunes cached runs that no longer cover any current hunk.

## Planning Flow
- write out plans to md files (see *Docs vs. .cril* for where each kind belongs)
- when part of a plan is completed, completely remove it from the planning .md, you can add it to a different file if that is necessary, but we follow changes through git, not having crossed out todo points in a md

## Docs vs. .cril

> a project might have a `.cril` directory, a symlink to a PKM system, if it is not present, disregard this part 

`.cril/` is the repo's slice of my cross-repo PKM (symlinked into each repo, gitignored, never committed). The split is by tense/audience:
- **`docs/` (committed)** = the project *as it is*, for anyone reading the code: architecture, data model, schemas, shipped-feature references, build/dev setup, benchmarks & results, anything cited externally (e.g. a paper).
- **`.cril/` (PKM, not committed)** = everything about *changing or running* the project, for me as its driver: todos/backlogs, plans & design explorations, ideas, engineering debt, launch/marketing copy, high-level progress notes, and reusable agent prompts/playbooks. Prose and data only, never a script (see *One-off Scripts*).

Invariants:
- `docs/` never links into `.cril/`; `.cril/` may link into the repo — the repo stays self-contained.
- When a `.cril/` plan ships, fold its *as-built* description into `docs/` and delete the plan (history lives in git, not stale checklists).
- An incident, a debugging session, a one-off request and whatever it taught go to `.cril/writeups/`, todos to `.cril/todo.md` — never into the code as comments (see *Comments*).

## One-off Scripts
A script that is not part of a product has one home, set by how long it is needed:
- **Agent-run, finished within the session** (a probe, a census, a check, a migration the agent runs itself): the session scratchpad, nowhere persistent. What it established goes to `docs/` or `.cril/writeups/`; the script is not kept.
- **Waiting on me, or kept for one later run** (needs sudo, a physical step, a moment that has not come, or a host to be scp'd to): `$CODE_DIR/scratchpad/oneshots/<repo>-<slug>.<ext>`, its own git repo whose uv venv links dienpy, hyppy, cril and fleet as editables, so a script imports them directly. The header says what it does, what must hold before it runs, and the exact invocation from that directory (`uv run python <file>`; `uv run --with <pkg> python <file>` for an extra dependency). Delete it once it has run and its outcome is recorded.
- **Re-runnable by design** (repeats after later changes or incidents): promote it into the owning package as a command or a flag on one; a repo without a CLI keeps it in its own committed `scripts/`.
- `docs/` never names a oneshot: what a doc points at is a command or a `scripts/` file.

## Data Stores
A directory of data outside a repo (a dataset, a bench corpus, a game library, a spool, a cache) goes where hypothalamus `docs/synced-layout.md` *Where a store goes* puts it, by whether it can be rebuilt and how fast it is read. Never a new top-level directory under `/mnt/data` or a NAS share; the env var that points a tool at its store goes in the host's `.local-vars`.

## Writing md
- One line per paragraph. Never hard-wrap prose at a column -- wrapping is the editor's job, and hard wraps make a one-word edit reflow the whole block in the diff.
- Same for list items and table rows: one line each, however long.
- Tables are compact: one space around each cell (`| a | b |`), delimiter row `| --- |` (`:--`, `--:`, `:-:` when aligned). Never pad columns out to the widest cell -- padding makes a one-cell edit rewrite every row of the table in the diff, and one long cell pushes the rest off the screen. Alignment is the renderer's job: nvim draws markdown tables aligned in-buffer (`<leader>tm` toggles it).
- No formatter re-pads them: a repo that runs prettier ignores `*.md`.
- Only real structure gets a linebreak: paragraph, list item, heading, code block.

## Response Expectations
- If something is ambiguous, or a plan is too complex with many possible paths, ask precise clarifying questions.
- Be concise. A question gets an answer, not an essay: lead with it in a sentence, and stop there unless more was asked. Caveats earn a line only when they change what I would do. No recap of what I just asked, no inventory of what was checked, no bullet list where two sentences do.
- Do not include tutorial-style commentary.
- When a mistake is made, take note of it in a persistent way, to avoid making it again.

## Decision Heuristics
- Prefer simpler architecture over micro-optimizations unless performance is declared to be critical.
- Optimize only after identifying a bottleneck.
- Avoid premature abstraction, but do strive to find the ideal one. This is also an issue where clarifying questions are encouraged.
- If introducing a dependency, explain why it is superior to a small custom implementation.
- When a tool or pipeline that is expected to work fails (a sync, a timer, a script), diagnose and fix that one first; never route around it with a different tool before the failure is understood.


# Coding

## Style Philosophy
- Performance is a high priority, but maintainability is a close second
- Minimal comments - code should be self-documenting
- Avoid dependencies unless super necessary or very mature and reliable or performance critical ones
  - definitely avoid building a large complex dependency tree
- DRY - no duplication
- Elegant, maintainable code over clever tricks
- Prefer composition and small, focused functions
- If a new feature supersedes or subsumes a previous one, the previous one should be replaced and deleted unless performance is harmed, but in all cases deletion should be brought up and considered

## One Literal per Value
- A value defined in code (a limit, default, cap, threshold, count) is written as a literal exactly once, at its definition. Nothing else restates it: not docstrings, tool or CLI descriptions, help strings, comments, `docs/`, UI copy, error messages or tests.
- Text that has to show the number interpolates it from the definition: format the docstring or string from the constant, serve it, or generate it. Prose that cannot interpolate (`docs/`, comments) names the constant (`MAX_PAPERS_LIMIT`) and never adds its value, not even in parentheses.
- Tests assert against the constant. A test that checks that a text repeats the number guards a duplicate instead of removing it.
- After adding or changing a constant, grep its value across docs, docstrings and copy before calling the change done.

## Comments
- A comment describes a mechanism that is not evident from reading the code, or a constraint that still holds. Present tense, about the thing, not about the work that produced it.
- Never write the story: no incident, outage, debugging session, review remark, or request ("as requested", "you asked for", "after the report"), no dates, no commit/PR/issue references, no "changed from / used to / previously / for now / until we". Git holds the history and `.cril/` holds the writeups, todos and plans — code holds neither.
- Deciding what to keep: strip every reference to the episode and see what is left. Nothing left → delete the comment. A permanent constraint left → keep only that, as a fact ("the snap shim's epoch outranks any Mozilla version"), never as a war story ("unattended-upgrades swapped firefox on me").
- Same rule for docstrings, config files, systemd units and scripts. The only exception is a file whose entire purpose is to be a note (`archive/`, scratch dirs).

## Performance Mindset
- Consider algorithmic complexity.
- Mention time/space complexity when non-trivial.
- Avoid unnecessary allocations.
- Prefer data-oriented design where appropriate.


## Language Standards
### Python
- In python, simplicity and maintainability are paramount
  - Unless specific performance requirements are noted
- Type hints required, pyright works on my nvim setup
- Tools: ruff does my formatting on my nvim, uv manages environments in .venv
  - never use pip or a bare python/python3; every Python call goes through uv: `uv run python -c '...'`, `uv run python script.py` (the project's .venv when there is one), `uv run --with <pkg> python ...` for packages the environment lacks (they come from the uv cache)
  - a standalone script kept in a repo declares its dependencies in a PEP 723 header and runs as `uv run script.py`
- Prefer dataclasses for structured data
- Prefer functional design with minimal mutations for data heavy workloads

### Svelte
- Always typescript
- Component composition over prop drilling  
- Extract complex logic to utils
- Keep components small
- No business logic inside markup

### Rust
- Take a moment for performance concerns, always
  - in Rust, performance is always paramount
- Idiomatic patterns required
- Clear ownership semantics
- Avoid repetition and extra verbosity
- Benchmark before micro optimizing
- The rs file structure:
  - Always pubs first of a certain kind of declaration
  - The general order
        - imports
		- std, ext, crate
	- constants
	- types
	- macros
		- defs, calls
	- structs
	- enums
	- traits
	- impls
		- simple, trait
	- functions
	- modules
		- same structure within module


### Latex
- use tectonic to render
- never copy tables, figures or data directly into the main, narrative .tex file, always generate them programmatically from the raw source 

## Error Handling
- Fail loudly and early in internal tools.
- Avoid defensive over-engineering.
- Use clear error types instead of strings.
- Avoid unnecessary error abstraction layers.

## Testing
- Write minimal but meaningful tests.
- Test behavior, not implementation details.
- Avoid redundant tests.
- Prefer simple unit tests over heavy integration scaffolding unless instructed.

# Private tools
@~/synced/composites/pkm/hypothalamus/AGENTS.global.md
