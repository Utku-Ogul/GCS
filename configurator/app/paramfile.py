"""Mission Planner / MAVProxy compatible .param file (NAME,VALUE)."""
from __future__ import annotations

import math
import struct


def _f32(v: float) -> bytes:
    return struct.pack("<f", v)


def fmt(value: float) -> str:
    """The shortest text that gives the same 32-bit float in the vehicle (6 digits are often enough, 9 always)."""
    v = float(value)
    if v.is_integer():
        return str(int(v))
    try:
        return next((t for n in range(6, 9) if _f32(float(t := f"{v:.{n}g}")) == _f32(v)), f"{v:.9g}")
    except OverflowError:             # larger than a 32-bit float
        return f"{v:.9g}"


def dumps(params: dict[str, float], header: str | None = None) -> str:
    lines = [f"# {line}" for line in (header or "").splitlines() if line]
    lines += [f"{name},{fmt(value)}" for name, value in sorted(params.items())]
    return "\n".join(lines) + "\n"


def loads(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for raw in text.removeprefix("\ufeff").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.replace("\t", ",").replace(" ", ",").split(",")
        parts = [p for p in parts if p]
        if len(parts) > 2:            # "14,4" with a decimal comma would be read as 14
            raise ValueError(f"Parameter line not understood: {line!r}")
        if len(parts) == 2:
            value = float(parts[1])
            if not math.isfinite(value):
                raise ValueError(f"Parameter value is not a number: {line!r}")
            out[parts[0]] = value
    return out
