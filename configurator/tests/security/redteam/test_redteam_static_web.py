"""RT-04 (missing SRI on CDN scripts) and RT-05 (unescaped gcs-plan XSS sink).

Static source checks asserting the SECURE state; they FAIL today.
"""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[3] / "web"


def test_rt04_cdn_scripts_have_subresource_integrity():
    """RT-04: every third-party CDN <script>/<link> must carry an integrity= hash."""
    fly = (WEB / "fly.html").read_text(encoding="utf-8")
    cdn_tags = re.findall(r"<(?:script|link)[^>]*(?:unpkg\.com|cdn\.jsdelivr\.net)[^>]*>", fly)
    assert cdn_tags, "expected CDN tags in fly.html"
    missing = [t for t in cdn_tags if "integrity=" not in t]
    assert not missing, f"CDN resources without SRI: {missing}"

    panels = (WEB / "panels.js").read_text(encoding="utf-8")
    if "cdn.jsdelivr.net" in panels and "hls" in panels:
        assert "integrity" in panels, "runtime-injected hls.js script lacks SRI integrity"


def test_rt05_plan_waypoint_fields_are_escaped():
    """RT-05: gcs-plan values (alt, p1..p4) are inserted into HTML attributes; they
    must not be interpolated raw, or a poisoned localStorage plan yields DOM XSS."""
    plan = (WEB / "plan.js").read_text(encoding="utf-8")
    unsafe = ['value="${it.alt}"', 'value="${it[k] ?? 0}"', 'value="${s.alt}"']
    found = [p for p in unsafe if p in plan]
    assert not found, f"unescaped waypoint fields rendered into attributes: {found}"
