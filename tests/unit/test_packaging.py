"""Packaging invariants for the Python (dbt Core 1.x) adapter artifact."""

import ast
from pathlib import Path

from packaging.requirements import Requirement


ROOT = Path(__file__).resolve().parents[2]


def _install_requires():
    tree = ast.parse((ROOT / "setup.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != "setup":
            continue
        for keyword in node.keywords:
            if keyword.arg == "install_requires":
                return ast.literal_eval(keyword.value)
    raise AssertionError("setup.py must declare install_requires")


def test_dbt_core_dependency_excludes_v2():
    requirements = [
        Requirement(value)
        for value in _install_requires()
        if Requirement(value).name == "dbt-core"
    ]

    assert len(requirements) == 2
    for requirement in requirements:
        assert requirement.marker is not None
        assert not requirement.specifier.contains("2.0.0")
        assert requirement.specifier.contains("1.12.0")

    active = {
        python_version: [
            requirement
            for requirement in requirements
            if requirement.marker.evaluate({"python_version": python_version})
        ]
        for python_version in ("3.12", "3.14")
    }
    assert len(active["3.12"]) == 1
    assert len(active["3.14"]) == 1
