"""Every job that walks letters for a manual rule run asks the throttle first (export-integration
spec S 5.5): a function that calls `execute(..., trigger=RuleRun.Trigger.MANUAL)` also calls
`throttled(`. A new walker (`apply_rule_to_documents` of `runRuleOnDocuments`) is held to it."""

import ast
from pathlib import Path

APPS = Path(__file__).resolve().parent.parent / "apps"


def _manual_execute(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
    if name != "execute":
        return False
    return any(
        keyword.arg == "trigger" and ast.unparse(keyword.value).endswith("Trigger.MANUAL")
        for keyword in node.keywords
    )


def _calls(function: ast.AST, name: str) -> bool:
    return any(
        isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == name)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == name)
        )
        for node in ast.walk(function)
    )


def walkers() -> dict[str, bool]:
    """Every function that runs a manual run's `execute`, and whether it asks `throttled`."""
    found: dict[str, bool] = {}
    for path in sorted(APPS.rglob("*.py")):
        if "/migrations/" in str(path):
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and any(
                _manual_execute(inner) for inner in ast.walk(node)
            ):
                found[f"{path.relative_to(APPS.parent)}:{node.name}"] = _calls(node, "throttled")
    return found


def test_every_manual_run_asks_the_throttle() -> None:
    found = walkers()
    assert "apps/rules/jobs.py:apply_rule_batch" in found
    assert {name for name, asks in found.items() if not asks} == set()
