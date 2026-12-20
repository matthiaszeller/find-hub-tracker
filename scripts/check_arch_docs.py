"""Fail when `docs/arch/*.md` drift from the code they describe.

Usage: uv run python scripts/check_arch_docs.py   (also `make arch`, part of `make check`)

Offline, stdlib only. Code is read as text or with `ast`, never imported. A diagram or table is
checked when it carries an anchor: a Mermaid block whose first line is `%% arch-check: <id>`, or
`<!-- arch-check: <id> -->` on the line above a Markdown table. The rules per id are in `check`.
"""

import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from arch_code import (
    Numbers,
    importlinter_levels,
    module_names,
    named_strings,
    numeric_names,
    problem_codes,
)

ROOT = Path(__file__).resolve().parent.parent

# anchor id -> page (docs/arch/<page>.md). Ids without a rule are reviewer-checked diagrams:
# they must still exist exactly once, so a renamed or deleted anchor is noticed.
ANCHORS = {
    "tracker-layers": "tracker",
    "tracker-data": "tracker",
    "gateway-layers": "gateway",
    "gateway-timeouts": "gateway",
    "gateway-watchdog": "gateway",
    "gateway-login": "gateway",
    "gateway-codes": "gateway",
    "contract-codes": "contract",
    "contract-locate": "contract",
    "tracker-cycle": "tracker",
    "tracker-alerts": "tracker",
    "gateway-lifecycle": "gateway",
    "gateway-locate": "gateway",
}
SQL_TYPES = {"VARCHAR": "text", "INTEGER": "int", "FLOAT": "float", "DATETIME": "datetime"}
NUMBER = r"(\d+(?:\.\d+)?)"
TIMEOUT_TOKEN = re.compile(rf"\b(?:[A-Z][A-Z0-9_]*_S|[a-z][a-z0-9_]*_s)\b(?:\s+{NUMBER}\s*s\b)?")


@dataclass(frozen=True)
class Anchor:
    id: str
    page: str
    body: list[str]  # Mermaid lines after the anchor line, or the table's rows


def find_anchors(page: str, text: str) -> list[Anchor]:
    """Every anchor on one page, with the block or table that follows it."""
    lines = text.splitlines()
    found: list[Anchor] = []
    for i, line in enumerate(lines):
        if match := re.fullmatch(r"\s*(?:%%|<!--) arch-check: (\S+?)(?: -->)?\s*", line):
            end = (
                (lambda s: not s.startswith("```"))
                if line.startswith("%%")
                else (lambda s: s.startswith("|"))
            )
            body: list[str] = []
            for follower in lines[i + 1 :]:
                if not end(follower):
                    break
                body.append(follower)
            found.append(Anchor(match[1], page, body))
    return found


def table_rows(body: list[str]) -> list[list[str]]:
    """Cells of each data row (header and separator dropped)."""
    return [[c.strip() for c in row.strip().strip("|").split("|")] for row in body[2:]]


def first_code(cell: str) -> str | None:
    match = re.search(r"`([^`]+)`", cell)
    return match[1] if match else None


def check_layers(body: list[str], modules: set[str], levels: list[set[str]]) -> list[str]:
    """Modules drawn in the subgraph of their layer; subgraph order equals `.importlinter`."""
    order: list[str] = []
    inside: dict[str, str] = {}
    outside: set[str] = set()
    current: str | None = None
    for line in body:
        if match := re.match(r"\s*subgraph\s+(\w+)", line):
            current = match[1]
            order.append(current)
        elif line.strip() == "end":
            current = None
        elif match := re.match(r'\s*\w+\["([^"]*)"\]', line):
            module = match[1].split("<br/>")[0]
            if current:
                inside[module] = current
            else:
                outside.add(module)
    problems: list[str] = []
    expected = [part for level in levels for part in sorted(level)]
    if not follows_levels(order, levels):
        problems.append(f"layer order {order} differs from .importlinter {expected}")
    layers = set(expected)
    for module in sorted(modules):
        layer = module.split(".")[0]
        if layer in layers and inside.get(module) != layer:
            where = inside.get(module)
            problems.append(
                f"module {module} not drawn"
                if where is None
                else f"module {module} is in subgraph {where}, not {layer}"
            )
        elif layer not in layers and module not in outside:
            problems.append(f"module {module} is in no layer: draw it outside the subgraphs")
    problems += [f"module {m} missing" for m in sorted(set(inside) - modules)]
    return problems


def follows_levels(order: list[str], levels: list[set[str]]) -> bool:
    """True if `order` lists each level's members together, levels in sequence."""
    start = 0
    for level in levels:
        if set(order[start : start + len(level)]) != level:
            return False
        start += len(level)
    return start == len(order)


def parse_er(body: list[str]) -> dict[str, dict[str, tuple[str, bool]]]:
    """Mermaid erDiagram -> table -> column -> (type, is_nullable)."""
    tables: dict[str, dict[str, tuple[str, bool]]] = {}
    current: dict[str, tuple[str, bool]] | None = None
    for line in body:
        if match := re.match(r"\s*(\w+)\s*\{\s*$", line):
            current = tables.setdefault(match[1], {})
        elif line.strip() == "}":
            current = None
        elif current is not None and (match := re.match(r"\s*(\w+)\s+(\w+)(.*)", line)):
            current[match[2]] = (match[1], '"NULL"' in match[3])
    return tables


def parse_snapshot(text: str) -> dict[str, dict[str, tuple[str, bool]]]:
    tables: dict[str, dict[str, tuple[str, bool]]] = {}
    for line in text.splitlines():
        if match := re.match(r"table (\w+)", line):
            tables[match[1]] = current = {}
        elif match := re.match(r"\s+column (\w+) (\w+) (NOT NULL|NULL)", line):
            current[match[1]] = (SQL_TYPES.get(match[2], match[2].lower()), match[3] == "NULL")
    return tables


def check_data(body: list[str], snapshot: str) -> list[str]:
    drawn, frozen = parse_er(body), parse_snapshot(snapshot)
    problems = [f"table {t} missing" for t in sorted(set(drawn) - set(frozen))]
    problems += [f"table {t} not drawn" for t in sorted(set(frozen) - set(drawn))]
    for table in sorted(set(drawn) & set(frozen)):
        for column in sorted(set(drawn[table]) | set(frozen[table])):
            if (got := drawn[table].get(column)) != (want := frozen[table].get(column)):
                problems.append(f"{table}.{column} drawn as {got}, schema snapshot has {want}")
    return problems


def check_timeout_table(body: list[str], known: Numbers) -> list[str]:
    problems: list[str] = []
    for cells in table_rows(body):
        name = first_code(cells[0])
        if name is None:
            continue
        value = re.match(rf"`?{NUMBER}\s*s\b", cells[1])
        if name not in known:
            problems.append(f"{name} is not a constant or setting in the code")
        elif value is None or float(value[1]) not in known[name]:
            problems.append(f"{name}: table says {cells[1]}, code has {sorted(known[name])}")
    return problems


def check_timeout_tokens(body: list[str], known: Numbers) -> list[str]:
    """Every `*_S` / `*_s` name in a diagram exists; a number after it matches the code."""
    problems: list[str] = []
    for match in TIMEOUT_TOKEN.finditer("\n".join(body)):
        name = match[0].split()[0]
        if name not in known:
            problems.append(f"{name} is not a constant or setting in the code")
        elif match[1] and float(match[1]) not in known[name]:
            problems.append(f"{name}: diagram says {match[1]} s, code has {sorted(known[name])}")
    return problems


def check_codes(body: list[str], expected: set[str]) -> list[str]:
    listed = Counter(code for cells in table_rows(body) if (code := first_code(cells[0])))
    problems = [f"code {c} missing" for c in sorted(expected - set(listed))]
    problems += [f"code {c} listed {n} times" for c, n in sorted(listed.items()) if n > 1]
    problems += [f"unknown code {c}" for c in sorted(set(listed) - expected)]
    return problems


# ---------------------------------------------------------------- the checks


def check(root: Path) -> list[str]:
    """One line per problem: `<page>: <anchor id>: <what>`."""
    pages = sorted((root / "docs" / "arch").glob("*.md"))
    found = [a for p in pages for a in find_anchors(p.stem, p.read_text(encoding="utf-8"))]
    problems: list[str] = []
    for anchor in found:
        if anchor.id not in ANCHORS:
            problems.append(f"{anchor.page}.md: {anchor.id}: unknown anchor id")
    anchors: dict[str, Anchor] = {}
    for anchor_id, page in ANCHORS.items():
        matches = [a for a in found if a.id == anchor_id and a.page == page]
        if len(matches) != 1:
            problems.append(f"{page}.md: {anchor_id}: found {len(matches)} times, expected once")
        else:
            anchors[anchor_id] = matches[0]
    for anchor_id, anchor in anchors.items():
        problems += [f"{anchor.page}.md: {anchor_id}: {p}" for p in run_rule(root, anchor)]
    return problems


def run_rule(root: Path, anchor: Anchor) -> list[str]:
    packages = root / "packages"
    gateway, tracker, contract = (packages / n for n in ("gateway", "tracker", "contract"))
    known = numeric_names(gateway / "src", contract / "src")
    body = anchor.body
    match anchor.id:
        case "tracker-layers" | "gateway-layers":
            package = gateway if anchor.id.startswith("gateway") else tracker
            modules = module_names(package / "src" / f"findhub_{package.name}")
            levels = importlinter_levels(package / ".importlinter")
            return check_layers(body, modules, levels)
        case "tracker-data":
            [snapshot] = tracker.rglob("tests/**/schema.txt")
            return check_data(body, snapshot.read_text(encoding="utf-8"))
        case "gateway-timeouts":
            return check_timeout_table(body, known)
        case "gateway-watchdog" | "gateway-login":
            return check_timeout_tokens(body, known)
        case "gateway-codes" | "contract-codes":
            codes = problem_codes(contract / "src/findhub_contract/models.py")
            if anchor.id == "contract-codes":
                client = {"UNREACHABLE_CODE", "BAD_RESPONSE_CODE"}
                codes |= named_strings(contract / "src/findhub_contract/errors.py", client)
                tracker_code = {"TRACKER_ERROR_CODE"}
                codes |= named_strings(
                    tracker / "src/findhub_tracker/domain/health.py", tracker_code
                )
            return check_codes(body, codes)
    return []


def main() -> int:
    problems = check(ROOT)
    for problem in problems:
        sys.stderr.write(f"docs/arch/{problem}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
