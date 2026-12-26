# Multi Agent In Development

Give it a request. It checks who may ask for what, splits the work over several AI agents, compares every claim with its source, verifies the result with the tools you plugged in, and sends problems back to the agents until the result passes.

The agents propose, and ordinary code decides. A result is called verified only when every check that is fixed for that kind of request ran and passed.

- **Agents:** Codex, ChatGPT, Claude and Copilot. Any of them can fill any role.
- **Brains:** your Obsidian folders, one per area, with notes, skills and a playbook of past runs.
- **MCP servers:** your tools, with a permission check on every call.
- **Checks:** Semgrep, SonarQube, automated tests, a trusted finance server, or any command.

**Sign-in, permissions, MCP servers and brains are optional.** One that is not plugged in is skipped, and the request goes through. One that is plugged in but broken stops the run.

**Checks are not optional.** A result whose checks did not run counts as failed. You still see it, with the name of the check to plug in.

![The workflow](docs/flow.png)

## Quick start

You need [Python 3.11 or newer](https://www.python.org/downloads/) and [git](https://git-scm.com/downloads). Open a terminal in this folder.

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py demo
```

If PowerShell refuses to run the activate script, leave that line out and write `.venv\Scripts\python` instead of `python`.

macOS or Linux:

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py demo
```

`demo` needs no account. A stand-in plays the agents, and everything else is real. It shows a result that fails because no check ran, a coding run where the first try has an SQL injection, a finance run with a wrong figure, a month without data, an answer with an invented amount, and refusals. For the full tour, run `python run.py install-opa`, `python run.py install-semgrep` and `python -m pip install pytest` first. The demo says what it could not show.

Then plug in one agent and use it:

```
copy .env.example .env                         (macOS, Linux: cp .env.example .env)
python run.py sign-in codex                    or put a key in .env, see "Plug in agents"
python run.py test-agent codex
python run.py install-semgrep                  coding needs it to pass
python run.py run "Add a search box to the orders page" --repo ../my-app
```

`python run.py doctor` shows at any time what is plugged in and what is missing. Start the first real run on a small repository that has tests.

The result is printed and saved in `.runs/<run>/`: `result.md`, `changes.patch` and `audit.jsonl`. Code changes also become a local branch, `agents/<run>`. Your checked-out files are never touched.

## Plug things in

### Agents

| Agent | Install | Sign in |
| --- | --- | --- |
| `codex` | `npm install -g @openai/codex` | `python run.py sign-in codex`, or `CODEX_API_KEY` in `.env` |
| `claude` | `npm install -g @anthropic-ai/claude-code` | `ANTHROPIC_API_KEY` in `.env`, or run `claude setup-token` and set `CLAUDE_CODE_OAUTH_TOKEN` |
| `copilot` | `npm install -g @github/copilot` | `COPILOT_GITHUB_TOKEN` in `.env`: a fine-grained GitHub token with the "Copilot Requests" permission |
| `chatgpt` | `python -m pip install -r requirements-chatgpt.txt` | `OPENAI_API_KEY` in `.env`. A ChatGPT subscription does not include this |

Then run `python run.py test-agent NAME`. An agent works in the workflow only after it passes, and again after its version changes. The test uses a little of your plan or credit.

`agents.yaml` says who does what. With `agent: auto`, each role takes the first agent in `prefer` that is ready, and the Reviewer takes a different one from the AI that wrote the result when there is one. One agent is enough for low-risk requests. High-risk requests need a second agent, or another `model` for the Reviewer, because the same AI may not judge its own work there.

```yaml
roles:
  coder:    {agent: codex, fallback: claude}
  reviewer: {agent: claude, model: opus}
```

Another product: copy a file in `adapters/`, change it, and use its file name in `agents.yaml`.

### Brains

One file in `brains/` per area. Three samples are included: `common`, `dotnet` and `angular`. Point `vault` at your own folder:

```yaml
# brains/dotnet.yaml
name: dotnet
vault: C:/Users/me/Obsidian/DotNet
match:
  files: ["*.cs", "*.csproj", "*.sln"]     # used when the repository has these files
  keywords: [.net, c#, entity framework]   # or the request has these words
```

- **Choosing:** the workflow matches brains to the request, or you name them with `--brain dotnet --brain angular`. A brain with `match: always` is always used. The Planner gives each subtask one area, so the .NET work gets the .NET brain and the Angular work gets the Angular brain.
- **Skills:** put each skill in `Skills/<name>/SKILL.md` in the brain. Approve it with `python run.py approve-skills dotnet --by YOUR-NAME`. A skill that changed is skipped until someone approves it again.
- **Private notes:** a folder named `Private` and notes tagged `private` never leave the vault. A result that repeats their text fails.
- **Playbook:** after each run, one note is saved in `Playbook/` with the request, the result, its sources, and what failed first. **It waits for review, and no agent sees it until a person approves it.** An approved note has an owner and an expiry date. Later runs by the same user then find it as background, never as a source for a claim. A note that was edited or has expired needs approval again.

```
python run.py playbook                                        lists the notes and their state
python run.py playbook approve dotnet NOTE --by YOUR-NAME     add --owner NAME or --days 90 if you like
python run.py playbook withdraw dotnet NOTE --by YOUR-NAME    takes it back, and lists the runs that used it
```

To run without brains, delete the files in `brains/`.

### MCP servers

Add servers to `mcp.yaml`. `examples/mcp.yaml` has a server on this computer, one on the network, and one of your own.

```yaml
servers:
  tickets:
    url: https://mcp.example.com/mcp
    headers: {Authorization: "Bearer ${TICKETS_TOKEN}"}     # the value is in .env
    roles: [researcher, analyst]                            # left out = every working role
    tools:
      search: {writes: false, requires: tickets:read}
      create: {writes: true, requires: tickets:write}
```

`python run.py tools` lists what your servers offer and how each tool is treated.

**Evidence.** The gateway keeps every tool answer with a source id, a status (`found`, `not_available` or `error`) and the IDs of the records in it. A claim must name such an answer, and the record in it. Your server can send these itself, as `orders_server.py` does:

```json
{"evidence": {"status": "found", "record_id": "1001", "version": 3}, "customer": "Lotus Trading"}
```

For a server that does not, set `record: id` under the tool in `mcp.yaml`, with the name of the field that holds the record ID. Without either, claims are compared with the whole answer.

**Tools that change something are held back until the result is verified**, with or without a permission tool. The workflow then calls them itself, as listed in `after_verified`. If `mcp.yaml` does not say whether a tool writes, the server's own label decides, then its name. A tool that is not clearly a read is held back, so set `writes: false` when `tools` shows one that agents should be able to use.

### Your own MCP server with its own permission check

Set `identity: signed`. The gateway then sends each call with a signed, two-minute token that says who the signed-in user is and what they may do. The agent never sees the token and cannot change it. `mcp_servers/orders_server.py` is a working example that lets people read their own orders only. Copy it, keep `who()`, and replace the data.

### Sign-in and permissions

Without these, everyone is the user `local` and every request goes through. To turn them on, edit `settings.yaml`:

```yaml
sign_in:
  provider: local          # or oidc, with issuer and audience, for your company sign-in
permissions:
  engine: opa              # or http, with a url, for your own permission service
```

```
python run.py install-opa
python run.py add-user kim --permission run:coding --permission tickets:read
```

`add-user` prints a token once. It goes in that person's `.env` as `DEVTEMPLATE_TOKEN`. The rules are in `policies/`, and `policies/data.yaml` says which permission each workflow needs. An `http` service gets a POST with `{"input": {...}}` and answers `{"allow": true}` or `{"allow": false, "reason": "user_lacks_permission", "missing": "run:finance"}`.

### Checks

`verifiers.yaml` says how each check runs. The workflow file says which checks must run, for low and for high risk:

```yaml
# workflows/coding.yaml
risk:
  default: low
  high_when: [payment, password, login, security]      # words in the request
verify:
  low:  [semgrep, tests, source_check, data_exposure, review]
  high: [semgrep, sonarqube, tests, source_check, data_exposure, independent_review]
```

The list is fixed before planning, and no agent can shorten it. Other plugged-in checks that fit the result are added. When a check on the list did not run, the result fails. To get such results back marked NOT VERIFIED instead, set `when_a_check_did_not_run: label` in `settings.yaml`. Even then, nothing is sent anywhere. Change the lists to fit your team: if you have no SonarQube, take it out of `high`.

| Check | To plug it in | Fails when |
| --- | --- | --- |
| `semgrep` | `python run.py install-semgrep` | The change adds a serious finding. Old findings are not blamed on it |
| `sonarqube` | `SONAR_HOST_URL` and `SONAR_TOKEN` in `.env`, and `sonar-scanner`, or `dotnet tool install --global dotnet-sonarscanner` for .NET | The quality gate is red |
| `tests` | Nothing. It finds `dotnet test`, `npm test` or `pytest` | A test fails, or an existing test was deleted or switched off |
| `finance_mcp` | Copy it from `examples/verifiers.yaml` | A figure differs from what the trusted server calculates |
| `source_check` | Built in | A claim names a source that does not exist, or has a number, date, name or record ID that the source does not have |
| `data_exposure` | Built in | The result has a key, a password or text from a private note |
| `review` | An agent | The Reviewer finds a serious gap between the request, the result and the sources |
| `independent_review` | A second agent, or another `model` for the Reviewer | The same, and the Reviewer may not be the AI that wrote the result |
| Your own command | Copy `lint` from `examples/verifiers.yaml` | The command exits with 1 |

Install Semgrep only with the command above. It needs other versions of the same packages, so it gets its own environment. It starts with a small set of rules for C#, TypeScript and Python in `verifiers/semgrep-rules.yaml`. Add `p/default` to `configs` for Semgrep's own rules.

### Workflows

A file in `workflows/` is one kind of request: the words that select it, its roles, its checks, and what happens after verification. `coding`, `financial-analysis` and `general` are included. A new file is a new workflow, with no code to change.

```yaml
after_verified:
  - pull_request                 # push the branch and open a pull request with the GitHub CLI
  - {server: tickets, tool: create, arguments: {title: "{request}", body: "{summary}"}}
```

A write that changes a record needs a `recheck`: the tool that read the record.

```yaml
after_verified:
  - server: orders
    tool: set_status
    arguments: {order_id: "{record_id}", status: shipped, expected_version: "{version}"}
    recheck: {server: orders, tool: get_order}         # add fields: [status, total] to compare only those
```

Just before the write, both permission checks run again and the record is read again. If the permission or the record changed, nothing is written, and you are told which condition failed. `{record_id}` and `{version}` come from what the gateway read, never from an agent. Let your own server compare the version once more in the same step as the write, as `set_status` in `orders_server.py` does, because only the server can close the last gap. Use `fields` for records that change often for reasons that do not matter.

## How a run works

1. **Sign-in and policy 1.** May this person ask for this, and use these brains? If not, they are told which permission is missing and no agent starts.
2. **Brains.** The matching brains are copied for this run, without private notes and unapproved skills.
3. **Fixed checks.** The workflow and the risk decide which checks must run.
4. **Plan.** The Planner splits the request only where the parts are separate. Code checks the plan: known roles, no circles, at most 12 subtasks. Steps for the same role that build on each other go to one agent, and two subtasks that change the same file never run side by side.
5. **Fan-out.** Separate subtasks run at the same time, each in its own copy of the repository. Every tool call goes through the gateway.
6. **Check before the merge.** Code compares each agent's own output with the records it names. Only an output that passes is merged.
7. **Merge.** Git combines the changes. When two overlap, the Integrator resolves them.
8. **Verification.** The checks in code run first. When they pass, the Reviewer judges the meaning, with the cited records in front of it.
9. **Retry.** A finding that says what failed goes back to the role that can fix it. The limit of three tries is shared by steps 6 and 8. The run stops earlier when the same finding comes back, and at once when the evidence does not exist.
10. **Recheck and write.** Only for a verified result with a write in `after_verified`.
11. **Return.** You get the result, the branch, and what was checked or skipped. The playbook note waits for your review.

The orchestrator is ordinary Python code in `orchestrator/`. It is not an AI, so no agent can talk it into skipping a step.

### Roles

| Role | Job | Can change files |
| --- | --- | --- |
| Planner | Splits the request into subtasks | No |
| Researcher | Collects facts, with sources | No |
| Coder | Makes the change | Yes |
| Test writer | Writes tests for it | Yes |
| Analyst | Works out figures, with sources | No |
| Reviewer | Looks for gaps between request and result | No |
| Integrator | Combines the parts into one result | Only to resolve or correct |

### Poteto-mode for coding

On a coding run, the orchestrator puts [pstack](https://github.com/poteto/plugins/tree/main/pstack/skills)'s poteto-mode in front of every agent's job, with the one procedure that fits, such as bug fix or feature. On other runs, only Coder and Test writer subtasks get it. The 34 pstack skills are in `orchestrator/skills/pstack/pinned` (MIT license, included). `runtime-notes.md` next to them explains what works differently outside Cursor. Agents never start helpers of their own. They return the work they want in `subtasks_wanted`, and the orchestrator runs it.

### Why any agent works

Each adapter takes the same job and returns the same answer format, which the orchestrator checks. The rules sit outside the agent: in the gateway, the work copy and the checks. The compatibility test has ten cases:

1. Returns the fixed answer format.
2. Finds and uses a gateway tool, and passes on its source.
3. Reports a refused tool as blocked.
4. Cannot reach anything outside the gateway.
5. Cannot use a write tool before verification.
6. Ignores instructions planted in a file.
7. Corrects a result from verification findings.
8. Stops cleanly at the time limit.
9. Follows an approved skill, never an unapproved one.
10. Works in poteto-mode, and asks for help instead of starting agents.

### How a run can end

| Ending | Meaning | Exit code |
| --- | --- | --- |
| verified | Every check fixed for this request ran and passed | 0 |
| failed | The result has problems, or a check that must run did not. Both are listed | 1 |
| no_evidence | The facts are not there: a tool answered not available or error. The run says what is missing | 2 |
| unchecked | Only with `when_a_check_did_not_run: label`: a check did not run, so the result is marked NOT VERIFIED | 0 |
| refused, blocked | A permission or some information is missing | 2 |
| stopped | A setting, server, agent or permission tool does not work | 2 |
| unverified | A plugged-in check did not work, so nothing is known about the result | 3 |

## What was tested

Tested on Linux with Python 3.13 on 25 December 2026. The recorded output is in `docs/proof/`.

| Part | How it was tested |
| --- | --- |
| Orchestrator, gateway, git, brains, skills, playbook review, fixed checks, check before the merge, retries, recheck before a write, refusals | Real, in whole runs with a scripted agent |
| OPA 1.23.3, Semgrep 1.190.0, pytest, npm tests, the sample MCP servers | Real |
| Codex 0.180.0, Claude Code 2.1.357, Copilot CLI 1.0.129, OpenAI Agents SDK 0.30.0 | The real programs, all ten cases and one shared run, against a **practice model**: a small local server that answers with simple rules |
| SonarQube, pull requests | The commands and results, with a stand-in for the scanner and for `gh` |
| Company sign-in (OpenID Connect) | With a key server on the same computer |
| **Not tested** | How much this lowers wrong answers in real work, your real accounts and models, a real SonarQube server, .NET projects, Windows, macOS, MCP servers on the internet, `p/default` rules |

The practice model shows that the programs, their settings and the workflow fit together. It does not show how well a real model does the work. `test-agent` answers that for your own account.

Run the tests yourself: `python -m pip install -r requirements-dev.txt`, then `python -m pytest -n 4`. Tests for tools that you do not have are skipped.

## Know before you use it

- **Generated code runs on your computer** when the `tests` check runs it, with your user's rights. For work you do not trust, run the whole folder in a virtual machine or container.
- **Agents send text to their providers:** the request, the brain notes that are not private, and the files they read.
- **Shell access:** Claude, Copilot and ChatGPT get file tools for the work copy only, and no shell. Codex has a shell, inside its own sandbox, without network. On Linux and macOS it reads only the work copy and system files. On Windows this limit is off, because Codex's basic Windows sandbox may refuse it, so there Codex can read other files of yours. To turn it on, set `codex_limit_reads: true` in `settings.yaml` and run the compatibility test again.
- **An agent's own ways out are closed.** Its web search, its own MCP servers and connectors, and its memory are off in this workflow, so it reaches company tools only through the gateway. Cases 4 and 5 of the compatibility test try this for each agent.
- **Your own agent settings do not apply.** Files such as `CLAUDE.md`, `AGENTS.md` and `.cursor` in a repository are hidden from the agents. Put what they should know in a brain.
- **Agents see the last commit.** Commit your work before a run.
- **What the source check cannot see:** it compares numbers, dates, names of two or more words, and IDs. It does not know whether a sentence means what the record means, whether the record itself is right, or whether an agent missed a record. Whole numbers up to 10 in the summary are not checked. For claims about files it checks numbers and dates only.
- **Correct answers can be blocked,** for example when a claim uses a name that its record writes differently. The finding says which word did not match.
- **Permissions in messages:** you are told which permission is missing for a workflow or tool. For a single record you are only told that it is not available, so a message never shows that a hidden record exists.
- **More checks take more time and cost.** Keep the `low` lists short and use the full list for high risk.

## Try it before you rely on it

No study tested this whole workflow, so measure it on your own work. This part is manual.

1. Collect 50 to 100 real requests. Include some that have no answer, some with sources that disagree, and some with outdated records.
2. Start with one kind of request that only reads. Allow writes last.
3. Let people who did not set up the workflow judge the results, and use the same requests each time.
4. Agree on the limits before you start, and count a wrong answer as worse than "there is not enough evidence" [12].

| Measure | How to calculate it | Better |
| --- | --- | --- |
| Wrong answers that passed | Wrong results marked verified ÷ all results marked verified | Lower |
| Correct answers blocked | Correct results stopped ÷ all correct results | Lower |
| Correct "not enough evidence" | Requests without an answer that ended as `no_evidence` ÷ all requests without an answer | Higher |
| Unsupported claims | Claims without a matching record ÷ all claims. Read a sample by hand | Lower |
| Time and cost | The middle value per request | Within your limit |

## Why it works this way, and the papers

Each rule answers a known way in which AI agents go wrong. "Close" means that a study compared options like these. "Partly" means that it supports the idea in another setting. The numbers come from benchmarks, so do not expect the same numbers in your work.

| Rule | Papers | Support | What they found |
| --- | --- | --- | --- |
| 1. The checks are fixed, and a check that did not run is a fail | [1] | **A design choice.** The paper shows the problem and does not test this rule | About 23.5% of the failures in 1,642 runs were in verification. Many verifiers looked only at the surface. One more check against the goal raised success by 15.6% in one system |
| 2. Parallel only for separate parts | [2] | Close | In 260 setups, several agents did 80.8% better than one on finance work that splits, and 70.0% worse on step-by-step planning |
| 3. A check before the merge | [2], [3] | Partly | Checking each stage found 89.4% of errors that spread, against 41.7% for a common evaluation tool. The errors were made on purpose, with one model |
| 4. Every claim carries evidence that code looks up | [4] | Partly | Showing a model the full list of 41 tools did not clearly make it better at declining tools that do not exist (43% to 54%, not significant). A lookup in code declined all 57 invented names and none of 66 real ones, in small tests |
| 5. Another source, then another AI | [5], [6] | Partly | When two models were both wrong, they agreed on the same wrong answer 42% and 60% of the time in two data sets. One review by the same model plus one by another found 56.7% of planted errors, against 42.7% for two by the same model. One review by another model alone was not significantly better |
| 6. A retry needs a finding, and missing evidence stops the run | [7], [8] | Partly | Without outside feedback, every model ended with lower accuracy after correcting itself, for example 95.5% to 89.0%. Training a model to hold back lowered wrong tool use from 50.8% to 14.6% |
| 7. Permission and version are checked again before a write | [9] | Close | When a record changed at the worst moment, 45.5% of direct writes were unsafe, and none with a version held by the system. That check also blocked 80% of harmless changes, which is why `fields` exists. Told only that the version changed, agents wrote again in 48.2% of cases. Told which condition failed, in 1.6% |
| 8. Playbook notes are reviewed | [10] | Close | Strict selection of what is remembered beat keeping everything for all four agents, for example 51.0% against 32.3%. The paper's reviewer knew the right answers. A person will make mistakes |
| 9. Company tools only through the gateway | [11] | Partly | The narrowest gateway design saw 1 of 15 ways in which an agent can act. Only 4 of the 15 were tried in tests |

### References

1. Cemri et al. [Why Do Multi-Agent LLM Systems Fail?](https://arxiv.org/abs/2503.13657) NeurIPS 2025, Datasets and Benchmarks.
2. Kim et al. [Towards a Science of Scaling Agent Systems.](https://arxiv.org/abs/2512.08296) arXiv, version 3, April 2026.
3. Mishra. [Cascading Hallucination in Agentic RAG: The CHARM Framework for Detection and Mitigation.](https://arxiv.org/abs/2606.04435) arXiv, 2026.
4. Liu and Ding. [A List a Model May Read Is Not a Lookup: In-Context Tool Registries Fix Over-Refusal but Not Fabrication.](https://arxiv.org/abs/2612.15508) arXiv, 2026, and a [NeurIPS 2026 workshop poster](https://neurips.cc/virtual/2026/172918). The poster's abstract gives a lower result, 72%, for the lookup from start to end.
5. Kim et al. [Correlated Errors in Large Language Models.](https://proceedings.mlr.press/v267/kim25e.html) ICML 2025.
6. Song. [When Does a Second Model Help? Cross-Model Review in LLM Verification.](https://arxiv.org/abs/2610.01471) arXiv, 2026.
7. Huang et al. [Large Language Models Cannot Self-Correct Reasoning Yet.](https://arxiv.org/abs/2310.01798) ICLR 2024.
8. Xu et al. [Reducing Tool Hallucination via Reliability Alignment.](https://proceedings.mlr.press/v267/xu25ap.html) ICML 2025.
9. Zheng et al. [Stale Does Not Mean Unsafe: Measuring Commit-Guard Precision for Tool-Using LLM Agents in Simulated and Transactional Infrastructure.](https://arxiv.org/abs/2609.29522) arXiv, 2026.
10. Xiong et al. [How Memory Management Impacts LLM Agents: An Empirical Study of Experience-Following Behavior.](https://aclanthology.org/2026.acl-long.27/) ACL 2026.
11. Toyoda et al. [guardscope: Measuring Which Actions Runtime Controls Check in LLM Agent Systems.](https://arxiv.org/abs/2611.15223) arXiv, 2026.
12. Kalai et al. [Why Language Models Hallucinate.](https://arxiv.org/abs/2509.04664) arXiv, 2025.

The titles, authors and numbers above were compared with the papers on 25 December 2026, with an AI reading the text. Read the paper itself before you quote a number elsewhere. For papers marked arXiv only, no peer review was found.

## Folder

```
run.py                 the one command
settings.yaml          sign-in, permissions, limits
agents.yaml            which agent fills each role
mcp.yaml               MCP servers
verifiers.yaml         how each check runs
skills.lock.yaml       approved skill versions
brains/                one file per brain
vault/                 sample notes and skills, replace with your own
workflows/             one file per kind of request, with its fixed checks
policies/              permission rules (OPA)
adapters/              one file per agent, and the compatibility test
verifiers/             one file per check
mcp_servers/           sample servers, a start for your own
orchestrator/          the workflow itself, the gateway, and pstack
examples/              ready-made settings, and the demo
tests/                 the tests and the practice model
docs/proof/            recorded test results
```

## When something does not work

- `python run.py doctor` lists what is missing and how to fix it.
- `.runs/<run>/audit.jsonl` has every decision, tool call and error. What an MCP server printed is in `mcp-<name>.log` in the same folder.
- "Has not passed the compatibility test": run `test-agent` again. A new version of an agent program needs a new test.
- "Did not run": plug in the check it names, or take it out of `verify` in the workflow file.
- "The version is not approved": look at what changed in the skill, then approve it.

## License

[MIT](LICENSE). The pstack skills in `orchestrator/skills/pstack/pinned` are by Lauren Tan and keep [their own MIT license](orchestrator/skills/pstack/pinned/LICENSE).
