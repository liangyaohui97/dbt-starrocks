"""Black-box tests for the upstream dbt Core patch applier."""

import difflib
from pathlib import Path
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "apply_dbt2_patch.py"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return result.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "dbt"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "tests@example.invalid")
    _git(repo, "config", "user.name", "Tests")
    (repo / "adapter.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "adapter.txt")
    _git(repo, "commit", "-qm", "base")
    return repo


def _patch(path: Path, before: str, after: str) -> None:
    path.write_text(
        "".join(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile="a/adapter.txt",
                tofile="b/adapter.txt",
            )
        ),
        encoding="utf-8",
    )


def _run(repo: Path, patch_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(repo), "--patch-dir", str(patch_dir), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_check_is_cumulative_and_does_not_modify_checkout(tmp_path):
    repo = _repo(tmp_path)
    patch_dir = tmp_path / "patches"
    patch_dir.mkdir()
    _patch(patch_dir / "01.patch", "base\n", "first\n")
    _patch(patch_dir / "02.patch", "first\n", "second\n")
    (patch_dir / "series.txt").write_text("01.patch\n02.patch\n", encoding="utf-8")

    result = _run(repo, patch_dir, "--check")

    assert result.returncode == 0, result.stderr
    assert "OK: 2 patches apply" in result.stdout
    assert (repo / "adapter.txt").read_text(encoding="utf-8") == "base\n"
    assert _git(repo, "status", "--porcelain") == ""

    result = _run(repo, patch_dir)
    assert result.returncode == 0, result.stderr
    assert (repo / "adapter.txt").read_text(encoding="utf-8") == "second\n"


def test_check_reports_patch_that_does_not_apply(tmp_path):
    repo = _repo(tmp_path)
    patch_dir = tmp_path / "patches"
    patch_dir.mkdir()
    _patch(patch_dir / "01.patch", "missing\n", "replacement\n")
    (patch_dir / "series.txt").write_text("01.patch\n", encoding="utf-8")

    result = _run(repo, patch_dir, "--check")

    assert result.returncode == 1
    assert "error:" in result.stderr
    assert (repo / "adapter.txt").read_text(encoding="utf-8") == "base\n"


def test_missing_patch_is_reported(tmp_path):
    repo = _repo(tmp_path)
    patch_dir = tmp_path / "patches"
    patch_dir.mkdir()
    (patch_dir / "series.txt").write_text("missing.patch\n", encoding="utf-8")

    result = _run(repo, patch_dir, "--check")

    assert result.returncode == 1
    assert "Missing patch" in result.stderr
