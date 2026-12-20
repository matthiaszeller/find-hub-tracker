"""One failing fixture per rule of `check_arch_docs`, and the real docs passing."""

from pathlib import Path

import check_arch_docs as cad

ROOT = Path(__file__).resolve().parents[2]

LEVELS = [{"app"}, {"services", "adapters"}, {"domain"}]
MODULES = {"app.cli", "services.run", "adapters.web", "domain.model", "errors"}
LAYERS = """
    subgraph app["app"]
        app_cli["app.cli<br/>entry"]
    end
    subgraph services["services"]
        services_run["services.run<br/>x"]
    end
    subgraph adapters["adapters"]
        adapters_web["adapters.web<br/>x"]
    end
    subgraph domain["domain"]
        domain_model["domain.model<br/>x"]
    end
    errors["errors<br/>exceptions"]
    ext["httpx<br/>external"]
"""


def lines(text: str) -> list[str]:
    return text.strip("\n").splitlines()


def test_real_docs_pass() -> None:
    assert cad.check(ROOT) == []


def test_layers_fixture_passes() -> None:
    assert cad.check_layers(lines(LAYERS), MODULES, LEVELS) == []


def test_layers_missing_and_extra_module() -> None:
    drawn = LAYERS.replace("services.run", "services.foo")
    assert cad.check_layers(lines(drawn), MODULES, LEVELS) == [
        "module services.run not drawn",
        "module services.foo missing",
    ]


def test_layers_module_in_wrong_subgraph() -> None:
    drawn = LAYERS.replace('adapters_web["adapters.web', 'adapters_web["services.run').replace(
        'services_run["services.run', 'services_run["adapters.web'
    )
    assert cad.check_layers(lines(drawn), MODULES, LEVELS) == [
        "module adapters.web is in subgraph services, not adapters",
        "module services.run is in subgraph adapters, not services",
    ]


def test_layers_order_differs() -> None:
    swapped = [{"services", "adapters"}, {"app"}, {"domain"}]
    [problem] = cad.check_layers(lines(LAYERS), MODULES, swapped)
    assert problem.startswith("layer order")


def test_layers_sibling_order_is_free() -> None:
    assert cad.follows_levels(["app", "adapters", "services", "domain"], LEVELS)
    assert not cad.follows_levels(["app", "adapters", "domain", "services"], LEVELS)


def test_layerless_module_must_be_outside_subgraphs() -> None:
    inside = LAYERS.replace('errors["errors', 'x["services.run').replace("ext[", "errors[")
    problems = cad.check_layers(lines(inside), MODULES, LEVELS)
    assert "module errors is in no layer: draw it outside the subgraphs" in problems


ER = """
erDiagram
    devices {
        text id PK
        text note "NULL"
    }
"""
SNAPSHOT = """journal_mode wal
table devices
  column id VARCHAR NOT NULL default=None pk=1
  column note VARCHAR NULL default=None pk=0
"""


def test_data_matches_snapshot_in_any_column_order() -> None:
    reordered = 'erDiagram\n devices {\n  text note "NULL"\n  text id PK\n }'
    assert cad.check_data(lines(ER), SNAPSHOT) == []
    assert cad.check_data(lines(reordered), SNAPSHOT) == []


def test_data_differs_from_snapshot() -> None:
    drawn = ER.replace('text note "NULL"', "int other")
    assert cad.check_data(lines(drawn), SNAPSHOT) == [
        "devices.note drawn as None, schema snapshot has ('text', True)",
        "devices.other drawn as ('int', False), schema snapshot has None",
    ]
    assert cad.check_data(lines(ER), SNAPSHOT + "table fixes\n") == ["table fixes not drawn"]


KNOWN = {"A_S": {5.0}, "push_x_s": {60.0}}


def test_timeout_table() -> None:
    ok = ["| Name | Value |", "|---|---|", "| `A_S` | `5 s` |", "| `push_x_s` | `60 s default` |"]
    assert cad.check_timeout_table(ok, KNOWN) == []
    bad = [*ok, "| `A_S` | `6 s` |", "| `NOPE_S` | `1 s` |"]
    assert cad.check_timeout_table(bad, KNOWN) == [
        "A_S: table says `6 s`, code has [5.0]",
        "NOPE_S is not a constant or setting in the code",
    ]


def test_timeout_tokens() -> None:
    assert cad.check_timeout_tokens(["x: A_S 5 s, push_x_s 60 s"], KNOWN) == []
    assert cad.check_timeout_tokens(["x: A_S 7 s, B_S, push_x_s"], KNOWN) == [
        "A_S: diagram says 7 s, code has [5.0]",
        "B_S is not a constant or setting in the code",
    ]


def test_codes() -> None:
    table = ["| code |", "|---|", "| `a` |", "| `b` |", "| `b` |", "| `z` |"]
    assert cad.check_codes(table, {"a", "b"}) == ["code b listed 2 times", "unknown code z"]
    assert cad.check_codes(table[:3], {"a", "b"}) == ["code b missing"]


def test_anchors_are_found() -> None:
    text = (
        "```mermaid\n%% arch-check: one\nflowchart TB\n  a\n```\n\n"
        "<!-- arch-check: two -->\n| h |\n|---|\n| r |\n"
    )
    one, two = cad.find_anchors("p", text)
    assert (one.id, one.body) == ("one", ["flowchart TB", "  a"])
    assert (two.id, two.body) == ("two", ["| h |", "|---|", "| r |"])


def write_docs(root: Path, text: str) -> None:
    (root / "docs" / "arch").mkdir(parents=True)
    (root / "docs" / "arch" / "tracker.md").write_text(text)


def test_missing_duplicate_and_unknown_anchors(tmp_path: Path) -> None:
    anchor = "```mermaid\n%% arch-check: tracker-cycle\nsequenceDiagram\n```\n"
    write_docs(tmp_path, anchor * 2 + "<!-- arch-check: made-up -->\n")
    problems = cad.check(tmp_path)
    assert "docs/arch/tracker.md: tracker-cycle: found 2 times, expected once" in [
        f"docs/arch/{p}" for p in problems
    ]
    assert "tracker.md: made-up: unknown anchor id" in problems
    assert "tracker.md: tracker-alerts: found 0 times, expected once" in problems
