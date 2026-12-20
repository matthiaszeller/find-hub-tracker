# Refactor v2 — workflow

Goal: make the rewrite readable and modular without changing what it does. The
baseline is tag `rewrite-v1`. Who does what, and the branch rules, are in
[../orchestration.md](../orchestration.md).

## Why a second pass

Rewrite v1 was checked against its plan only: each phase's "Done when", `make check`,
and the plan's own design decisions. Nothing checked readability or the owner's
taste, so plan decisions (for example SQLAlchemy Core tables beside the domain
dataclasses, a pass-through `GatewaySource`, a store that opens its own transaction
in every method, flat packages) went in literally. Refactor v2 adds the missing
yardstick, a rubric, and puts the owner in the loop where taste is decided.

## Invariants for every step

- Observable behaviour does not change: the HTTP contract in
  [../rewrite/gateway-api.md](../rewrite/gateway-api.md), problem codes, CLI output and
  exit codes, the database schema (or a migration is planned explicitly).
- Tests that pin that behaviour (API tests, contract tests, recorded Google fixtures)
  pass unchanged. Tests of internals may move or be rewritten with the code.
- The `CLAUDE.md` invariants hold (GPL boundary, `_vendor/` untouched, no network in
  tests, timeouts everywhere).

## Steps

### A. Baseline

- Tags and branches set up (done): `legacy`, `rewrite/p00`…`rewrite/p14`,
  `rewrite-v1`; `main` = `dev` = `rewrite-v1`.
- `make check` green on `dev`.
- Record "before" numbers in `docs/refactor/baseline.md`: lines per package and per
  module (`_vendor/` excluded), the module import graph per package (`grimp` or
  `pydeps`, generated, not hand-drawn), and the worst functions by complexity
  (`ruff --select C901` with a low threshold, or `radon cc`). Same numbers again in G.

### B. Rubric — `docs/code-style.md`

One page, owned by the owner; Opus drafts, the owner edits. Every later review is
judged against it, and `CLAUDE.md` points to it. Starting points the owner has
already stated:

- Use libraries the familiar way: one declarative model per table (SQLModel or
  SQLAlchemy `MappedAsDataclass`), not a table plus a parallel dataclass.
- The caller owns transactions: repositories receive a session, never open one.
- No abstraction without a second implementation or a real test seam; a Protocol
  is fine as a seam, a pass-through wrapper is not.
- Layer subpackages per concern (domain, persistence, adapters, app), with the allowed
  import direction written down and enforced by `import-linter`.
- Size limits (function, module, arguments), naming, docstring and comment style.

Open questions for the owner go at the end of the draft.

### C. Architecture maps — `docs/arch/<package>.md`

One `reviewer` per package (contract, tracker, gateway without `_vendor/`), in
parallel, read-only except for its map. Each gets its package's generated import
graph from A and writes one page: modules and what each is responsible for,
dependencies (internal and external), public interface, the main data flows (a poll
cycle; a locate request), and anything surprising.

**The owner reads the three maps.** "I don't get this part" here is the cheapest
feedback of the whole refactor; note it in the map.

### D. Review against the rubric — `docs/refactor/findings/<package>.md`

One `reviewer` per package, in parallel, no code edits. Input: rubric, the package's
map and the owner's notes on it. Output: numbered findings (`T-03`, `G-11`, `C-02`),
each with level (package structure / module / cross-package), severity, evidence
(file:line), the proposed change, and its cost. Structural findings first. The
contract reviewer also judges the contract's shape as both other packages use it.

### E. Triage and plan — `docs/refactor/plan.md`

The owner and Opus go through the findings: accept, reject (with a one-line reason,
kept in the findings file), or defer. Opus turns the accepted ones into phases R1, R2,
… in the v1 format: files, interfaces, "done when", out of scope, assignee, risk. The
plan states *what* must be true, not *how*; how is left to the implementer within the
rubric.

Order:

1. contract (both services depend on it), then tracker, then gateway.
2. Within a package, a **pure move** phase first: `chore` does the `git mv` into the
   target subpackage layout and fixes imports, no logic changes. Later content diffs
   stay readable.
3. `import-linter` contracts and new ruff rules land with the move phase, so every
   later phase is held to them.

### F. Execute

Per phase:

1. Architect gives one `implementer` (or `chore`) the phase and the `dev` commit.
   It works in a worktree on `refactor/rNN-<slug>` and commits there.
2. A fresh `reviewer` checks the branch diff against the rubric and the phase. The
   `implementer` fixes accepted points on the same branch.
3. Architect reads both reports and the diff (full diff when risk is high), then
   fast-forwards `dev` (rebase first if `dev` moved) and deletes the branch.
4. After a wave (one package, or a few phases), the owner reviews `dev`. `main` is
   fast-forwarded and tagged `refactor-v2` only once the refactor is finished.

### G. Close out

- Update `docs/rewrite/repo-layout.md` (or replace it with `docs/arch/`), the maps,
  and the README.
- Recompute the baseline numbers into `docs/refactor/baseline.md` (after column).
- Add a short lessons section to `docs/orchestration.md`.
- Tag `refactor-v2` on `main`.
