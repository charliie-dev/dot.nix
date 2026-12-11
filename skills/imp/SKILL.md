---
name: imp
description: "Contract-first PR flow for charliie-dev repositories, whose checker comes from charliie-dev/meta: set up docs/contract/ and .imp.toml, draft behaviors.md, write a Contract, run the start-of-implementation gate, walk the pre-merge confirmation, report Contract coverage. Use when a personal repository (one with .imp.toml or meant to get one) needs any of these; 寫 Contract、初始化 IMP、可以開始實作了嗎、合併前確認、Contract 覆蓋率. Do not use for repositories that already run the imp:imp plugin."
---

# imp (charliie-dev)

Contracts live in `docs/contract/<id>.md`, the behavior list in `docs/contract/behaviors.md`,
settings in `.imp.toml` at the repo root. The checker decides what is valid: run it and route its
output; do not re-check its rules by hand.

The checker is `charliie-dev/meta`'s `.mise/tasks/lib/imp-check.py`, reached through the repo's
mise task include. The repo keeps no copy of it, so a PR cannot change the code that judges it.

- `mise run imp:check` validates and prints coverage; `--base <ref>` judges with that ref's
  `.imp.toml` and adds the phase rule (a PR that changes code fails while a Contract it changes
  lists no tests); `--json` prints coverage as JSON. Exit 1 prints one error per line on stderr:
  show them, fix the Contract files they name, rerun.
- `mise run imp:gate` is the start-of-implementation gate (below).
- Both need the include in `mise.toml`; for any action other than **init**, run **init** first
  when `.imp.toml` or the include is missing.

## init

1. Ensure `mise.toml` has the meta include (create the file when absent; keep its other content):

   ```toml
   [task_config]
   includes = ["git::https://github.com/charliie-dev/meta.git//.mise/tasks?ref=main"]
   ```

2. Create `docs/contract/` if missing.
3. If `.imp.toml` exists, leave it. Otherwise write it. `approvals` is the lowest approval count
   to require; a single-maintainer repo uses `0` unless the user says otherwise. Add one
   `[[tests]]` per language whose test files the repo has; `regex`'s first capture group is the
   test name, matched line by line; a `glob` without `/` matches basenames at any depth:

   ```toml
   approvals = 0

   [[tests]]
   glob = "tests/**/*.bats"
   regex = '^@test "(.+)" \{'
   run = "bats {file} -f {name_re}"
   ```

   `run` runs one test for `mise run imp:run`: `{file}`, `{name}` and `{name_re}` (the name
   as an anchored extended regex) are filled in shell-quoted, so write them bare.

   The gate reads `.imp.toml` from the base branch, so a PR cannot lower its own requirement;
   merge the init through the normal flow before opening a Contract PR that needs the gate.
4. If `scripts/imp-check.py` or another vendored checker exists, offer to delete it in a PR of
   its own (the deletion is a code change).
5. If CLAUDE.md holds conventions, offer to move each into its own Contract with `tests: []`,
   leaving one line in CLAUDE.md pointing at `docs/contract/`.
6. Run `mise run imp:check`.

## behaviors

Read the repo's external surface (public API, CLI commands, endpoints, exported functions,
editor commands) and write the first `docs/contract/behaviors.md`: `##` headings group behaviors;
each behavior is a line `` - `id`：說明 ``. Hand it to the user to correct, then run
`mise run imp:check`.

## contract

From the user's description, or the issue or design document they point at, write
`docs/contract/<id>.md`:

```markdown
---
id: <id>
tests: []
behaviors: [<behavior id>, ...] # optional
covers: [<glob>, ...] # optional: the files this Contract governs
---

# <title>

<the obligation and why it holds>
```

A list that does not fit on one line within 100 columns (a full-width character counts as two)
goes one `- item` per line under its key; a formatter folds a long `[a, b]` list into lines the
checker cannot read. Add `owner: <upstream>` only when the obligation belongs to an upstream
project. Add `covers` when the obligation lives in known files: each glob must match a file,
and every test of a covered Contract needs a `run` template. The agent hooks then remind
whoever edits those files and hold the session's Stop until `mise run imp:run <id>` passes.

Write it so a reviewer reads it once:

- The title is one full sentence saying who does what, not a compressed label.
- Plain words over borrowed jargon: name a mechanism by what it does.
- Each sentence of the reason explains one obligation; two reasons never share a sentence.
- A duration, size or limit is a setting with a default (`NAME`, default …), not a literal,
  unless the author says the value must not change.

Run `mise run imp:check`. Once it passes, read every other `docs/contract/*.md` except
`behaviors.md`, `owner:` ones included, and look for a requirement that contradicts this
Contract: the same situation required to give a different result, or one forbidding what the
other requires. For each conflicting pair, show both ids, the conflicting text from each and a
one-sentence reason, then ask the author which Contract to change, or why it is not a conflict;
do not continue until the author answers. With no conflict, say in one line that none was found.

## gate

Run before starting implementation on a PR, from the repo root on the PR head with a clean tree:
`mise run imp:gate`. It resolves the PR with `gh`, fetches the base branch and runs the checker
against it, then counts approvals. It needs git's network access and the user's existing `gh`
login, so run it outside the sandbox.

- exit 0: implementation may start.
- exit 1 with checker errors on stderr: route them and stop.
- exit 1 with `{"approved", "required"}` on stdout: tell the user `required - approved` more
  approvals are needed; do not start implementing.
- exit 2: a `gh` call failed or the base branch has no `.imp.toml`; show stderr and stop.
- exit 3: the tree is dirty, HEAD is not the PR head, or `gh` found no PR; tell the author to
  commit and push or check out the PR head.
- any other exit: show stderr and stop.

## confirm

Run before the author merges, from the repo root on the PR head with a clean tree. Each step is
its own command; on a non-zero exit stop and show stderr (route checker errors as above).

1. `gh pr view --json number,baseRefName,body` gives the PR number, base and body.
2. `git fetch origin <base>` (a plain, standalone git call).
3. `mise run imp:check --base FETCH_HEAD`.
4. `git log --format='%h %s' FETCH_HEAD..HEAD` and
   `git diff --name-only FETCH_HEAD...HEAD -- docs/contract/`.

Then present each item and ask the author to confirm it, one at a time:

1. Every Contract changed in this PR with its `tests`: is the obligation met?
2. When `approvals` is above 0: has any Contract changed since the first approval? Each such
   change must be written up in the PR body.
3. Does the PR body say what a reviewer must look at and which Contracts changed?
4. For each `fix:` commit: does the PR add or change a Contract, with a test that reproduces
   the bug?

## run

`mise run imp:run <id>...` runs each Contract's tests through their `run` templates and records a
receipt outside the repository; `IMP-RUN-PASS <id>` on stdout with exit 0 means every test
passed. `mise run imp:verify <id>...` exits 0 while the last receipt still matches the tests,
the commands and the covered and test files; otherwise it prints the stale Contracts as JSON.
Run `imp:run` after the last edit to the covered files, since any later edit voids the receipt.
Run it outside the sandbox when the tests need the network or write outside the working tree.

## coverage

Run `mise run imp:check` and show its output; `--json` when another tool aggregates it.
