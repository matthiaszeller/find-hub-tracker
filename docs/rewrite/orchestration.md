# Rewrite — model orchestration & token budget

## Roles

| Who | Model / effort | Does |
|---|---|---|
| Architect (main conversation) | Opus · high | Design decisions, implementation plan, phase reviews, unblocking |
| `implementer` subagent | Sonnet · medium | One plan phase at a time: code + tests + lint |
| Trivial chores (optional) | Haiku · low | Boilerplate: settings, compose, CLI wiring |

## Workflow

1. **Opus writes `docs/rewrite/implementation-plan.md`.** Each phase states:
   files touched · interfaces to respect · explicit "done when" check · out of scope.
   Hard calls (FCM watchdog, error mapping, SQLModel tables, which fork/GFMT
   files to vendor) are decided here, not left to Sonnet.
2. **For each phase**, Opus delegates to `implementer` (fresh context), then
   reviews the diff. Commit after each phase.
3. **Escalate to Opus** only for risky phases (vendored Google layer, locate
   service) or when Sonnet loops on a failure.

Suggested phase order: contract → gateway skeleton with a fake Google layer →
vendored Google layer → tracker (store, rules, notifier, service) → compose +
host auth.

## Setup

`.claude/agents/implementer.md`:

```markdown
---
name: implementer
description: Implements one phase of docs/rewrite/implementation-plan.md
model: sonnet
effort: medium
---
Implement only the phase you're given. Follow docs/rewrite/*.md. Write tests,
run lint and tests, stop when the phase's "done when" check passes.
```

`.claude/agents/chore.md`:

```markdown
---
name: chore
description: Small, fully specified boilerplate tasks (settings, compose, CLI wiring, renames)
model: haiku
effort: low
---
Do exactly the task given, nothing more. Touch only the files named. Run the
check named in the task (tests, lint, or a command) and report its output.
If the task is ambiguous or the check fails twice, stop and report why.
```

Delegation is one level deep: subagents cannot start their own subagents, so
Opus assigns every phase directly to `implementer` (default) or `chore`
(pure boilerplate). Both report the "done when" check output; Opus reads that
report and the diff summary, and the full diff only for risky phases.

Alternatives: the Agent tool's per-call `model` parameter, or
`CLAUDE_CODE_SUBAGENT_MODEL=sonnet` for all subagents (add
`CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` to enforce). `CLAUDE_CODE_EFFORT_LEVEL`
overrides per-agent `effort`. Verify precedence in the docs:
<https://code.claude.com/docs/en/sub-agents.md>,
<https://code.claude.com/docs/en/model-config.md>.

## Token rules

- **Fresh context per phase.** Never run all phases in one growing session.
- **Short, authoritative docs.** Sessions read `docs/rewrite/*.md`, not the repo.
- **Name exact files/functions** to port; no subagent reads the 32k-line fork whole.
- **Tests are the check.** Sonnet self-verifies; Opus reviews diffs, not transcripts.
- **`CLAUDE.md` in the new repo**: test/lint commands + invariants (tracker never
  imports gateway; no `print`; GFMT errors never escape as crashes).
- **Opus stays thin**: one plan, short reviews, no implementation.
