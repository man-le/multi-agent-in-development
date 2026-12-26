# Recorded results

From a fresh copy of the packaged folder, on Linux with Python 3.13, on 25 December 2026. Only folder paths were shortened.

| File | Shows | Result |
| --- | --- | --- |
| `1-demo-minimal.txt` | The demo with nothing extra installed | 7 of 7 parts as expected |
| `2-demo-full.txt` | The demo with OPA, Semgrep and pytest | 8 of 8 parts as expected |
| `3-policy-tests.txt` | The permission rules in OPA | 12 of 12 pass |
| `4-agents-ten-cases.txt` | The real Codex, Claude Code, Copilot and OpenAI Agents SDK, answered by the practice model | 40 of 40 pass |
| `5-doctor.txt` | What `doctor` shows when all four agents are ready | |
| `6-four-agents-one-run.txt` | One request done by all four together. The first try has an SQL injection, Semgrep and the tests find it, and the Coder corrects it | verified, on try 2. The playbook note then waits for review |
| `7-tests.txt` | The automated tests. `test_reliability.py` has the tests for the nine rules in the README | 115 of 115 pass |

The practice model is a small local server with fixed rules (`tests/practice_model.py`). No real account or AI model was used.
