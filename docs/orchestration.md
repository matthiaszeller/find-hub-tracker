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
| `refactor/wN`, `refactor-v2` | refactor waves and result | owner, on `main` |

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
