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


def test_in_process_full_paths_and_default_series(tmp_path, capsys):
    import importlib.util
    import runpy
    import pytest

    spec = importlib.util.spec_from_file_location("apply_dbt2_patch", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    repo = _repo(tmp_path)
    patch_dir = tmp_path / "default_patches"
    patch_dir.mkdir()
    _patch(patch_dir / "dbt-core-2.0.11.patch", "base\n", "one\n")
    _patch(patch_dir / "dbt-starrocks-macros.patch", "one\n", "two\n")

    # Default series fallback (no series.txt)
    assert mod.main([str(repo), "--patch-dir", str(patch_dir), "--check"]) == 0
    assert "OK: 2 patches apply" in capsys.readouterr().out
    assert mod.main([str(repo), "--patch-dir", str(patch_dir)]) == 0
    assert (repo / "adapter.txt").read_text(encoding="utf-8") == "two\n"

    # Non-git directory triggers parser.error
    not_git = tmp_path / "not_git"
    not_git.mkdir()
    with pytest.raises(SystemExit) as exc:
        mod.main([str(not_git), "--patch-dir", str(patch_dir)])
    assert exc.value.code == 2

    # Missing patch error path in-process
    bad_dir = tmp_path / "bad_patches"
    bad_dir.mkdir()
    (bad_dir / "series.txt").write_text("# comment\n\nmissing.patch\n", encoding="utf-8")
    assert mod.main([str(repo), "--patch-dir", str(bad_dir), "--check"]) == 1
    assert "Missing patch" in capsys.readouterr().err

    # Failing patch with stderr in-process
    fail_dir = tmp_path / "fail_patches"
    fail_dir.mkdir()
    _patch(fail_dir / "bad.patch", "nope\n", "changed\n")
    (fail_dir / "series.txt").write_text("bad.patch\n", encoding="utf-8")
    assert mod.main([str(repo), "--patch-dir", str(fail_dir), "--check"]) == 1
    assert "error:" in capsys.readouterr().err

    # __main__ entrypoint
    old_argv = sys.argv[:]
    try:
        sys.argv = [str(SCRIPT), str(repo), "--patch-dir", str(bad_dir), "--check"]
        with pytest.raises(SystemExit) as exc:
            runpy.run_path(str(SCRIPT), run_name="__main__")
        assert exc.value.code == 1
    finally:
        sys.argv = old_argv
