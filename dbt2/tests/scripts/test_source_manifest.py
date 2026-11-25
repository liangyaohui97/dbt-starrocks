"""Guard source-distribution contents for the native adapter track."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def test_native_sources_are_included_but_generated_environments_are_pruned():
    lines = [
        line.strip()
        for line in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

    include_index = lines.index("recursive-include dbt2 *.md *.py *.sh *.yml *.yaml *.sql *.csv *.patch *.txt *.json")
    for generated in (
        "prune dbt2/driver-validation/.venv",
        "prune dbt2/driver-validation/.cache",
        "prune dbt2/driver-validation/artifacts",
    ):
        assert generated in lines
        assert lines.index(generated) > include_index

    assert "prune dbt2/acceptance/logs" in lines
    assert "recursive-exclude dbt2/acceptance/acceptance-artifacts-* *" in lines
    assert "global-exclude *.pyc *.pyo *.so *.dylib *.dll" in lines
