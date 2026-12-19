"""Copy the GoogleFindMy-HA fork into ``_vendor/gfmy`` and prove its import closure.

    uv run python packages/gateway/scripts/sync_fork.py --ref 1.11.0 [--clone PATH | --url URL]
    uv run python packages/gateway/scripts/sync_fork.py --verify

The copy is byte-for-byte; nothing in ``_vendor/`` is ever edited. Before writing, the script
proves statically that every internal import resolves to a copied file (or to ``ALLOWED_MISSING``)
and every external import is stdlib or in ``ALLOWED_EXTERNAL``. It then records the commit and a
sha256 table in ``UPSTREAM.md``. ``--verify`` compares the files on disk with that table (no git,
no network); the test ``test_vendor_integrity.py`` runs it.
See docs/rewrite/implementation-plan.md (P5) for the exact copy rules.
"""

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

DEFAULT_URL: Final = "https://github.com/BSkando/GoogleFindMy-HA.git"
SRC_SUBDIR: Final = "custom_components/googlefindmy"
VENDOR_DIR: Final = (
    Path(__file__).resolve().parents[1] / "src" / "findhub_gateway" / "_vendor" / "gfmy"
)
PKG: Final = "custom_components.googlefindmy"

# Package directories copied whole (``*.py`` files only).
COPY_DIRS: Final = ("Auth", "NovaApi", "SpotApi", "FMDNCrypto", "KeyBackup", "ProtoDecoders")
# Subdirectories inside COPY_DIRS that are left out of the copy.
EXCLUDE_DIRS: Final = (
    "NovaApi/ExecuteAction/PlaySound",
    "SpotApi/UploadPrecomputedPublicKeyIds",
)
# Single files inside COPY_DIRS that are left out of the copy.
EXCLUDE_FILES: Final = (
    "SpotApi/CreateBleDevice/create_ble_device.py",
    "Auth/fcm_receiver.py",
)
# Top-level modules of the fork package that are copied.
TOP_MODULES: Final = (
    "const.py",
    "exceptions.py",
    "_reauth_reason.py",
    "entry_self_write.py",
    "example_data_provider.py",
    "location_row_markers.py",
    "proto3_defaults.py",
    "sound_pair.py",
    "typing_utils.py",
    "unknown_field_tree.py",
    "redaction.py",
    # auth extra
    "main.py",
    "chrome_driver.py",
    "browser_deps.py",
)

# Internal import targets (relative to the package) that are intentionally not copied.
ALLOWED_MISSING: Final[dict[str, str]] = {
    "api": "main.py imports it inside `except ImportError`; api.py is HA-side and not vendored",
    "SpotApi.CreateBleDevice.create_ble_device": (
        "only nbe_list_devices._async_cli_main imports it; never called by the gateway"
    ),
    "SpotApi.UploadPrecomputedPublicKeyIds.upload_precomputed_public_key_ids": (
        "only nbe_list_devices._async_cli_main imports it; never called by the gateway"
    ),
    "get_proto_decoder": "attribute of main.py's virtual package (lazy proto-decoder helper)",
}

# Third-party top-level packages the copied code may import (stdlib is always allowed).
ALLOWED_EXTERNAL: Final = frozenset(
    {
        "aiohttp",
        "cryptography",
        "ecdsa",
        "google",
        "grpclib",
        "http_ece",
        "pyscrypt",
        "Cryptodome",
        "gpsoauth",
        "homeassistant",  # stubbed by main.py's finder
        "selenium",
        "undetected_chromedriver",
        "webdriver_manager",  # optional, inside try
    }
)

# Security notes written into the Notes section of UPSTREAM.md.
NOTES: Final = (
    "`ecdsa` has CVE-2024-23342 (signing timing side channel); the gateway only verifies "
    "signatures, never signs with it.",
)


def out(msg: str = "") -> None:
    """Write a line to standard output.

    Args:
        msg: Text to print; a newline is appended.
    """
    sys.stdout.write(msg + "\n")


# ------------------------------------------------------------------ file selection


def select_files(src: Path) -> list[str]:
    """List the fork files to copy, following the copy rules.

    Args:
        src: Path of the fork's ``googlefindmy`` package directory.

    Returns:
        Sorted relative POSIX paths (under ``src``) of the files to copy.
    """
    found: set[str] = set()
    for d in COPY_DIRS:
        for p in (src / d).rglob("*.py"):
            found.add(p.relative_to(src).as_posix())
    for name in TOP_MODULES:
        if (src / name).is_file():
            found.add(name)
    return sorted(
        rel
        for rel in found
        if rel not in EXCLUDE_FILES and not any(rel.startswith(d + "/") for d in EXCLUDE_DIRS)
    )


# ------------------------------------------------------------------ static checks


@dataclass
class Index:
    """Index of the copied files as dotted module and package names.

    Attributes:
        modules: Dotted module names (relative to the package) mapped to relative paths.
        packages: Dotted names that are packages or directories.
    """

    modules: dict[str, str] = field(default_factory=dict)  # dotted -> rel path
    packages: set[str] = field(default_factory=set)  # dotted names that are packages/dirs

    @classmethod
    def build(cls, rels: Iterable[str]) -> Index:
        """Build the index from relative file paths.

        Args:
            rels: Relative POSIX paths of the copied ``.py`` files.

        Returns:
            An ``Index`` with the modules and packages of those files.
        """
        idx = cls()
        for rel in rels:
            parts = rel.removesuffix(".py").split("/")
            if parts[-1] == "__init__":
                parts = parts[:-1]
                dotted = ".".join(parts)
                idx.packages.add(dotted)
            else:
                dotted = ".".join(parts)
            idx.modules[dotted] = rel
            for i in range(1, len(parts)):
                idx.packages.add(".".join(parts[:i]))
        idx.packages.add("")  # the virtual root package (main.py replaces its __init__)
        return idx


def _is_type_checking(test: ast.expr) -> bool:
    """Tell whether an ``if`` test is ``TYPE_CHECKING`` (bare or as an attribute).

    Args:
        test: The condition expression of an ``if`` statement.

    Returns:
        True if the condition names ``TYPE_CHECKING``.
    """
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _walk(node: ast.AST) -> Iterator[ast.AST]:
    """Walk an AST like ``ast.walk``, but skip the bodies of ``if TYPE_CHECKING:``.

    Args:
        node: The AST node to start from.

    Yields:
        Each node reachable from ``node``, excluding ``TYPE_CHECKING`` bodies.
    """
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and _is_type_checking(child.test):
            for orelse in child.orelse:
                yield from _walk(orelse)
            continue
        yield from _walk(child)


def check_files(root: Path, rels: list[str]) -> list[str]:
    """Check that the copied files compile and their import closure is complete.

    Args:
        root: Directory that holds the fork files to check.
        rels: Relative POSIX paths of the files to check.

    Returns:
        Error strings of the form ``file:line: message``; an empty list means the closure is
        proven.
    """
    errors: list[str] = []
    idx = Index.build(rels)
    trees: dict[str, ast.Module] = {}
    for rel in rels:
        try:
            source = (root / rel).read_bytes()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                compile(source, rel, "exec")
            trees[rel] = ast.parse(source, rel)
        except (SyntaxError, ValueError) as exc:
            line = getattr(exc, "lineno", None) or 0
            errors.append(f"{rel}:{line}: does not compile: {exc}")

    def check_target(rel: str, line: int, target: str, *, via: str) -> None:
        """Record an error if an internal import target does not resolve.

        Args:
            rel: Relative path of the file that contains the import.
            line: Line number of the import.
            target: Dotted target relative to the package, e.g. ``Auth.token_cache`` or ``api``.
            via: How the import was written, used in the error message.
        """
        if target in idx.modules or target in idx.packages or target in ALLOWED_MISSING:
            return
        errors.append(f"{rel}:{line}: unresolved internal import {via} -> {target!r}")

    def check_from(rel: str, line: int, base: str, names: list[str], via: str) -> None:
        """Record errors for a ``from`` import whose base or imported names do not resolve.

        Args:
            rel: Relative path of the file that contains the import.
            line: Line number of the import.
            base: Dotted base module relative to the package.
            names: Names imported from ``base``; ``*`` is ignored.
            via: How the import was written, used in the error message.
        """
        if base not in idx.modules and base not in idx.packages:
            if base in ALLOWED_MISSING:
                return
            errors.append(f"{rel}:{line}: unresolved internal import {via} -> {base!r}")
            return
        for n in names:
            if n == "*":
                continue
            sub = f"{base}.{n}" if base else n
            if sub in idx.modules or sub in idx.packages or sub in ALLOWED_MISSING:
                continue
            if base == "":
                errors.append(f"{rel}:{line}: unresolved internal import {via} -> {sub!r}")
                continue
            # Otherwise `n` is an attribute of a copied module (e.g. a pb2 message): accepted.

    for rel, tree in trees.items():
        dotted = next(d for d, r in idx.modules.items() if r == rel)
        pkg_parts = dotted.split(".") if rel.endswith("/__init__.py") else dotted.split(".")[:-1]
        if dotted == "":
            pkg_parts = []
        for node in _walk(tree):
            match node:
                case ast.Import():
                    for a in node.names:
                        _check_absolute(
                            rel, node.lineno, a.name, None, check_target, check_from, errors
                        )
                case ast.ImportFrom():
                    names = [a.name for a in node.names]
                    if node.level:
                        up = node.level - 1
                        if up > len(pkg_parts):
                            errors.append(f"{rel}:{node.lineno}: relative import beyond package")
                            continue
                        base_parts = pkg_parts[: len(pkg_parts) - up]
                        if node.module:
                            base_parts = [*base_parts, *node.module.split(".")]
                        check_from(rel, node.lineno, ".".join(base_parts), names, "relative import")
                    elif node.module:
                        _check_absolute(
                            rel, node.lineno, node.module, names, check_target, check_from, errors
                        )
                case ast.Call():
                    _check_import_module_call(rel, node, check_target, check_from)
    return errors


def _check_absolute(rel, line, name, names, check_target, check_from, errors) -> None:  # type: ignore[no-untyped-def]
    """Check one absolute import: internal ones resolve, external ones are allowed.

    Args:
        rel: Relative path of the file that contains the import.
        line: Line number of the import.
        name: Dotted module name of the import.
        names: Names of a ``from`` import, or None for a plain ``import``.
        check_target: Callback that checks a plain internal import target.
        check_from: Callback that checks a ``from`` import of an internal module.
        errors: List that collects error strings.
    """
    top = name.split(".")[0]
    if top == "custom_components":
        if name == PKG or name.startswith(PKG + "."):
            base = name.removeprefix(PKG).lstrip(".")
            if names is None:
                check_target(rel, line, base, via="import")
            else:
                check_from(rel, line, base, names, "from-import")
        else:
            errors.append(f"{rel}:{line}: import of foreign custom_components module {name!r}")
        return
    if top not in sys.stdlib_module_names and top not in ALLOWED_EXTERNAL:
        errors.append(f"{rel}:{line}: external import {name!r} not in ALLOWED_EXTERNAL")


def _check_import_module_call(rel, node, check_target, check_from) -> None:  # type: ignore[no-untyped-def]
    """Check a literal ``import_module("custom_components.googlefindmy...")`` call.

    Args:
        rel: Relative path of the file that contains the call.
        node: The ``ast.Call`` node to inspect; other calls are ignored.
        check_target: Callback that checks the internal target of the call.
        check_from: Unused here; accepted to match the other check callbacks.
    """
    fn = node.func
    fname = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
    if fname != "import_module" or not node.args:
        return
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        s = arg.value
        if s == PKG or s.startswith(PKG + "."):
            check_target(rel, node.lineno, s.removeprefix(PKG).lstrip("."), via="import_module")


# ------------------------------------------------------------------ hashes / UPSTREAM.md

# Matches one ``| `path` | sha256 |`` row of the Files table in UPSTREAM.md.
TABLE_ROW: Final = re.compile(r"^\| `(?P<path>[^`]+)` \| (?P<sha>[0-9a-f]{64}) \|$")


def sha256(path: Path) -> str:
    """Compute the SHA-256 hex digest of a file.

    Args:
        path: File to hash.

    Returns:
        The 64-character hex digest of the file contents.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def vendored_files(dest: Path) -> list[str]:
    """List the files under a vendor directory, skipping bytecode and ``UPSTREAM.md``.

    Args:
        dest: Vendor directory to scan.

    Returns:
        Sorted relative POSIX paths of the files.
    """
    return sorted(
        p.relative_to(dest).as_posix()
        for p in dest.rglob("*")
        if p.is_file()
        and "__pycache__" not in p.parts
        and p.suffix != ".pyc"
        and p.name != "UPSTREAM.md"
    )


def verify(dest: Path = VENDOR_DIR) -> list[str]:
    """Compare files on disk with the UPSTREAM.md table.

    Args:
        dest: Vendor directory that holds ``UPSTREAM.md`` and the copied files.

    Returns:
        Problem strings (missing, extra or modified files); an empty list means ok.
    """
    upstream = dest / "UPSTREAM.md"
    if not upstream.is_file():
        return [f"{upstream} missing"]
    expected: dict[str, str] = {}
    for line in upstream.read_text(encoding="utf-8").splitlines():
        if m := TABLE_ROW.match(line):
            expected[m["path"]] = m["sha"]
    problems: list[str] = []
    actual = set(vendored_files(dest))
    problems += [f"extra file not in UPSTREAM.md: {p}" for p in sorted(actual - expected.keys())]
    problems += [f"missing file: {p}" for p in sorted(expected.keys() - actual)]
    for p in sorted(actual & expected.keys()):
        if sha256(dest / p) != expected[p]:
            problems.append(f"modified: {p}")
    return problems


@dataclass(frozen=True)
class Meta:
    """Provenance of a pinned fork copy, written into UPSTREAM.md.

    Attributes:
        url: Repository URL of the fork.
        tag: Tag or ref that was synced.
        commit: Full commit hash the tag resolves to.
        date: Commit date in ISO 8601 format.
    """

    url: str
    tag: str
    commit: str
    date: str


def render_upstream(dest: Path, meta: Meta, rels: list[str], deprecations: list[str]) -> str:
    """Render the text of UPSTREAM.md for a vendor directory.

    Args:
        dest: Vendor directory whose files are hashed into the table.
        meta: Provenance of the pinned copy.
        rels: Relative paths of the copied ``.py`` files.
        deprecations: DeprecationWarning lines seen at import time.

    Returns:
        The Markdown document as one string.
    """
    lines = [
        "# Upstream",
        "",
        "GENERATED by `packages/gateway/scripts/sync_fork.py`. Do not edit anything in this",
        "directory; re-run the script to re-pin.",
        "",
        f"- Repo: {meta.url}",
        f"- Tag: `{meta.tag}`",
        f"- Commit: `{meta.commit}`",
        f"- Commit date: {meta.date}",
        f"- Files: {len(rels)} `.py` + `LICENSE`",
        "",
        "## Copy rules",
        "",
        f"From `{SRC_SUBDIR}/` copy `*.py` only:",
        "",
        f"- Whole dirs: {', '.join(f'`{d}/`' for d in COPY_DIRS)}.",
        "- Excluded inside them: "
        + ", ".join(f"`{p}`" for p in (*(d + "/" for d in EXCLUDE_DIRS), *EXCLUDE_FILES))
        + ".",
        "- Top-level modules: " + ", ".join(f"`{m}`" for m in TOP_MODULES) + ".",
        "- Never: the package `__init__.py`, `api.py`, `coordinator/`, `fmdn_finder/`, "
        "entity platforms.",
        "- Repo-root `LICENSE` -> `LICENSE`.",
        "",
        "## ALLOWED_MISSING",
        "",
        *(f"- `{k}`: {v}" for k, v in ALLOWED_MISSING.items()),
        "",
        "## Notes",
        "",
        *(f"- {n}" for n in NOTES),
        "",
        "## DeprecationWarnings seen at import (Python "
        f"{sys.version_info.major}.{sys.version_info.minor})",
        "",
        *(f"- {d}" for d in deprecations or ["none"]),
        "",
        "## Files",
        "",
        "| path | sha256 |",
        "| --- | --- |",
        *(f"| `{p}` | {sha256(dest / p)} |" for p in vendored_files(dest)),
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ sync


def copy_tree(src: Path, license_file: Path, dest: Path, rels: list[str]) -> None:
    """Replace ``dest`` with a byte-for-byte copy of the listed files and the license.

    Args:
        src: Fork package directory that holds the files.
        license_file: Path of the fork's LICENSE file.
        dest: Destination directory; removed first if it exists.
        rels: Relative paths of the ``.py`` files to copy.
    """
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for rel in rels:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, target)
    shutil.copyfile(license_file, dest / "LICENSE")


# Script run in a subprocess by import_warnings; it imports the entry modules (argv[1] is a JSON
# list of them) and prints the vendored DeprecationWarnings as a JSON list.
_IMPORT_PROBE: Final = """
import json, sys, tempfile, warnings
from pathlib import Path
from findhub_gateway.google import bootstrap
from importlib import import_module
vendor = str(bootstrap.VENDOR_DIR)
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    with tempfile.TemporaryDirectory() as td:
        bootstrap.load_fork(Path(td) / "secrets.json")
        for m in json.loads(sys.argv[1]):
            import_module("custom_components.googlefindmy." + m)
rows = [
    f"{w.category.__name__} {Path(w.filename).as_posix().split('/gfmy/')[-1]}:{w.lineno}: "
    f"{w.message}"
    for w in caught
    if issubclass(w.category, DeprecationWarning) and vendor in w.filename
]
print(json.dumps(rows))
"""
# Fork modules imported by the import probe to surface DeprecationWarnings.
ENTRY_MODULES: Final = (
    "NovaApi.ListDevices.nbe_list_devices",
    "NovaApi.ExecuteAction.LocateTracker.location_request",
    "NovaApi.ExecuteAction.LocateTracker.decrypt_locations",
    "Auth.fcm_receiver_ha",
    "Auth.token_cache",
    "SpotApi.GetEidInfoForE2eeDevices.get_owner_key",
    "ProtoDecoders.decoder",
    "exceptions",
)


def import_warnings(dest: Path) -> list[str]:
    """Import the entry modules in a subprocess and collect vendored DeprecationWarnings.

    The check runs only for the real vendor directory; for any other destination it returns
    an empty list.

    Args:
        dest: Destination directory that was just written.

    Returns:
        Sorted, de-duplicated DeprecationWarning lines raised by the vendored code.

    Raises:
        RuntimeError: If the import probe subprocess exits with a non-zero status.
    """
    if dest.resolve() != VENDOR_DIR.resolve():
        return []
    proc = subprocess.run(
        [sys.executable, "-c", _IMPORT_PROBE, json.dumps(list(ENTRY_MODULES))],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"import probe failed:\n{proc.stderr}")
    rows: list[str] = json.loads(proc.stdout.strip().splitlines()[-1])
    return sorted(set(rows))


def git(*args: str, cwd: Path | None = None) -> str:
    """Run a git command and return its stripped standard output.

    Args:
        *args: Arguments passed to ``git``.
        cwd: Working directory for the command, or None for the current one.

    Returns:
        Standard output of the command, stripped of surrounding whitespace.
    """
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, timeout=300
    ).stdout.strip()


def sync(
    clone: Path,
    ref: str,
    url: str,
    dest: Path = VENDOR_DIR,
    *,
    import_check: bool = True,
) -> list[str]:
    """Copy ``ref`` of ``clone`` into ``dest`` and write its UPSTREAM.md.

    Nothing is written to ``dest`` if the import closure check fails.

    Args:
        clone: Local clone of the fork.
        ref: Tag or commit to copy.
        url: Repository URL recorded in UPSTREAM.md.
        dest: Destination vendor directory.
        import_check: Whether to run the import probe for DeprecationWarnings.

    Returns:
        Error strings; an empty list means the sync succeeded.
    """
    commit = git("-C", str(clone), "rev-parse", f"{ref}^{{commit}}")
    date = git("-C", str(clone), "log", "-1", "--format=%cI", commit)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        archive = subprocess.run(
            ["git", "-C", str(clone), "archive", commit, SRC_SUBDIR, "LICENSE"],
            capture_output=True,
            check=True,
            timeout=300,
        ).stdout
        subprocess.run(["tar", "-x", "-C", str(tmp)], input=archive, check=True, timeout=300)
        src = tmp / SRC_SUBDIR
        rels = select_files(src)
        errors = check_files(src, rels)
        if errors:
            return errors
        copy_tree(src, tmp / "LICENSE", dest, rels)
    deprecations = import_warnings(dest) if import_check else []
    meta = Meta(url=url, tag=ref, commit=commit, date=date)
    (dest / "UPSTREAM.md").write_text(
        render_upstream(dest, meta, rels, deprecations), encoding="utf-8"
    )
    return []


def main(argv: list[str] | None = None) -> int:
    """Run the command-line interface: sync a fork ref, or verify the vendored copy.

    Args:
        argv: Command-line arguments without the program name, or None for ``sys.argv``.

    Returns:
        Process exit status: 0 on success, 1 on failure.
    """
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--ref", help="fork tag or commit")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--clone", type=Path, help="existing local clone of the fork")
    group.add_argument("--url", default=DEFAULT_URL, help="fork URL (shallow-cloned)")
    ap.add_argument("--verify", action="store_true", help="check hashes vs UPSTREAM.md")
    ap.add_argument("--dest", type=Path, default=VENDOR_DIR, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.verify:
        problems = verify(args.dest)
        for p in problems:
            out(p)
        out("vendor integrity: " + ("FAILED" if problems else "ok"))
        return 1 if problems else 0

    if not args.ref:
        ap.error("--ref is required unless --verify")
    if args.clone:
        errors = sync(args.clone, args.ref, DEFAULT_URL, args.dest)
    else:
        with tempfile.TemporaryDirectory() as td:
            git("clone", "--depth", "1", "--branch", args.ref, args.url, td)
            errors = sync(Path(td), args.ref, args.url, args.dest)
    for e in errors:
        out(e)
    if errors:
        out(f"sync FAILED: {len(errors)} problem(s); nothing written")
        return 1
    out(f"synced {args.ref} into {args.dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
