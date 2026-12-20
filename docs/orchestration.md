# Orchestration — agents, models, branches

Current work: refactor v2, run by [refactor/workflow.md](refactor/workflow.md).
Rewrite v1 (phases P0–P14 of [rewrite/implementation-plan.md](rewrite/implementation-plan.md))
is done; its tags are `rewrite/p00`…`rewrite/p14` and `rewrite-v1`.

## Roles

| Who | Model / effort | Does | Writes to |
|---|---|---|---|
| Owner | — | Owns the rubric and taste calls: reads maps, triages findings, approves waves | `main` (fast-forward only) |
| Architect (main conversation) | Opus · high | Drafts rubric and plan, assigns phases, reads reviews, merges | `dev` |
| `reviewer` | Opus · high | Maps, package reviews, per-phase diff reviews against the rubric | only the doc its task names |
| `implementer` | Sonnet · medium | One phase: code + tests + `make check` | its own `refactor/*` branch |
| `chore` | Haiku · low | Fully specified mechanical work: moves, renames, wiring | its own `refactor/*` branch |

The owner decides questions of taste; the architect never approves its own design
alone. Delegation is one level deep (subagents cannot start subagents), so the
architect assigns every task directly.

## Branches and tags

| Ref | Meaning | Who moves it |
|---|---|---|
| `main` | reviewed, known good | owner, fast-forward from `dev` after a wave |
| `dev` | integration of reviewed phases | architect, fast-forward from a phase branch |
| `refactor/rNN-<slug>` | one phase, cut from `dev` | its implementer or chore, which commits there |
| `legacy` | pre-rewrite code | fixed |
| `rewrite/pNN`, `rewrite-v1` | rewrite v1 phases and result | fixed |
| `refactor-v2` | refactor result (no per-wave tags) | owner, on `main` |

Rules for subagents: commit only on your own `refactor/*` branch; never commit to,
switch to, reset or push `main` or `dev`; never push at all. Only the owner pushes.

Agent worktrees may be cut from `main`, not `dev`. The task therefore names the `dev`
commit; the agent's first step is `git switch -c refactor/rNN-<slug> <commit>` and a
check that `git log -1` shows it. (The repo lives on an NTFS fuseblk mount;
`~/.gitconfig` has `safe.directory = <repo>/.claude/worktrees/*` for agent worktrees.)

## Live tests against Google

Only one gateway may run per Google login (two knock each other's push connection off and locates
time out). Before an agent runs a gateway against Google, it checks `docker ps` and
`pgrep -af findhub-gateway`, and stops if another one runs: it never stops the owner's stack
itself. Live runs use a temporary tracker database and never print `data/secrets/`.

## Per-phase loop

1. Architect → `implementer`/`chore`: phase id from `docs/refactor/plan.md`, the
   `dev` commit, the branch name.
2. Agent implements, runs `make check` and the "Done when" checks, commits on its
   branch, reports (files, checks, deviations, suggestions, open points).
3. Architect → fresh `reviewer`: the branch, the phase, the rubric. It reports numbered
   points: must-fix (breaks rubric, phase or invariants) and optional.
4. Must-fix points go back to the same agent (`SendMessage`), on the same branch.
5. Architect reads both reports and the diff summary (full diff for risk high),
   rebases if `dev` moved, re-runs `make check`, fast-forwards `dev`, removes the
   worktree and branch.

## What changed from rewrite v1, and why

- **Rubric** (`docs/code-style.md`): v1 checked code only against its plan, so
  plan decisions became code without anyone judging readability.
- **Owner in the loop** at maps, triage and wave ends, instead of only at the end.
- **Plans say what, not how.** v1 "Decisions" fixed implementation patterns that
  implementers then followed literally.
- **A reviewer per phase**, fresh context, judging the diff against the rubric, in
  addition to "Done when".
- **Tools enforce what they can**: `import-linter` layer contracts, ruff complexity
  and argument-count rules, plus the existing `CLAUDE.md` invariants. Reviewers
  spend their attention on design.
- **Agents commit** on their own branches; integration happens on `dev`, so `main`
  only ever holds reviewed work.

## Lessons from refactor v2

- **Behaviour-pinning tests first** (R01) made every later phase checkable: the client↔gateway
  round trip and the frozen schema caught what reorganising alone would have hidden.
- **A fresh reviewer per phase was worth it every time.** It found real bugs the implementer's
  green tests missed: swapped settings in R16, a capture script reading its pin too late in
  R14, a wrapper that pinned old behaviour in R14. Tests passing proves little when no test pins
  the thing that changed.
- **Reviewers should read the vendored code** before judging a workaround around it (R14: the
  receiver concern was void once someone read the fork).
- **"Behaviour changes allowed" per phase** kept diffs honest: every visible change had to be
  named in the plan or sent back.
- **Live tests need one gateway per Google login.** A running compose stack silently broke a
  manual test in W0; check `docker ps` before any live run.
- **Diagrams drawn from the code, then reviewed against the code, then drift-checked** found six
  code problems (R16) that no earlier review saw. Drawing is a review technique, not only
  documentation.
- **Parallel agents need fixed seams**: exact headings, anchor comments and file ownership in
  the brief let four pages be drawn at once and merged without conflicts.
- **What didn't work:** an agent hand-back that said only "pending"; briefs that left a choice
  open ("or drop the point") got the wrapper version first. Name the expected shape.

## Token rules

- Fresh context per phase and per review; never one growing session.
- Agents read the docs, the rubric and the files their task names, not the repo
  whole; never `_vendor/` or the fork wholesale.
- Tests are the check; reviews read diffs, not transcripts.
- The architect stays thin: plans, reviews of reports, merges; no implementation.

## Setup

Agent definitions: `.claude/agents/{implementer,reviewer,chore}.md`. Per-call model
overrides and `CLAUDE_CODE_SUBAGENT_MODEL` exist; see
<https://code.claude.com/docs/en/sub-agents.md>.
