# Input-only engineering skills

These four built-in skills run on supplied text. They use Python's standard library, call no provider, do not read or write files, do not execute submitted programs, and never contact a server. A successfully parsed file or a result with no pattern matches is not a security or release certification.

| ID | Result |
| --- | --- |
| `software_testing` | Python syntax using AST parsing or strict JSON syntax. Derives a test matrix for validation, acceptance, boundaries, regression and relevant branches/dependencies. No actual program tests are executed. |
| `defensive_cybersecurity` | Redacted detection of common credential shapes and risky configuration. Reports categories, first line numbers, counts and remediation. No secret values, active scanning, or exploit reproduction. |
| `devops_readiness` | Static review of Dockerfiles and supplied deployment text: root user, missing directives to verify, privileged containers, Docker socket references, host networking and visibly open port binds. Does not validate an actual image, manifest, network or target. |
| `server_triage` | Read-only classification of supplied log symptoms such as storage exhaustion, memory pressure, permission problems, database contention, TLS and upstream connectivity. Does not run shell commands, connect to machines or change services. |

## Module contract

`run(skill_id, {"input": "...", "format": "auto", "context": "..."})` returns `skill`, detected `format`, `mode=static_input_only`, `checks` and `next_steps`. The tester also returns `matrix` with `area`, `scenario` and `expected`. Each check has `id`, `status`, `severity`, `message`, and may have `line` and `count`. Input is limited to 48,000 characters and 850 lines. Optional context is bounded to 4,000 characters and influences only the software tester's matrix. Accepted format choices are `auto`, `python`, `json`, `dockerfile`, `yaml`, `log`, and `text`. Select a format explicitly if detection is uncertain. Only Python and JSON get actual syntax parsing; Docker and YAML inspections are pattern-based.

Use authorized, redacted samples only. Even though the skill never echoes input in its result, runtime request logs, observability or downstream components may have their own retention. Review privileged/cloud configuration and operational security independently before deployment.

Tests: `python -m unittest discover -s tests -p test_skill_engineering.py -v`.
