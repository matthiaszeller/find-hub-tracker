# Code style — the rubric

**Status: v1 (refactor v2, step B; owner decisions at the end).** Owned by the owner; every change and every
review is judged against it. Where a rule and the code disagree, the code changes
(or the owner changes the rule). Tools enforce what they can (last section);
reviewers spend their attention on the rest.

The test for every rule: *can a reader who knows Python, FastAPI, SQLAlchemy and
pydantic understand this module without opening the plan or three other modules?*

## 1. Package structure

- A package with more than about six modules is split into **subpackages by layer**,
  so the folder tree says how the system is built. A smaller package may stay flat.
- Layers, inner to outer; imports point inward only:
  - `domain/`: models and pure logic (rules, geometry). No I/O, no HTTP, no clock
    reads (time is passed in). Declaring a table (SQLModel class) is not I/O, so
    the tracker's models live here; sessions and queries do not.
  - `services/`: use cases that orchestrate domain logic and adapters (poll cycle,
    locate coalescing, push watchdog).
  - `adapters/` (or a named one such as `google/`, `persistence/`): talk to the
    outside world (database, gateway HTTP, Google, notifications).
  - `app/` (or `api/` + `cli/`): entry points and wiring: settings, HTTP routes,
    CLI commands, building the object graph.
- **Wiring happens in one place** per service (`app/wiring.py` or the `main()`):
  objects receive their collaborators as constructor arguments, never build them or
  read settings themselves.
- A subpackage's `__init__.py` exports its public names; other subpackages import
  from there, never from a sibling's private module or a `_name`.
- No `utils.py`, `helpers.py`, `common.py`, `misc.py`: name the module after what it
  holds.

## 2. Abstractions

- Add a `Protocol`, ABC, base class or wrapper only when there are **two real
  implementations**, or when a test needs a seam that the real class cannot give
  (e.g. via a fake transport). Write down which in the docstring.
- Protocols are structural: never subclass one. The real class satisfies it by shape.
- A pass-through wrapper (methods that only forward calls) is never a reason for a
  class. Put the one extra thing (a timeout, a default) on the original.
- Use a class when it holds state or dependencies; otherwise a function. A class with
  only `__init__` and one method is a function.
- One concept, one definition: no parallel dataclass + table + wire model for the
  same thing unless they really differ; convert at the boundary that needs it.

## 3. Libraries the familiar way

- **Persistence (tracker)**: one SQLModel class per table, and that class *is* the
  domain object the rules work on: no parallel dataclass. SQLite only, async:
  SQLAlchemy's async engine with `aiosqlite` and SQLModel's `AsyncSession`, no
  `asyncio.to_thread`, no dialect branching. Code that queries takes an
  `AsyncSession` argument; the **caller owns the transaction**
  (`async with session_factory() as session, session.begin():` around a whole use
  case, e.g. one poll cycle). No method opens its own session or transaction.
  Aware-UTC datetimes need one small custom column type (SQLite stores naive).
- **HTTP server (FastAPI)**: routers per resource, dependencies via `Depends`, errors
  via exception handlers mapping to the problem codes in `gateway-api.md`. Routes stay
  thin: parse, call a service, return a model.
- **HTTP client (httpx)** and **settings (pydantic-settings)**: used directly, one
  client per service, injected.
- **pydantic**: wire formats and settings. Don't re-validate what pydantic validated.
- Before writing a helper, check whether the library already offers it.

## 4. Modules, functions, names

- A module has one responsibility you can state in a short sentence: its docstring.
  Soft limit about 250 lines.
- Functions: soft limit about 40 lines, cyclomatic complexity 10, five parameters;
  past two parameters, make the rest keyword-only.
- Names: modules and classes are nouns for what they hold, functions are verbs for
  what they do. No abbreviations beyond the domain's own (`gps`, `fcm`). Booleans
  read as questions (`is_stale`, `has_coordinates`).
- Constants that tune behaviour (timeouts, intervals, limits) live in settings or one
  named constant, never as literals inside logic.

## 5. Types, errors, time

- mypy strict. `Any` and `cast` only at the vendored-code boundary, each with a
  comment saying why.
- Each package has one `errors.py` with its exception types. Exceptions are caught
  where they can be handled or translated, once; no blanket `except Exception`
  outside the outermost loop or request handler, and that one logs.
- Times are aware UTC `datetime`s; the clock is injected where tests need control.

## 6. Comments and docs

- Docstrings (Google style) on public modules, classes and functions; one line when
  the name already says it all. Private helpers only when non-obvious.
- Comments say *why*, never *what*. No references to plan phases or tickets in code.
- `docs/arch/<package>.md` is the map of a package and is updated with structural
  changes.

## 7. Tests

- `tests/` mirrors the source tree. Test through the public interface of a layer.
- Fakes over mocks; a fake lives in the tests unless production also uses it.
- Behaviour-pinning tests (HTTP contract, CLI output, recorded Google fixtures) change
  only when the behaviour is meant to change.

## 8. Enforced by tools

- ruff: current rules plus `C901` (max 10), `PLR0913` (max 5 args), `PLR0915`.
- `import-linter`: layer contracts per package (section 1) plus the existing GPL
  boundary and `_vendor/` rules from `CLAUDE.md`.
- mypy strict; `make check` runs all of it.

## Owner decisions (2026-12-19)

- **Models:** SQLModel, one class per table.
- **Domain = table:** the SQLModel classes are the domain objects (one definition).
- **Database access:** async engine (`aiosqlite`), async end to end.
- **Database:** SQLite only.
- **Limits** (section 4): the proposed defaults, until the owner says otherwise.
