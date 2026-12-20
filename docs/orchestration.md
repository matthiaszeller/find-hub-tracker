# Orchestration: agents, models, branches

How work on this repo is split between the owner, the architect (the main Claude conversation)
and subagents. It was used for rewrite v1 and refactor v2; their plans are in git (see
`CLAUDE.md`, "History").

## Roles

| Who | Model / effort | Does | Writes to |
|---|---|---|---|
| Owner | — | Owns the rubric and taste calls: triages findings, approves results, pushes | `main` (fast-forward only) |
| Architect (main conversation) | Opus · high | Writes the plan, briefs agents, reads reviews, merges | `dev` |
| `reviewer` | Opus · high | Phase diff reviews, package reviews, doc-against-code reviews | only the file its task names |
| `implementer` | Sonnet · medium | One phase: code + tests + `make check` | its own work branch |
| `chore` | Haiku · low | Fully specified mechanical work: moves, renames, wiring | its own work branch |

The owner decides questions of taste; the architect never approves its own design alone.
Delegation is one level deep (subagents cannot start subagents), so the architect assigns every
task directly.

## Branches and tags

| Ref | Meaning | Who moves it |
|---|---|---|
| `main` | reviewed, known good | owner, fast-forward from `dev` when an effort is done |
| `dev` | integration of reviewed phases | architect, squash-merge of a phase branch |
| `<effort>/<id>-<slug>` (e.g. `refactor/r16-review-findings`) | one phase, cut from `dev` | its agent, which commits there |
| `legacy`, `rewrite/pNN`, `rewrite-v1`, `refactor-v2` | fixed points in history | fixed |

Tags mark finished efforts only, not waves or phases. Subagents commit only on their own branch;
they never commit to, switch to, reset or push `main` or `dev`, and never push at all.

Agent worktrees may be cut from `main`, not `dev`. The task therefore names the `dev` commit; the
agent's first step is `git switch -c <branch> <commit>` and a check that `git log -1` shows it.
(The repo lives on an NTFS fuseblk mount; `~/.gitconfig` has
`safe.directory = <repo>/.claude/worktrees/*` for agent worktrees.)

## Live tests against Google

Only one gateway may run per Google login (two knock each other's push connection off and locates
time out). Before an agent runs a gateway against Google, it checks `docker ps` and
`pgrep -af findhub-gateway`, and stops if another one runs: it never stops the owner's stack
itself. Live runs use a temporary tracker database and never print `data/secrets/`. Anything that
needs a person (the browser login) is run by the owner.

## Per-phase loop

1. Architect → `implementer`/`chore`: the phase (with "Done when" and "Behaviour changes
   allowed"), the `dev` commit, the branch name.
2. Agent implements, runs `make check` and the "Done when" checks, commits on its branch,
   reports (files, checks, deviations, suggestions, open points).
3. Architect → fresh `reviewer`: the branch, the phase, the rubric. It reports numbered points:
   must-fix (breaks rubric, phase or invariants) and optional.
4. Must-fix points go back to the same agent (`SendMessage`), on the same branch.
5. Architect reads both reports and the diff, squash-merges into `dev`, re-runs `make check`,
   removes the worktree and branch.

## Lessons

- **Behaviour-pinning tests first.** The client↔gateway round trip and the frozen schema made
  every later refactor phase checkable.
- **A fresh reviewer per phase is worth it every time.** In refactor v2 it caught swapped
  settings, a capture script reading its pin too late, and a wrapper that only pinned old
  behaviour, all with green tests. Passing tests prove little when none pins what changed.
- **Reviewers read the vendored code** before judging a workaround around it.
- **"Behaviour changes allowed" per phase** keeps diffs honest: every visible change is named in
  the plan or sent back.
- **Drawing diagrams from the code, reviewing them against the code, then drift-checking them**
  found six code problems no earlier review saw. Drawing is a review technique.
- **Parallel agents need fixed seams**: exact headings, anchor comments and file ownership in the
  brief let four pages be written at once and merged without conflicts.
- **Name the expected shape in briefs.** An open choice ("or drop the point") got the wrapper
  version first; a hand-back that said only "pending" had to be chased.

## Token rules

- Fresh context per phase and per review; never one growing session.
- Agents read the docs, the rubric and the files their task names, not the whole repo; never
  `_vendor/` or the fork wholesale.
- Tests are the check; reviews read diffs, not transcripts.
- The architect stays thin: plans, reviews of reports, merges; no implementation.

## Setup

Agent definitions: `.claude/agents/{implementer,reviewer,chore}.md`. Per-call model overrides and
`CLAUDE_CODE_SUBAGENT_MODEL` exist; see <https://code.claude.com/docs/en/sub-agents.md>.
