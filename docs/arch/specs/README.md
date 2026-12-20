# Architecture diagrams: validated specs

The four specs in this folder were written by one reviewer each (overview, contract, tracker,
gateway) and validated here by the architect against the code on `dev` and against each other.
This page is binding where it differs from a spec.

Goal: a developer new to the project understands what runs where and how each package is built,
and can review a change faster. Diagrams describe the code as it is; surprises are labelled
plainly, not fixed in the drawing.

## The set

| Page | Diagram | Kind | Verdict |
|---|---|---|---|
| `docs/arch/overview.md` | O1 Containers and connections | Mermaid flowchart | **accepted** |
| | O2 End-to-end poll cycle | sequence | **rejected**: tracker T2, contract D1 and gateway D3 already draw it in three parts; O1 gets a "follow one locate" reading path linking them in order |
| `docs/arch/contract.md` | D1 One call across the boundary | sequence | **accepted** |
| | T1 Code → origin → HTTP → tracker policy | table | **accepted** |
| | D2 Wire-model class diagram | class | **rejected** (as the spec recommends) |
| `docs/arch/tracker.md` | T1 Layers and modules | flowchart | **accepted** |
| | T2 One poll cycle | sequence | **accepted** |
| | T3 Alert rules | state | **accepted**, with the per-device region |
| | T4 Stored data | ER | **accepted** |
| `docs/arch/gateway.md` | D1 Layers and the fork door | flowchart | **accepted**, granularity aligned with tracker T1 (below) |
| | D2 Process lifecycle | sequence | **accepted** |
| | D3 Locate request | sequence | **accepted** |
| | D4 Push watchdog | state | **accepted** |
| | D5 Host login | flowchart | **accepted** |
| | T1 Timeout ladder | table | **accepted** |
| | T2 Where each problem code is raised | table | **accepted** |

Overview spec, open questions: `.env` as a node yes; notifications as a `logs` sink yes; two
Google nodes (calls out, push in) yes.

## Rules for every diagram

1. **Mermaid in Markdown**, inline in the package's map, next to the prose it illustrates. The
   overview gets its own page. No `click` links (GitHub drops them): links go in a legend or the
   prose under the diagram.
2. **Names you can grep**: nodes are module paths relative to the package (`services.poll_cycle`)
   or public class names (`PollCycle`). Private names only where a spec says so, marked
   "(private)".
3. **No line numbers** in diagrams, tables or their source lists (they rot). Cite `file` plus
   symbol (`client.py` `GatewayClient.locate`). This overrides the `file:line` style in the
   contract spec.
4. **One owner per fact, links elsewhere.** Wire shapes, `ProblemCode`, `PROBLEM_STATUS`, the
   client and its timeouts: contract. Where a code is raised and why: gateway T2. What the tracker
   does with a code: contract T1 (column), tracker T3 by policy class only. Timeouts inside the
   gateway: gateway T1; the client's HTTP timeout: contract D1.
5. **Layer diagrams share one granularity** (tracker T1, gateway D1): one subgraph per layer in
   `.importlinter` order, every non-`__init__` module as a node inside its layer, edges between
   layers only (labelled where something non-obvious crosses), forbidden imports as at most four
   dashed edges. Gateway D1 therefore lists all `google/` modules, not only `bootstrap`; `bootstrap`
   keeps its dashed edge to `_vendor/`.
6. **Each diagram heads with** "Derived from: <files>" and each page with "Checked against
   `<commit>`".
7. **Size budgets** as in each spec; a diagram that outgrows its budget is split or trimmed, not
   squeezed.

## When

Drawing is phase R15 in `docs/refactor/plan.md`, after R14's code leftovers (the login
receiver-setup cancel, the single builder for the two `locate_timeout` titles), so D5 and D3 are
drawn once. The stale map text in `docs/arch/*.md` is rewritten in the same change.

## Drift check (owner decision, 2026-12-20: yes)

One offline script, `scripts/check_arch_docs.py`, run by `make check`. It compares the layer
diagrams with `.importlinter` and the module tree, tracker T4 with the schema snapshot, timeout
names and values in gateway T1/D4/D5 with the code, and the two code tables with `ProblemCode`.
The two script names in the tracker and gateway specs are replaced by this one. Sequence and
state diagrams stay reviewer-checked. Details in R15.
