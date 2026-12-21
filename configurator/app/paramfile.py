"""Mission Planner / MAVProxy compatible .param file (NAME,VALUE)."""
from __future__ import annotations


def fmt(value: float) -> str:
    v = float(value)
    return str(int(v)) if v.is_integer() else f"{v:.6g}"


def dumps(params: dict[str, float], header: str | None = None) -> str:
    lines = [f"# {line}" for line in (header or "").splitlines() if line]
    lines += [f"{name},{fmt(value)}" for name, value in sorted(params.items())]
    return "\n".join(lines) + "\n"


def loads(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.replace("\t", ",").replace(" ", ",").split(",")
        parts = [p for p in parts if p]
        if len(parts) >= 2:
            out[parts[0]] = float(parts[1])
    return out
