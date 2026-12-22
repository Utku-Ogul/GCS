"""scripts/version.py (release management). A copy of the script runs in a temporary repository; the real one is never touched."""
import datetime as dt
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "version.py"
URL = "https://github.com/Utku-Ogul/GCS"
CHANGELOG = f"""# Changelog

## [Unreleased]

### Fixed
- A thing.

## [1.2.3] - 2026-01-01
### Added
- First.

## [1.0.0] - 2025-01-01
- Old.

[Unreleased]: {URL}/compare/v1.2.3...HEAD
[1.2.3]: {URL}/compare/v1.0.0...v1.2.3
"""
PYPROJECT = '[project]\nname = "gcs-configurator"\nversion = "1.2.3"\nrequires-python = ">=3.11"\n\n[tool.x]\nversion = "9.9.9"\n'
LOCK = '[[package]]\nname = "other"\nversion = "7.0.0"\n\n[[package]]\nname = "gcs-configurator"\nversion = "1.2.3"\n'


@pytest.fixture
def tool(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "configurator").mkdir()
    shutil.copy(SCRIPT, root / "scripts" / "version.py")
    (root / "VERSION").write_text("1.2.3\n", encoding="utf-8")
    (root / "configurator" / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "configurator" / "uv.lock").write_text(LOCK, encoding="utf-8")
    (root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("unit_version_script", root / "scripts" / "version.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.ROOT == root                       # everything below stays inside tmp_path
    return m


# ---------------------------------------------------------------- reading
@pytest.mark.parametrize("text", ["1.2", "v1.2.3", "1.2.3-rc1", "", "1.2.3.4"])
def test_invalid_version_file(tool, text, capsys):
    tool.VERSION_FILE.write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        tool.read_version()
    assert e.value.code == 1 and "MAJOR.MINOR.PATCH" in capsys.readouterr().err


def test_versions_of_the_other_files(tool):
    assert tool.read_version() == tool.pyproject_version() == tool.lock_version() == "1.2.3"
    tool.PYPROJECT.write_text("[project]\n", encoding="utf-8")
    tool.UV_LOCK.write_text("", encoding="utf-8")
    assert tool.pyproject_version() is None and tool.lock_version() is None
    tool.UV_LOCK.unlink()
    assert tool.lock_version() is None


def test_changelog_sections_and_notes(tool):
    assert list(tool.changelog_sections()) == ["Unreleased", "1.2.3", "1.0.0"]
    assert tool.notes("v1.2.3") == tool.notes("1.2.3") == "### Added\n- First."
    assert tool.notes("1.0.0") == "- Old."                                    # link definitions are dropped


@pytest.mark.parametrize("version", ["v9.9.9", "1.2", ""])
def test_notes_of_an_unknown_version_fail(tool, version, capsys):
    with pytest.raises(SystemExit):
        tool.notes(version)
    assert "no section" in capsys.readouterr().err


# ---------------------------------------------------------------- check
@pytest.mark.parametrize("tag", [None, "v1.2.3"])
def test_consistent(tool, tag, capsys):
    tool.check(tag)
    assert "ok: version 1.2.3" in capsys.readouterr().out


def test_no_lock_file_is_fine(tool):
    tool.UV_LOCK.unlink()
    tool.check(None)


def replace(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


@pytest.mark.parametrize("damage,message", [
    (lambda t: replace(t.PYPROJECT, '"1.2.3"', '"1.2.4"'), "pyproject.toml"),
    (lambda t: replace(t.PYPROJECT, 'version = "1.2.3"\n', ''), "pyproject.toml"),
    (lambda t: replace(t.UV_LOCK, '"1.2.3"', '"1.2.2"'), "uv.lock"),
    (lambda t: replace(t.CHANGELOG, "## [Unreleased]", "## Unreleased"), "Unreleased"),
    (lambda t: replace(t.CHANGELOG, "## [1.2.3]", "## [1.2.4]"), "no section for 1.2.3"),
    (lambda t: t.VERSION_FILE.write_text("1.2.4", encoding="utf-8"), "no section for 1.2.4")])
def test_every_disagreement_fails(tool, damage, message, capsys):
    damage(tool)
    with pytest.raises(SystemExit) as e:
        tool.check(None)
    assert e.value.code == 1 and message in capsys.readouterr().err


@pytest.mark.parametrize("tag", ["1.2.3", "v1.2.4", "v1.2", "", "V1.2.3", "v1.2.3-rc1"])
def test_wrong_tag(tool, tag, capsys):
    with pytest.raises(SystemExit):
        tool.check(tag)
    assert "does not match" in capsys.readouterr().err


def test_all_problems_are_listed_together(tool, capsys):
    tool.VERSION_FILE.write_text("2.0.0", encoding="utf-8")
    with pytest.raises(SystemExit):
        tool.check("v1.0.0")
    err = capsys.readouterr().err
    assert all(w in err for w in ("pyproject.toml", "uv.lock", "no section", "tag"))


# ---------------------------------------------------------------- command line and git
@pytest.mark.parametrize("argv,output", [(["check"], "ok: version 1.2.3"), (["check", "--tag", "v1.2.3"], "with tag v1.2.3"), (["notes", "v1.0.0"], "- Old.")])
def test_commands(tool, monkeypatch, capsys, argv, output):
    monkeypatch.setattr(sys, "argv", ["version.py", *argv])
    tool.main()
    assert output in capsys.readouterr().out


@pytest.mark.parametrize("argv", [[], ["bump"], ["bump", "huge"], ["notes"], ["release"]])
def test_wrong_command_line(tool, monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["version.py", *argv])
    with pytest.raises(SystemExit) as e:
        tool.main()
    assert e.value.code == 2


def test_main_bump_passes_the_part(tool, monkeypatch):
    parts = []
    monkeypatch.setattr(tool, "bump", parts.append)
    monkeypatch.setattr(sys, "argv", ["version.py", "bump", "minor"])
    tool.main()
    assert parts == ["minor"]


@pytest.mark.parametrize("desc,expected", [("v1.2.3-1-gabc", "1.2.3\nbuild: v1.2.3-1-gabc\n"), ("", "1.2.3\n")])
def test_show(tool, monkeypatch, capsys, desc, expected):
    monkeypatch.setattr(tool.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0 if desc else 128, desc, ""))
    monkeypatch.setattr(sys, "argv", ["version.py", "show"])
    tool.main()
    assert capsys.readouterr().out == expected


def test_failed_command_stops(tool, monkeypatch, capsys):
    monkeypatch.setattr(tool.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "boom"))
    with pytest.raises(SystemExit):
        tool.run("git", "status")
    assert "git status failed" in capsys.readouterr().err
    assert tool.run("git", "status", check=False) == ""


# ---------------------------------------------------------------- bump, in a real temporary git repository
def git(tool, *args):
    return subprocess.run(["git", *args], cwd=tool.ROOT, capture_output=True, encoding="utf-8", check=True).stdout.strip()


@pytest.fixture
def repo(tool, monkeypatch, tmp_path):
    empty = tmp_path / "gitconfig"
    empty.write_bytes(b"")
    for k, val in {"GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_SYSTEM": str(empty), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CEILING_DIRECTORIES": str(tmp_path)}.items():
        monkeypatch.setenv(k, val)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(k, raising=False)
    real, uv_calls = tool.run, []

    def run(*cmd, **kw):                                                       # uv itself is never run
        if cmd[0] != "uv":
            return real(*cmd, **kw)
        uv_calls.append((cmd, kw["cwd"]))
        tool.UV_LOCK.write_text(tool.UV_LOCK.read_text(encoding="utf-8").replace('"1.2.3"', f'"{tool.read_version()}"'), encoding="utf-8")
        return ""
    monkeypatch.setattr(tool, "run", run)
    monkeypatch.setattr(tool.shutil, "which", lambda name: "/usr/bin/uv")
    tool.uv_calls = uv_calls
    (tool.ROOT / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    git(tool, "init", "-q", "-b", "main")

    def commit():
        git(tool, "add", "-A")
        git(tool, "commit", "-q", "-m", "c", "--allow-empty")
    commit()
    tool.commit = commit
    return tool


@pytest.mark.parametrize("part,new", [("patch", "1.2.4"), ("minor", "1.3.0"), ("major", "2.0.0")])
def test_bump_writes_everything_and_commits_on_a_release_branch(repo, part, new, capsys):
    main_before = git(repo, "rev-parse", "main")
    repo.bump(part)
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == f"release/v{new}" and git(repo, "rev-parse", "main") == main_before
    assert git(repo, "log", "-1", "--format=%s") == f"Release v{new}" and git(repo, "status", "--porcelain") == ""
    assert repo.VERSION_FILE.read_text(encoding="utf-8") == new + "\n" and repo.pyproject_version() == new
    assert 'version = "9.9.9"' in repo.PYPROJECT.read_text(encoding="utf-8") and 'requires-python = ">=3.11"' in repo.PYPROJECT.read_text(encoding="utf-8")
    log = repo.CHANGELOG.read_text(encoding="utf-8")
    today = dt.date.today().isoformat()
    assert f"## [Unreleased]\n\n## [{new}] - {today}\n" in log and repo.changelog_sections()["Unreleased"].strip() == ""
    assert repo.notes(new) == "### Fixed\n- A thing." and repo.notes("1.2.3") == "### Added\n- First."
    assert f"[Unreleased]: {URL}/compare/v{new}...HEAD\n[{new}]: {URL}/compare/v1.2.3...v{new}\n" in log
    assert git(repo, "tag", "--list") == ""                                    # tags are made after the merge
    assert "git push" in capsys.readouterr().out


def test_bump_runs_uv_lock_offline(repo):
    repo.bump("patch")
    assert repo.uv_calls == [(("uv", "lock", "--offline"), repo.ROOT / "configurator")] and repo.lock_version() == "1.2.4"


def refused(repo, capsys, message):
    branch, head = git(repo, "rev-parse", "--abbrev-ref", "HEAD"), git(repo, "rev-parse", "HEAD")
    status, branches = git(repo, "status", "--porcelain"), git(repo, "branch", "--list")
    with pytest.raises(SystemExit):
        repo.bump("patch")
    assert message in capsys.readouterr().err
    assert (git(repo, "rev-parse", "--abbrev-ref", "HEAD"), git(repo, "rev-parse", "HEAD")) == (branch, head)
    assert (git(repo, "status", "--porcelain"), git(repo, "branch", "--list")) == (status, branches)


def test_bump_without_uv_is_refused_before_anything_changes(repo, monkeypatch, capsys):
    monkeypatch.setattr(repo.shutil, "which", lambda name: None)
    refused(repo, capsys, "uv is not installed")


def test_bump_without_a_lock_file_needs_no_uv(repo, monkeypatch):
    repo.UV_LOCK.unlink()
    repo.commit()
    monkeypatch.setattr(repo.shutil, "which", lambda name: None)
    repo.bump("patch")
    assert repo.uv_calls == [] and git(repo, "status", "--porcelain") == "" and repo.VERSION_FILE.read_text(encoding="utf-8") == "1.2.4\n"


@pytest.mark.parametrize("rel", ["VERSION", "new_file"])
def test_bump_needs_a_clean_tree(repo, rel, capsys):
    (repo.ROOT / rel).write_text("1.2.3\n\n", encoding="utf-8")
    refused(repo, capsys, "not clean")


def test_bump_only_from_main(repo, capsys):
    git(repo, "switch", "-q", "-c", "topic")
    refused(repo, capsys, "from main")


def test_bump_refuses_an_existing_tag(repo, capsys):
    git(repo, "tag", "v1.2.4")
    refused(repo, capsys, "already exists")


@pytest.mark.parametrize("body", ["", "\n### Fixed\n", "\nplain text\n"])
def test_bump_needs_release_notes(repo, capsys, body):
    repo.CHANGELOG.write_text(CHANGELOG.replace("\n### Fixed\n- A thing.\n", body), encoding="utf-8")
    repo.commit()
    refused(repo, capsys, "no release notes")


@pytest.mark.parametrize("heading", ["## [Unreleased] ", "## [Unreleased] - next"])
def test_bump_with_a_decorated_unreleased_heading(repo, heading):
    replace(repo.CHANGELOG, "## [Unreleased]", heading)
    repo.commit()
    repo.bump("patch")
    assert git(repo, "status", "--porcelain") == ""
