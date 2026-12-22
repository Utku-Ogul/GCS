"""scripts/check_private.py in a temporary repository. The secrets are put together here, so this file is clean itself."""
import importlib.util
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_private.py"
SECRETS = {
    "private key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "GitHub token": "gh" + "p_" + "a1" * 18,
    "API key": "sk" + "-ant-" + "x9" * 15,
    "password or key in an assignment": "api_" + "key = 'a8f5f167f44f4964e6c998de'",
    "home folder": "/ho" + "me/somebody/file.txt",
    "e-mail address": "somebody" + "@gmail.com",
}
NOREPLY = "1+x@users.noreply.github.com"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(k, raising=False)
    spec = importlib.util.spec_from_file_location("check_private", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    commit(tmp_path)
    return tmp_path, mod


def git(path, *args):
    subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=path, check=True, capture_output=True)


def commit(path, mail=NOREPLY, message="change"):
    git(path, "add", "-A")
    git(path, "-c", "user.name=x", "-c", f"user.email={mail}", "commit", "-q", "--allow-empty", "-m", message)


@pytest.mark.parametrize("kind", SECRETS)
def test_secret_in_a_file_is_reported_without_showing_it(repo, capsys, kind):
    path, mod = repo
    (path / "conf.py").write_text(f"x = 1\n{SECRETS[kind]}\n", encoding="utf-8")
    assert mod.main([]) == 1
    err = capsys.readouterr().err
    assert f"conf.py:2: {kind}" in err and SECRETS[kind] not in err


@pytest.mark.parametrize("kind", SECRETS)
def test_secret_removed_by_a_later_commit_is_still_found(repo, kind):
    path, mod = repo
    (path / "conf.py").write_text(SECRETS[kind] + "\n", encoding="utf-8")
    commit(path)
    (path / "conf.py").unlink()
    commit(path)
    assert mod.main([]) == 0 and mod.main(["HEAD~2..HEAD"]) == 1


@pytest.mark.parametrize("name", ["flight.tlog", "00000012.BIN", "local.env", ".env", "mav.parm", "configurator/logs/a.txt",
                                  "configurator/backups/x.param", "configurator/builds/mine.json", "signing_keys.json", "server.pem"])
def test_files_that_must_not_be_published(repo, name):
    path, mod = repo
    (path / name).parent.mkdir(parents=True, exist_ok=True)
    (path / name).write_bytes(b"\0\1")
    assert mod.main([]) == 1
    commit(path)
    (path / name).unlink()
    commit(path)
    assert mod.main(["HEAD~2..HEAD"]) == 1


def test_real_author_address_is_found(repo):
    path, mod = repo
    commit(path, mail="somebody" + "@gmail.com")
    assert mod.main(["HEAD~1..HEAD"]) == 1


def test_secret_in_a_commit_message_is_found(repo):
    path, mod = repo
    commit(path, message="key " + SECRETS["GitHub token"])
    assert mod.main(["HEAD~1..HEAD"]) == 1


@pytest.mark.parametrize("line", ["user@example.com", "noreply" + "@anthropic.com", "password = os.environ['PW']", "/home/user/x", "api_key: str",
                                  "https://shop.example/line-3220-sk-motor-series-490kv-and-more"])
def test_harmless_text_passes(repo, line):
    path, mod = repo
    (path / "b.txt").write_text(line + "\n", encoding="utf-8")
    commit(path)
    assert mod.main(["HEAD~1..HEAD"]) == 0


def test_ignored_files_do_not_count(repo):
    path, mod = repo
    (path / ".gitignore").write_text("*.tlog\n", encoding="utf-8")
    (path / "x.tlog").write_bytes(b"\0")
    assert mod.main([]) == 0
