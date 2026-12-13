# Attack catalog format (YAML)

Attacks against a web-based drone ground control station: a local HTTP server (JSON API + browser UI) that talks
MAVLink (UDP/serial) to an ArduPilot vehicle and can write parameters, upload missions, arm and fly.

```yaml
attacks:
  - id: csrf_simple_post_arm                    # unique lowercase_underscore
    title: "Cross-site form POST arms the vehicle"
    category: web_api | browser | mavlink_link | host_os | supply_chain | dos | logic_abuse
    severity: catastrophic | hazardous | major | minor
    attacker: "malicious web page visited by the operator" # position/capability of the attacker
    preconditions: ["GCS server listening on localhost", "operator browser open"]
    technique: "Plain HTML form or fetch(mode:no-cors) with text/plain body to a state-changing endpoint"
    steps:                                      # generic, product-neutral; reference HTTP/MAVLink concepts
      - "Host page with <form method=POST action=http://127.0.0.1:PORT/api/...>"
    expected_defense: "Require a custom header / JSON content type / Origin check; reject"
    test_idea: "Concrete black-box test: send X, expect HTTP 403 and no MAVLink COMMAND_LONG emitted"
    references: ["https://owasp.org/...", "CVE-YYYY-NNNN", "https://..."]
    notes: ""
```
Rules: cover real-world classes with references (CVE entries for QGroundControl / Mission Planner / MAVLink /
MAVProxy / pymavlink / FastAPI-Starlette / uvicorn when they exist; OWASP; academic MAVLink attack papers).
Only describe attacks for defensive testing of one's own system.
