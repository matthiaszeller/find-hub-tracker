"""Read facts from the packages' source for `check_arch_docs.py`: as text or via `ast`, never
by importing the code."""

import ast
from collections.abc import Iterator
from configparser import ConfigParser
from functools import cache
from pathlib import Path

type Numbers = dict[str, set[float]]


def literals(body: list[ast.stmt]) -> Iterator[tuple[str, object]]:
    """`NAME = literal` pairs of one body (a module's or a class's)."""
    for node in body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            name, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, node.value
        else:
            continue
        try:
            yield name, ast.literal_eval(value)
        except ValueError:
            continue


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


@cache
def numeric_names(*src_dirs: Path) -> Numbers:
    """Timeout constants in the packages' source (the vendored `const.py` included) and the
    fields of `GatewaySettings`: name -> every value defined under that name."""
    known: Numbers = {}
    for path in (p for d in src_dirs for p in d.rglob("*.py")):
        try:
            tree = parse(path)
        except SyntaxError:
            continue
        bodies = [tree.body] + [
            n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GatewaySettings"
        ]
        for body in bodies:
            for name, value in literals(body):
                if isinstance(value, int | float) and not isinstance(value, bool):
                    known.setdefault(name, set()).add(float(value))
    return known


def module_names(package_dir: Path) -> set[str]:
    """Dotted names of the non-`__init__` modules, `_vendor` excluded."""
    names: set[str] = set()
    for path in package_dir.rglob("*.py"):
        parts = path.relative_to(package_dir).with_suffix("").parts
        if "_vendor" not in parts and parts[-1] != "__init__":
            names.add(".".join(parts))
    return names


def importlinter_levels(path: Path) -> list[set[str]]:
    """Layer levels, outermost first; `a | b` are siblings on one level."""
    config = ConfigParser(interpolation=None)
    config.read(path)
    root = config["importlinter"]["root_package"] + "."
    for name in config.sections():
        if config[name].get("type") == "layers":
            lines = config[name]["layers"].split("\n")
            return [
                {p.strip().removeprefix(root) for p in line.split("|")} for line in lines if line
            ]
    raise ValueError(f"{path}: no layers contract")


def problem_codes(path: Path) -> set[str]:
    """The values of the `ProblemCode` enum, read from source."""
    [enum] = [
        n for n in parse(path).body if isinstance(n, ast.ClassDef) and n.name == "ProblemCode"
    ]
    return {v for _, v in literals(enum.body) if isinstance(v, str)}


def named_strings(path: Path, names: set[str]) -> set[str]:
    return {v for k, v in literals(parse(path).body) if k in names and isinstance(v, str)}
