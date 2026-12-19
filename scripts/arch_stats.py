"""Print deterministic structure metrics (size, imports, complexity) as Markdown.

Usage: uv run python scripts/arch_stats.py [--label TEXT] > docs/refactor/baseline.md

Stdlib only (`ast`). Scope: `packages/{contract,gateway,tracker}/src`; the vendored
Google code is collapsed into one node; tests are counted as totals.
"""

import argparse
import ast
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("contract", "gateway", "tracker")
VENDOR = "findhub_gateway._vendor"
TOP_N = 20
MAX_LINES = 50
MAX_PARAMS = 5

type FuncNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Module:
    package: str  # "contract" | "gateway" | "tracker"
    name: str  # dotted, relative to the package root; "" for the package __init__
    path: Path
    tree: ast.Module
    lines: int

    @property
    def dotted(self) -> str:
        root = f"findhub_{self.package}"
        return f"{root}.{self.name}" if self.name else root

    @property
    def label(self) -> str:
        return self.name or "__init__"

    @property
    def rel_path(self) -> str:
        return self.path.relative_to(ROOT).as_posix()


@dataclass(frozen=True)
class Function:
    where: str  # file:line
    name: str
    complexity: int
    length: int
    params: int


def non_blank(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def load_modules(package: str) -> tuple[list[Module], int]:
    """Return the package's own modules and the non-blank line count of its `_vendor`."""
    src = ROOT / "packages" / package / "src" / f"findhub_{package}"
    modules: list[Module] = []
    vendor_lines = 0
    for path in sorted(src.rglob("*.py")):
        text = path.read_text()
        if "_vendor" in path.relative_to(src).parts:
            vendor_lines += non_blank(text)
            continue
        parts = list(path.relative_to(src).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        modules.append(Module(package, ".".join(parts), path, ast.parse(text), non_blank(text)))
    return modules, vendor_lines


def test_lines(package: str) -> int:
    tests = ROOT / "packages" / package / "tests"
    return sum(non_blank(p.read_text()) for p in tests.rglob("*.py"))


def all_functions(tree: ast.AST) -> list[FuncNode]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]


def row(*cells: object) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def table(header: list[str], rows: Sequence[Sequence[object]]) -> list[str]:
    return [row(*header), row(*["---"] * len(header)), *(row(*r) for r in rows), ""]


def code_list(names: set[str]) -> str:
    return ", ".join(f"`{n}`" for n in sorted(names)) or "-"


# ------------------------------------------------------------------ 1. size


def size_section(modules: dict[str, list[Module]], vendor: int) -> list[str]:
    out = ["## 1. Size", ""]
    summary = [
        [pkg, len(mods), sum(m.lines for m in mods), test_lines(pkg)]
        for pkg, mods in modules.items()
    ]
    out += table(["package", "modules", "source lines", "test lines"], summary)
    out += [f"Vendored Google code (`{VENDOR}`, collapsed): {vendor} non-blank lines.", ""]
    for pkg, mods in modules.items():
        rows = [
            [
                f"`{m.label}`",
                m.lines,
                len(all_functions(m.tree)),
                sum(isinstance(n, ast.ClassDef) for n in ast.walk(m.tree)),
            ]
            for m in mods
        ]
        out += [f"### {pkg}", ""]
        out += table(["module", "lines", "functions", "classes"], rows)
    return out


# --------------------------------------------------------------- 2. imports


def absolute_targets(module: Module, node: ast.Import | ast.ImportFrom) -> list[str]:
    """Dotted names a statement may refer to (modules or imported attributes)."""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    base = node.module or ""
    if node.level:
        pkg_parts = module.dotted.split(".")
        if module.path.name != "__init__.py":
            pkg_parts.pop()
        pkg_parts = pkg_parts[: len(pkg_parts) - (node.level - 1)]
        base = ".".join([*pkg_parts, base] if base else pkg_parts)
    return [f"{base}.{a.name}" for a in node.names] + [base]


def resolve(target: str, known: set[str]) -> str:
    """Longest dotted prefix of `target` that is a known module, else `target` itself."""
    parts = target.split(".")
    for end in range(len(parts), 0, -1):
        prefix = ".".join(parts[:end])
        if prefix in known:
            return prefix
    return target


@dataclass
class Imports:
    internal: set[str]  # labels of modules of the same package
    workspace: set[str]  # other workspace packages
    third_party: set[str]


def classify_imports(module: Module, known: dict[str, str]) -> Imports:
    """`known` maps dotted module name -> label for every module of every package."""
    own_root = f"findhub_{module.package}"
    result = Imports(set(), set(), set())
    for node in ast.walk(module.tree):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        for target in absolute_targets(module, node):
            top = target.split(".")[0]
            if target == VENDOR or target.startswith(f"{VENDOR}."):
                result.workspace.add(VENDOR)
            elif top == own_root:
                dotted = resolve(target, set(known))
                if dotted in known and dotted != module.dotted:
                    result.internal.add(known[dotted])
            elif top.startswith("findhub_"):
                result.workspace.add(top)
            elif top and top not in sys.stdlib_module_names:
                result.third_party.add(top)
    return result


def find_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Strongly connected components with more than one node (Tarjan)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def visit(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        on_stack.add(node)
        for nxt in sorted(graph[node]):
            if nxt not in index:
                visit(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], index[nxt])
        if low[node] == index[node]:
            component: list[str] = []
            while not component or component[-1] != node:
                component.append(stack.pop())
                on_stack.discard(component[-1])
            if len(component) > 1:
                cycles.append(sorted(component))

    for node in sorted(graph):
        if node not in index:
            visit(node)
    return sorted(cycles)


def node_id(label: str) -> str:
    return "n_" + label.replace(".", "_")


def mermaid(graph: dict[str, set[str]], cyclic: set[str]) -> list[str]:
    out = ["```mermaid", "flowchart LR"]
    out += [f'    {node_id(n)}["{n}"]' for n in sorted(graph)]
    out += [f"    {node_id(a)} --> {node_id(b)}" for a in sorted(graph) for b in sorted(graph[a])]
    if cyclic:
        out += ["    classDef cycle stroke:#c00,stroke-width:3px"]
        out += ["    class " + ",".join(node_id(n) for n in sorted(cyclic)) + " cycle"]
    out += ["```", ""]
    return out


def imports_section(modules: dict[str, list[Module]]) -> tuple[list[str], dict[str, Imports]]:
    known = {m.dotted: m.label for mods in modules.values() for m in mods}
    imports = {m.dotted: classify_imports(m, known) for mods in modules.values() for m in mods}
    out = ["## 2. Internal imports", ""]
    for pkg, mods in modules.items():
        graph = {m.label: imports[m.dotted].internal for m in mods}
        cycles = find_cycles(graph)
        rows = [
            [
                f"`{m.label}`",
                code_list(imports[m.dotted].internal),
                code_list(imports[m.dotted].workspace),
            ]
            for m in mods
        ]
        out += [f"### {pkg}", ""]
        out += table(["module", "imports (same package)", "imports (other workspace)"], rows)
        found = "; ".join(" <-> ".join(c) for c in cycles) or "none"
        out += [f"Import cycles: {found}", ""]
        out += mermaid(graph, {n for c in cycles for n in c})
    return out, imports


# ------------------------------------------------------------ 3. third party


def third_party_section(modules: dict[str, list[Module]], imports: dict[str, Imports]) -> list[str]:
    out = ["## 3. Third-party imports", ""]
    for pkg, mods in modules.items():
        rows = [[f"`{m.label}`", code_list(imports[m.dotted].third_party)] for m in mods]
        out += [f"### {pkg}", ""]
        out += table(["module", "third-party (top-level import name)"], rows)
    return out


# ------------------------------------------------------------ 4. complexity


def own_nodes(func: FuncNode) -> list[ast.AST]:
    """Nodes of `func`'s body, not descending into nested functions or classes."""
    found: list[ast.AST] = []
    todo: list[ast.AST] = list(func.body)
    while todo:
        node = todo.pop()
        found.append(node)
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            todo.extend(ast.iter_child_nodes(node))
    return found


def complexity(func: FuncNode) -> int:
    """McCabe: 1 + branches (if/loops/except/case/ternary/comprehension clauses/and-or)."""
    total = 1
    for node in own_nodes(func):
        match node:
            case ast.If() | ast.For() | ast.AsyncFor() | ast.While() | ast.ExceptHandler():
                total += 1
            case ast.IfExp() | ast.match_case() | ast.Assert():
                total += 1
            case ast.BoolOp():
                total += len(node.values) - 1
            case ast.comprehension():
                total += 1 + len(node.ifs)
    return total


def param_count(func: FuncNode) -> int:
    a = func.args
    names = [*a.posonlyargs, *a.args, *a.kwonlyargs]
    count = len(names) + (a.vararg is not None) + (a.kwarg is not None)
    return count - (1 if names and names[0].arg in ("self", "cls") else 0)


def collect_functions(modules: dict[str, list[Module]]) -> list[Function]:
    out: list[Function] = []
    for mods in modules.values():
        for m in mods:
            for f in all_functions(m.tree):
                assert f.end_lineno is not None
                length = f.end_lineno - f.lineno + 1
                where = f"{m.rel_path}:{f.lineno}"
                out.append(Function(where, f.name, complexity(f), length, param_count(f)))
    return out


def function_rows(funcs: list[Function]) -> list[list[object]]:
    return [[f"`{f.where}`", f"`{f.name}`", f.complexity, f.length, f.params] for f in funcs]


def complexity_section(modules: dict[str, list[Module]]) -> list[str]:
    funcs = collect_functions(modules)
    header = ["location", "function", "complexity", "lines", "params"]
    top = sorted(funcs, key=lambda f: (-f.complexity, f.where))[:TOP_N]
    long = sorted((f for f in funcs if f.length > MAX_LINES), key=lambda f: (-f.length, f.where))
    wide = sorted((f for f in funcs if f.params > MAX_PARAMS), key=lambda f: (-f.params, f.where))
    out = ["## 4. Complexity", "", f"### Top {TOP_N} by cyclomatic complexity", ""]
    out += table(header, function_rows(top))
    out += [f"### Functions over {MAX_LINES} lines", ""]
    out += table(header, function_rows(long)) if long else ["none", ""]
    out += [f"### Functions with more than {MAX_PARAMS} parameters (excluding self/cls)", ""]
    out += table(header, function_rows(wide)) if wide else ["none", ""]
    return out


# --------------------------------------------------------------------- main


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="", help="text for the title, e.g. 'before refactor'")
    label = parser.parse_args().label
    modules: dict[str, list[Module]] = {}
    vendor = 0
    for pkg in PACKAGES:
        modules[pkg], pkg_vendor = load_modules(pkg)
        vendor += pkg_vendor
    imports_lines, imports = imports_section(modules)
    suffix = f" ({label})" if label else ""
    lines = [
        f"# Architecture metrics{suffix}",
        "",
        "Regenerate: `uv run python scripts/arch_stats.py --label LABEL > docs/refactor/FILE.md`",
        "",
        *size_section(modules, vendor),
        *imports_lines,
        *third_party_section(modules, imports),
        *complexity_section(modules),
    ]
    sys.stdout.write("\n".join(lines).rstrip("\n") + "\n")


if __name__ == "__main__":
    main()
