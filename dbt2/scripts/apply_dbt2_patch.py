#!/usr/bin/env python3
"""Apply the StarRocks native-adapter patches to a dbt Core v2 checkout.

The patches target the upstream Rust monorepo, not this Python package.  A
cumulative --check uses a temporary Git index, so it never modifies the target
working tree and still validates patches that build on one another.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


DEFAULT_SERIES = [
    "dbt-core-2.0.11.patch",
    "dbt-starrocks-macros.patch",
]


def _run(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def _git(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> str:
    result = _run(["git", *command], cwd=cwd, env=env, capture=True)
    return result.stdout.strip()


def _patches(patch_dir: Path) -> list[Path]:
    series_file = patch_dir / "series.txt"
    if series_file.exists():
        names = [
            line.strip()
            for line in series_file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    else:
        names = DEFAULT_SERIES

    patches = []
    for name in names:
        path = patch_dir / name
        if not path.is_file():
            raise FileNotFoundError(f"Missing patch: {path}")
        patches.append(path)
    return patches


def _check(dbt_repo: Path, patches: list[Path]) -> None:
    with tempfile.TemporaryDirectory(prefix="dbt-starrocks-index-") as temporary:
        index_path = Path(temporary) / "index"
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(index_path)
        _git(["read-tree", "HEAD"], cwd=dbt_repo, env=env)
        for patch in patches:
            _git(
                ["apply", "--cached", "--whitespace=nowarn", str(patch)],
                cwd=dbt_repo,
                env=env,
            )
            print(f"checked {patch.name}")


def _apply(dbt_repo: Path, patches: list[Path]) -> None:
    for patch in patches:
        _run(
            ["git", "apply", "--whitespace=nowarn", str(patch)],
            cwd=dbt_repo,
        )
        print(f"applied {patch.name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dbt_repo", type=Path, help="Path to a dbt Core v2 Git checkout")
    parser.add_argument(
        "--patch-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "patches",
        help="Directory containing the ordered patch series",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate the cumulative series without changing the checkout",
    )
    args = parser.parse_args(argv)

    dbt_repo = args.dbt_repo.resolve()
    if not (dbt_repo / ".git").exists():
        parser.error(f"Not a Git checkout: {dbt_repo}")

    try:
        patches = _patches(args.patch_dir.resolve())
        if args.check:
            _check(dbt_repo, patches)
            print(f"OK: {len(patches)} patches apply to {dbt_repo}")
        else:
            _apply(dbt_repo, patches)
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr, end="")
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
