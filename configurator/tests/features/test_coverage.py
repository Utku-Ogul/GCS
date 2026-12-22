"""Every case written by the independent agents must have a test named after it."""
import re
from pathlib import Path

import yaml

HERE = Path(__file__).parent
MERGED = {"replay_empty_file": "replay_unusable_file", "replay_non_tlog_file": "replay_unusable_file"}


def test_every_case_has_a_test():
    names = set(re.findall(r"^def test_(\w+)", "\n".join(p.read_text(encoding="utf-8") for p in HERE.glob("test_*.py")), re.M))
    missing = []
    for f in HERE.glob("*.yaml"):
        for c in yaml.safe_load(f.read_text(encoding="utf-8"))["cases"]:
            if c["area"] == "quadplane":          # one parametrised test: test_quadplane_case[<id>]
                continue
            if MERGED.get(c["id"], c["id"]) not in names:
                missing.append(c["id"])
    assert not missing
