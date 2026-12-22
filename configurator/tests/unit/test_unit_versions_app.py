"""Application version and git build string (app/version.py). git is never really run."""
import subprocess

import pytest

from app import version as ver


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "VERSION").write_text("1.2.3\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(ver, "REPO_DIR", tmp_path)
    monkeypatch.setattr(ver, "VERSION_FILE", tmp_path / "VERSION")
    monkeypatch.setattr(ver.shutil, "which", lambda name: "/usr/bin/git")
    ver.version_info.cache_clear()
    yield tmp_path
    ver.version_info.cache_clear()


def git(monkeypatch, describe=None, commit=None, branch=None):
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        out = describe if "describe" in cmd else branch if "--abbrev-ref" in cmd else commit
        return subprocess.CompletedProcess(cmd, 0 if out is not None else 128, (out or "") + "\n", "")
    monkeypatch.setattr(ver.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("text", ["0.0.0", "1.2.3", "10.20.30", "  2.0.1 \n"])
def test_valid_version_file(repo, text):
    (repo / "VERSION").write_text(text, encoding="utf-8")
    assert ver.read_version() == text.strip()


@pytest.mark.parametrize("text", ["", "1.2", "1.2.3.4", "v1.2.3", "1.2.3-rc1", "1.2.x", "1,2,3", "1.2.3\n4.5.6"])
def test_invalid_version_file(repo, text):
    (repo / "VERSION").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="MAJOR.MINOR.PATCH"):
        ver.read_version()


def test_missing_version_file(repo):
    (repo / "VERSION").unlink()
    with pytest.raises(FileNotFoundError):
        ver.read_version()


@pytest.mark.parametrize("describe,commit,build,release", [
    ("v1.2.3", "abc", "v1.2.3", True),
    ("v1.2.3-4-gabc", "abc", "v1.2.3-4-gabc", False),
    ("v1.2.3-dirty", "abc", "v1.2.3-dirty", False),
    ("v1.2.3-4-gabc-dirty", "abc", "v1.2.3-4-gabc-dirty", False),
    ("v1.2.2-9-gabc", "abc", "v1.2.3-dev+gabc", False),
    ("v1.2.2-9-gabc-dirty", "abc", "v1.2.3-dev+gabc-dirty", False),
    ("v1.2.30", "abc", "v1.2.3-dev+gabc", False),
    ("v1.2.3rc1", "abc", "v1.2.3-dev+gabc", False),
    ("v1x2x3", "abc", "v1.2.3-dev+gabc", False),
    ("abc", "abc", "v1.2.3-dev+gabc", False),
    ("abc-dirty", "abc", "v1.2.3-dev+gabc-dirty", False),
    (None, "abc", "v1.2.3-dev+gabc", False),
    (None, None, "v1.2.3", True)])
def test_build_string(repo, monkeypatch, describe, commit, build, release):
    git(monkeypatch, describe, commit, "main")
    info = ver.version_info()
    assert info == {"version": "1.2.3", "build": build, "commit": commit, "branch": "main", "release": release}


def test_git_is_called_without_shell_in_the_repository_with_a_timeout(repo, monkeypatch):
    calls = git(monkeypatch, "v1.2.3", "abc", "main")
    ver.version_info()
    ver.version_info()
    assert len(calls) == 3                                       # cached
    assert all(c[0] == "/usr/bin/git" and kw["cwd"] == repo and kw["timeout"] > 0 and not kw.get("shell") for c, kw in calls)


@pytest.mark.parametrize("error", [OSError("no"), subprocess.TimeoutExpired("git", 3), subprocess.SubprocessError()])
def test_broken_git_does_not_stop_the_application(repo, monkeypatch, error):
    def run(*a, **k):
        raise error
    monkeypatch.setattr(ver.subprocess, "run", run)
    assert ver.version_info() == {"version": "1.2.3", "build": "v1.2.3", "commit": None, "branch": None, "release": True}


@pytest.mark.parametrize("without", ["program", "repository"])
def test_without_git_or_repository_nothing_is_run(repo, monkeypatch, without):
    calls = git(monkeypatch, "v9.9.9", "abc", "main")
    if without == "program":
        monkeypatch.setattr(ver.shutil, "which", lambda name: None)
    else:
        (repo / ".git").rmdir()
    assert ver.version_info()["build"] == "v1.2.3" and calls == []


@pytest.mark.parametrize("code,out,expected", [(0, " x \n", "x"), (0, "", None), (0, "\n", None), (1, "x", None), (128, "", None)])
def test_git_output(repo, monkeypatch, code, out, expected):
    monkeypatch.setattr(ver.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, code, out, ""))
    assert ver._git("status") == expected


def test_git_file_of_a_worktree_counts_as_repository(repo, monkeypatch):
    (repo / ".git").rmdir()
    (repo / ".git").write_text("gitdir: /elsewhere", encoding="utf-8")
    git(monkeypatch, "v1.2.3", "abc", "topic")
    assert ver.version_info()["commit"] == "abc"
