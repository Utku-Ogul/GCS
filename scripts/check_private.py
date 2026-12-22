#!/usr/bin/env python3
"""Refuses to publish private data: keys, tokens, home folders, e-mail addresses, recordings and logs of a vehicle.

    python3 scripts/check_private.py                 # tracked files + files ready to be committed
    python3 scripts/check_private.py origin/main..   # also everything the commits of this range added, and their authors

Only the place of a finding is printed, never the secret itself. Runs before every push (`make hooks`) and in GitHub Actions.
A harmless line can be marked with the comment `private-ok`.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = {
    "private key": r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}",
    "API key": r"(?<![\w-])sk-[A-Za-z0-9_-]{20,}|\bAIza[A-Za-z0-9_-]{35}|\bAKIA[A-Z0-9]{16}\b|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bnpm_[A-Za-z0-9]{36}",
    "JSON web token": r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.",
    "password or key in an assignment": r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|passw(?:or)?d)\b[\"']?\s*[:=]\s*[\"'][^\"'\s{}<>$]{12,}[\"']",
    "home folder": r"/(?:home|Users)/(?!(?:user|runner|name|you|username)\b)[A-Za-z0-9._-]+/",
    "e-mail address": r"\b[A-Za-z0-9._%+-]+@(?!(?:[\w-]+\.)*(?:example\.(?:com|org|net)|noreply\.github\.com|anthropic\.com)\b)[A-Za-z0-9-]+\.(?:com|org|net|edu|io|me|dev|tr)\b",
}
PATTERNS = {name: re.compile(p) for name, p in RULES.items()}
FILES = re.compile(r"(?i)\.(?:tlog|tlog\.raw|bin|pem|key|p12|pfx|parm|sqlite|db)$|(?:^|/)(?:\.env|local\.env|signing_keys\.json|settings\.local\.json|credentials\.json)$"
                   r"|^configurator/(?:backups|logs|tlogs)/|^configurator/builds/.*\.json$")
SKIP = re.compile(r"(?:^|/)(?:uv\.lock|package-lock\.json|LICENSE|THIRD_PARTY\.md)$")       # public package data and licence texts


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, encoding="utf-8", errors="replace").stdout


def scan_text(where: str, text: str) -> list[str]:
    found = []
    for no, line in enumerate(text.splitlines(), 1):
        if "private-ok" in line:
            continue
        found += [f"{where}:{no}: {name}" for name, p in PATTERNS.items() if p.search(line)]
    return found


def scan_files() -> list[str]:
    found = []
    for name in git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0"):
        path = ROOT / name
        if not name or not path.is_file():
            continue
        if FILES.search(name):
            found.append(f"{name}: this kind of file must not be published")
        elif not SKIP.search(name):
            found += scan_text(name, path.read_text(encoding="utf-8", errors="replace"))
    return found


def scan_commits(span: str) -> list[str]:
    found = []
    for sha in git("rev-list", span).split():
        short = sha[:9]
        found += [f"commit {short} (message): {f.split(': ', 1)[1]}" for f in scan_text("m", git("show", "-s", "--format=%B", sha))]
        for mail in set(git("show", "-s", "--format=%ae%n%ce", sha).split()):
            if not mail.endswith(("@users.noreply.github.com", "@github.com")):
                found.append(f"commit {short}: the author or committer has a real e-mail address")
        name = ""
        for line in git("show", "--format=", "--unified=0", "--no-renames", "-m", "--first-parent", sha).splitlines():
            if line.startswith("+++ "):
                name = line[6:] if line.startswith("+++ b/") else ""
                if name and FILES.search(name):
                    found.append(f"commit {short} {name}: this kind of file must not be published")
            elif line.startswith("+") and name and not SKIP.search(name):
                found += [f"commit {short} {name}: {f.split(': ', 1)[1]}" for f in scan_text("l", line[1:])]
        for binary in re.findall(r"^Binary files .* and b/(.+) differ$", git("show", "--format=", "--no-renames", sha), re.M):
            if FILES.search(binary):
                found.append(f"commit {short} {binary}: this kind of file must not be published")
    return found


def main(argv: list[str]) -> int:
    found = scan_files() + [f for span in argv for f in scan_commits(span)]
    for f in dict.fromkeys(found):
        print(f, file=sys.stderr)
    print(f"private data check: {len(set(found))} finding(s)" if found else "private data check: clean")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
