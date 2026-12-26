"""The workflow. Plain code decides every step; the agents only do the work inside a step."""
from __future__ import annotations

import json
import secrets
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import verifiers
from adapters.base import AgentError
from verifiers import source_check

from . import actions, brains as brains_module, jobs, playbook, schemas
from .agents import Agents, fresh_home
from .audit import Audit
from .config import PICKED_ROLES, Config, ConfigError
from .gateway import Gateway, GatewayError
from .identity import SignIn, SignInError, User
from .permissions import Permissions, PermissionToolDown
from .sandbox import Sandbox, SandboxError


@dataclass
class Outcome:
    """status: verified | unchecked | unverified | failed | no_evidence | refused | blocked | stopped"""
    run_id: str
    folder: Path
    status: str = "stopped"
    workflow: str = ""
    risk: str = ""
    required: list[str] = field(default_factory=list)    # the checks fixed before planning
    message: str = ""                       # why it ended this way
    answer: dict | None = None
    patch: str = ""
    attempts: int = 0
    passed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    findings: list = field(default_factory=list)
    history: list = field(default_factory=list)     # findings that were fixed along the way
    refusals: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    not_done: list[str] = field(default_factory=list)    # actions that were held back or refused
    notices: list[str] = field(default_factory=list)
    agents: dict[str, str] = field(default_factory=dict)
    brains: list[str] = field(default_factory=list)


@dataclass
class Done:
    """What one subtask gave back."""
    subtask: dict
    data: dict
    patch: str
    folder: Path | None = None      # the work copy it was made in
    writer: tuple = ()              # (agent, model)


class End(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def choose_workflow(config: Config, prompt: str, has_repo: bool, asked: str | None = None) -> dict:
    """Most matching keywords wins. On a tie, a repository points to work on code, then `priority` decides."""
    if asked:
        if asked not in config.workflows:
            raise ConfigError(f"There is no workflow named {asked}. Known: {', '.join(config.workflows)}")
        return config.workflows[asked]
    best, best_score = None, (-1, False, 0)
    for flow in config.workflows.values():
        rule = flow.get("match")
        hits = 0 if rule == "always" else sum(brains_module.mentions(prompt, str(k)) for k in (rule or {}).get("keywords", []))
        if hits == 0 and rule != "always":
            continue
        score = (hits, bool(flow.get("needs_repo")) and has_repo, int(flow.get("priority", 0)))
        if score > best_score:
            best, best_score = flow, score
    if best is None:
        raise ConfigError("No workflow fits this request, and none has `match: always`.")
    return best


class Run:
    def __init__(self, config: Config, prompt: str, *, repo: Path | None = None, brains: list[str] | None = None,
                 workflow: str | None = None, token: str | None = None, say: Callable[[str], None] = lambda text: None):
        self.config, self.prompt, self.repo = config, prompt.strip(), repo
        self.asked_brains, self.asked_workflow, self.token, self.say = brains, workflow, token, say
        run_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        self.folder = config.runs / run_id
        self.folder.mkdir(parents=True)
        self.out = Outcome(run_id, self.folder)
        self.audit = Audit(self.folder / "audit.jsonl")
        self.permissions = Permissions(config)
        self.agents = Agents(config, self.audit)
        self.user = User("local")
        self.brains: list[brains_module.Loaded] = []
        self.sandbox: Sandbox | None = None
        self.gateway: Gateway | None = None
        self.flow: dict = {}
        self.checks: list[str] = []
        self.tries = 1                       # one limit for the whole run, shared by the check before the merge and verification
        self.limit = 1
        self.writers: dict[str, tuple] = {}  # which AI wrote the answer and the change, so another one can judge them
        self.counter = 0
        self.lock = threading.Lock()

    # ---- the whole run
    def start(self) -> Outcome:
        try:
            self._run()
        except End as end:
            self.out.status, self.out.message = end.status, str(end)
        except PermissionToolDown as err:
            self.out.status = "stopped"
            self.out.message = f"The permission tool is set up but does not work, so nothing was let through. {err}"
        except (ConfigError, GatewayError, SandboxError) as err:
            self.out.status, self.out.message = "stopped", str(err)
        except AgentError as err:
            self.out.status, self.out.message = "stopped", f"No agent could finish a step. {err}"
        finally:
            self._collect_refusals()
            self.out.agents = dict(self.agents.used)
            if self.sandbox:
                self.out.notices += [n for n in dict.fromkeys(self.sandbox.notices) if n not in self.out.notices]
                self.sandbox.close()
        self._remember()
        self.audit.write("end", status=self.out.status, message=self.out.message, passed=self.out.passed, skipped=self.out.skipped)
        from .report import save
        save(self.out, self.prompt)
        return self.out

    def _run(self) -> None:
        if not self.prompt:
            raise ConfigError("The request is empty.")
        # Who is asking
        try:
            self.user = SignIn(self.config).user(self.token)
        except SignInError as err:
            raise End("refused", str(err)) from err
        self.audit.write("request", user=self.user.id, prompt=self.prompt)

        # Layer 1: may this person ask for this
        self.flow = choose_workflow(self.config, self.prompt, self.repo is not None, self.asked_workflow)
        self.out.workflow = self.flow["name"]
        decision = self.permissions.may_run(self.user, self.flow["name"], self.prompt)
        self.audit.write("policy", layer="prompt", workflow=self.flow["name"], allowed=decision.allow, reason=decision.reason)
        if not decision.allow:
            raise End("refused", explain(decision.reason, decision.missing, f"the {self.flow['name']} workflow"))
        self.out.risk, self.checks = verifiers.fixed_checks(self.flow, self.prompt)
        self.out.required, self.limit = list(self.checks), int(self.flow.get("max_attempts", 3))
        self.audit.write("checks_fixed", workflow=self.flow["name"], risk=self.out.risk, checks=self.checks)
        self.say(f"Workflow: {self.flow['name']}, risk: {self.out.risk}, checks: {', '.join(self.checks) or 'none'}")
        if not self.permissions.on:
            self.audit.write("skipped", layer="permissions", reason="no permission tool is plugged in")

        self.sandbox = Sandbox(self.repo, self.folder / "work")
        if self.repo is None and self.flow.get("needs_repo"):
            self.out.notices.append("No repository was given, so the agents started from an empty project.")
        self._load_brains()
        if "pstack" in (self.flow.get("orchestrator_skills") or []) or set(self.flow["agents"]) & {"coder", "test_writer"}:
            jobs.pstack_ready(self.config)

        has_notes = any(b.notes for b in self.brains)
        if self.config.servers or has_notes:
            self.say("Starting the MCP gateway" + (f": {', '.join(self.config.servers)}" if self.config.servers else " for the brains"))
            self.gateway = Gateway(self.config, self.permissions, self.audit)
        with self.gateway or nullcontext():
            self._work()

    def _load_brains(self) -> None:
        for name in brains_module.pick(self.config, self.prompt, self.sandbox.files(), self.asked_brains):
            decision = self.permissions.may_use_brain(self.user, self.config.brains[name])
            self.audit.write("policy", layer="brain", brain=name, allowed=decision.allow, reason=decision.reason)
            if not decision.allow:
                self.out.notices.append(explain(decision.reason, decision.missing, f"the brain {name}") + " It was left out.")
                continue
            loaded = brains_module.load(self.config, name, self.user.id, self.folder / "brains")
            self.brains.append(loaded)
            self.out.notices += loaded.notices
        self.out.brains = [b.name for b in self.brains]
        if self.brains:
            self.audit.write("brains", loaded={b.name: {"notes": len(b.notes), "skills": [s.name for s in b.skills]} for b in self.brains})
            self.say("Brains: " + ", ".join(self.out.brains))

    # ---- agents
    def _next_id(self, name: str) -> str:
        with self.lock:
            self.counter += 1
            return f"{self.counter:02d}-{name}"

    def ask(self, role: str, task: str, *, patches: list[str] = (), area: str | None = None, schema: dict = schemas.RESULT,
            extra: dict | None = None, can_write: bool | None = None, name: str | None = None, check=lambda data: None, avoid: set = frozenset()) -> Done:
        job_id = self._next_id(name or role)
        brains = brains_module.for_area(self.brains, area)
        notes = [n for b in brains for n in b.notes]
        brief, used = brains_module.brief(brains, f"{task}\n{self.prompt}")
        poteto = self.flow.get("agent_mode") == "poteto-mode" or role in ("coder", "test_writer")
        may_write = role in ("coder", "test_writer") if can_write is None else can_write
        self.audit.write("job", job=job_id, role=role, task=task, area=area, notes=used, poteto_mode=poteto)

        def make(feedback: str):
            folder = self.sandbox.copy(job_id, *patches)
            token, tools = self.gateway.grant(self.user, role, self.out.run_id, job_id, notes) if self.gateway else ("", [])
            text = jobs.build(role, task, self.prompt, folder=folder, brains=brains, brief=brief, poteto=poteto, schema=schema,
                              tools=tools, extra={**(extra or {}), "Correction": feedback})
            job = jobs.Job(job_id, role, text, schema, folder, fresh_home(self.folder / "homes" / job_id), may_write, tools,
                           self.gateway.url if tools else "", token, timeout=int(self.config.section("agents").get("timeout_seconds", 1200)))
            return job, (lambda: self.gateway.revoke(token)) if self.gateway else (lambda: None)

        data, job = self.agents.ask(role=role, job_id=job_id, schema=schema, make=make, check=check, avoid=avoid)
        if self.gateway and self.gateway.stopped_by:
            raise self.gateway.stopped_by
        patch = self.sandbox.changes(job.folder) if may_write else ""
        if patch:
            (self.folder / "patches").mkdir(exist_ok=True)
            (self.folder / "patches" / f"{job_id}.patch").write_text(patch, encoding="utf-8", errors="surrogateescape", newline="")
        with self.lock:
            if role != "reviewer" and schema is schemas.RESULT:
                self.writers["answer"] = self.agents.models[role]
            if patch:
                self.writers[f"change by {role}"] = self.agents.models[role]
        return Done({"id": job_id, "role": role, "task": task}, data, patch, job.folder, self.agents.models[role])

    def has_sources(self) -> bool:
        """Is there anything an agent could have looked a fact up in?"""
        return bool(self.config.servers) or any(b.notes for b in self.brains) or self.repo is not None

    # ---- steps
    def _work(self) -> None:
        subtasks = self._plan()
        results = self._fan_out(subtasks)
        results += self._extra_round(results)
        patch = self._merge([r.patch for r in results if r.patch])
        answer = self._combine(results, patch)
        self._verify(answer, patch)

    def _working_roles(self) -> list[str]:
        return [r for r in self.flow["agents"] if r not in PICKED_ROLES]

    def _plan(self) -> list[dict]:
        roles, limit = self._working_roles(), self.config.limit("max_subtasks", 12)
        areas = [b.name for b in self.brains if not b.always]
        self.say("Planning")

        def check(plan: dict) -> str | None:
            return None if plan["status"] != "done" else plan_problem(plan["subtasks"], roles, limit)

        done = self.ask("planner", self.prompt, schema=schemas.PLAN, check=check, extra={
            "Roles you may use": "\n".join(f"- {r}: {jobs.ROLE_TEXT.get(r, r)}" for r in roles),
            "Areas": ", ".join(areas) or "none, use null", "Limit": f"At most {limit} subtasks."})
        if done.data["status"] != "done":
            raise End("blocked" if done.data["status"] == "blocked" else "stopped",
                      done.data["blocked_by"] or done.data["summary"] or "The planner could not make a plan.")
        for item in done.data["subtasks"]:
            if item["area"] not in areas:
                item["area"] = None
        planned = in_order(done.data["subtasks"])
        subtasks = keep_together(planned)
        if len(subtasks) < len(planned):
            self.say(f"{len(planned)} steps became {len(subtasks)} subtask(s), because some steps build on each other")
        self.audit.write("plan", subtasks=subtasks)
        self.say("Plan: " + "; ".join(f"{s['id']} ({s['role']})" for s in subtasks))
        return subtasks

    def _fan_out(self, subtasks: list[dict], before: str = "") -> list[Done]:
        """Runs everything that can run at once, at once. Results come back in the order of the plan."""
        finished: dict[str, Done] = {}
        waiting = {s["id"]: s for s in subtasks}
        running = {}
        with ThreadPoolExecutor(self.config.limit("max_parallel", 4)) as pool:
            try:
                while waiting or running:
                    for key in [k for k, s in waiting.items() if set(s["depends_on"]) <= set(finished)]:
                        task = waiting.pop(key)
                        needed = [finished[k] for k in needed_by(task, {s["id"]: s for s in subtasks})]
                        self.say(f"{task['role']}: {task['task'][:90]}")
                        running[pool.submit(self._subtask, task, needed, before)] = key
                    ready, _ = wait(running, return_when=FIRST_COMPLETED)
                    for future in ready:
                        finished[running.pop(future)] = future.result()
            except BaseException:
                for future in running:
                    future.cancel()
                raise
        return [finished[s["id"]] for s in subtasks]

    def _subtask(self, task: dict, needed: list[Done], before: str) -> Done:
        start = self._merge([before, *[n.patch for n in needed]])
        first_try = self.tries
        earlier = [{"id": n.subtask["id"], **{k: n.data[k] for k in ("summary", "claims", "figures", "issues")}} for n in needed]
        build_on = {"Results you can build on": json.dumps(earlier, ensure_ascii=False) if earlier else ""}
        try:
            done = self.ask(task["role"], task["task"], patches=[start], area=task["area"], name=task["id"], extra=build_on)
            done = self._before_merge(task, done, start, build_on, first_try)
        except (AgentError, End) as err:
            if not task["optional"]:
                raise
            self.out.notices.append(f"An optional part was left out: {task['task'][:120]} ({err})")
            return Done(task, empty("error", str(err)), "")
        return Done(task, done.data, done.patch, done.folder, done.writer)

    def _before_merge(self, task: dict, done: Done, start: str, build_on: dict, first_try: int) -> Done:
        """Each agent's own output is compared with the records it cites. Only an output that passes reaches the merge."""
        last, corrections = None, 0
        while True:
            self._must_be_done(done, f"The {task['role'].replace('_', ' ')} could not finish \"{task['task'][:120]}\": ")
            findings, _ = source_check.compare(self, done.folder, done.data, bool(done.patch), fix_role=task["role"])
            self.audit.write("before_merge", job=done.subtask["id"], subtask=task["id"], passed=not findings, findings=[f.as_dict() for f in findings])
            if not findings:
                return done
            self._stop_without_evidence(findings)
            corrections += 1
            last = self._may_correct(findings, last, first_try + corrections)
            self.out.history += [f"Before the merge, {f.short()}" for f in findings]
            self.say(f"{task['role']} corrects {len(findings)} finding(s) before the merge")
            again = self.ask(task["role"], task["task"], patches=[start, done.patch], area=task["area"], name=f"{task['id']}-again", extra={
                **build_on, "Findings": "Your result did not pass the comparison with its sources. Correct these points, and return the complete result.\n\n"
                                        + "\n".join(f"- {f.short()}" for f in findings),
                "The result to correct": json.dumps(done.data, ensure_ascii=False)})
            again.patch = self._on_top(start, done.patch, again.patch)
            done = again

    # ---- the rules for another try
    @staticmethod
    def _must_be_done(done: Done, prefix: str = "") -> None:
        status = done.data["status"]
        if status != "done":
            why = done.data["blocked_by"] or done.data["summary"]
            raise End(status if status in ("blocked", "no_evidence") else "failed", f"{prefix}{why}")

    def _stop_without_evidence(self, findings: list) -> None:
        """Another try cannot find a record that is not there, so the remaining tries are not used."""
        missing = [f for f in findings if f.missing]
        if missing:
            self.out.findings = missing
            raise End("no_evidence", "Missing: " + " ".join(f.problem for f in missing[:5]))

    def _may_correct(self, findings: list, last: set | None, next_try: int) -> set:
        """Another try needs a finding that says what failed, a different one than last time, and a try that is left."""
        now = {f.key() for f in findings}
        if now == last or next_try > self.limit:
            self.out.findings = findings
            raise End("failed", "The same problems came back after a correction, so the run stopped." if now == last
                      else f"The result still has problems after {self.limit} tries.")
        with self.lock:
            self.tries = max(self.tries, next_try)       # corrections that agents make side by side count once
            self.out.attempts = self.tries
        return now

    def _on_top(self, start: str, first: str, then: str) -> str:
        """One patch on top of `start` for two changes made one after the other."""
        if not first or not then:
            return first or then
        copy = self.sandbox.copy(self._next_id("again"), start)
        self.sandbox.apply(copy, first)
        self.sandbox.apply(copy, then)
        return self.sandbox.changes(copy)

    def _extra_round(self, results: list[Done]) -> list[Done]:
        """Work the agents asked for instead of starting helpers themselves. One round, so it always ends."""
        roles, seen, extra = self._working_roles(), set(), []
        for result in results:
            for wanted in result.data["subtasks_wanted"]:
                key = (wanted["role"], wanted["task"].strip().lower())
                if wanted["role"] in roles and key not in seen:
                    seen.add(key)
                    extra.append({"id": f"extra-{len(extra) + 1}", "role": wanted["role"], "task": wanted["task"],
                                  "area": result.subtask["area"], "depends_on": [], "optional": True})
        extra = extra[:max(self.config.limit("max_subtasks", 12) - len(results), 0)]
        if not extra:
            return []
        self.audit.write("extra_round", subtasks=extra)
        return self._fan_out(extra, self._merge([r.patch for r in results if r.patch]))

    def _merge(self, patches: list[str]) -> str:
        """Put parallel changes together. Git does it when they do not overlap, the Integrator when they do."""
        patches = [p for p in patches if p.strip()]
        if len(patches) < 2:
            return patches[0] if patches else ""
        merged = patches[0]
        for patch in patches[1:]:
            copy = self.sandbox.copy(self._next_id("merge"), merged)
            try:
                self.sandbox.apply(copy, patch)
                merged = self.sandbox.changes(copy, self.sandbox.start)
            except SandboxError:
                self.say("Two changes overlap. The Integrator combines them.")
                done = self.ask("integrator", "Two agents changed the same lines. Your work copy has the first change. "
                                              "Edit the files so that they also do what the second change does.",
                                patches=[merged], can_write=True, name="conflict", extra={"The second change": f"```diff\n{patch[:100_000]}\n```"})
                if done.data["status"] != "done" or not done.patch:
                    raise End("failed", f"Two changes overlap and could not be combined: {done.data['summary']}") from None
                merged = self._stack(merged, done.patch)
        return merged

    def _stack(self, first: str, then: str) -> str:
        """One patch for two changes made one after the other."""
        copy = self.sandbox.copy(self._next_id("stack"), first, then)
        return self.sandbox.changes(copy, self.sandbox.start)

    def _combine(self, results: list[Done], patch: str) -> dict:
        useful = [r for r in results if r.data["status"] == "done"]
        if not useful:
            raise End("failed", "No part of the plan gave a result.")
        if len(useful) == 1:
            self.writers["answer"] = useful[0].writer
            return useful[0].data
        self.say("Combining the results")
        done = self.ask("integrator", "Combine these results into one answer.", patches=[patch], can_write=False, extra={
            "Results": json.dumps([{"task": r.subtask["task"], "role": r.subtask["role"], **r.data} for r in useful], ensure_ascii=False),
            "Files that changed": "\n".join(changed(patch))})
        self._must_be_done(done)
        return done.data

    # ---- verification and the retry loop
    def _verify(self, answer: dict, patch: str) -> None:
        last = None
        while True:
            self.out.attempts, self.out.answer, self.out.patch = self.tries, answer, patch
            self.say(f"Verification, try {self.tries} of {self.limit}")
            report = verifiers.Report()
            copy = self.sandbox.copy(self._next_id("check"), patch)
            verifiers.run_all(self, report, copy, answer, patch)
            if not report.findings and not report.broken:         # the checks in code come first, then the judgement of another AI
                self._review(report, answer, patch)
            report.not_run = list(dict.fromkeys(report.not_run))
            self.out.passed, self.out.skipped, self.out.findings = report.passed, report.skipped, report.findings
            self.audit.write("verification", attempt=self.tries, passed=report.passed, skipped=report.skipped, not_run=report.not_run, broken=report.broken,
                             findings=[f.as_dict() for f in report.findings])
            if not report.findings:
                if report.broken:
                    raise End("unverified", "Some checks did not work, so this result is not verified: " + "; ".join(report.broken))
                if report.not_run or not report.tools:
                    why = f"Did not run: {', '.join(report.not_run)}." if report.not_run else "Nothing plugged in can check this kind of result."
                    if self.config.section("verification").get("when_a_check_did_not_run", "fail") == "fail":
                        raise End("failed", f"{why} A result without its checks does not pass. See: python run.py doctor")
                    self.out.status, self.out.message = "unchecked", why
                else:
                    self.out.status = "verified"
                actions.after_verified(self)
                return
            self.say("Findings: " + "; ".join(f.short() for f in report.findings[:5]))
            self._stop_without_evidence(report.findings)
            last = self._may_correct(report.findings, last, self.tries + 1)
            self.out.history += [f.short() for f in report.findings]
            answer, patch = self._fix(report.findings, answer, patch)

    def _fix(self, findings: list, answer: dict, patch: str) -> tuple[dict, str]:
        """Findings go back to the role that can fix them."""
        roles = {}
        for finding in findings:
            role = finding.fix_role
            if role not in self.flow["agents"] and role != "integrator":
                role = "coder" if patch and "coder" in self.flow["agents"] else "integrator"
            roles.setdefault(role, []).append(finding)
        for role, items in roles.items():
            self.say(f"{role} corrects {len(items)} finding(s)")
            done = self.ask(role, "The result below did not pass verification. Correct it. Return the complete corrected result, not only what changed.",
                            patches=[patch], can_write=bool(patch) or role in ("coder", "test_writer"), name=f"fix-{role}",
                            extra={"Findings": "\n".join(f"- {f.short()}" for f in items),
                                   "The result to correct": json.dumps(answer, ensure_ascii=False)})
            self._must_be_done(done)
            answer = done.data
            if done.patch:
                patch = self._stack(patch, done.patch)
        return answer, patch

    def _review(self, report, answer: dict, patch: str) -> None:
        asked = [c for c in self.checks if c in verifiers.JUDGES]
        if not asked:
            return
        self.say("Review")
        writers = {self.writers["answer"], *(w for k, w in self.writers.items() if patch and k != "answer")}
        try:
            done = self.ask("reviewer", "Review this result against the user's request.", patches=[patch], avoid=writers, extra={
                "The result": json.dumps(answer, ensure_ascii=False),
                "What the cited sources say": self._cited(answer),
                "The change": f"```diff\n{patch[:100_000]}\n```" if patch else ""})
            if done.data["status"] != "done":
                raise AgentError(done.data["blocked_by"] or done.data["summary"])
        except (AgentError, ConfigError) as err:
            report.broken.append(f"review ({err})")
            return
        independent = self.agents.models["reviewer"] not in writers
        if "independent_review" in asked and not independent:
            report.skipped.append("independent_review: the Reviewer is the same AI that wrote the result. Plug in a second agent, or give the reviewer another model")
            report.not_run.append("independent_review")
        fix_role = "coder" if patch else next((r for r in ("analyst",) if r in self.flow["agents"]), "integrator")
        serious = [i for i in done.data["issues"] if i["severity"] == "high"]
        for issue in serious:
            report.findings.append(verifiers.Finding("review", issue["where"], f"{issue['problem']} {issue['suggestion']}".strip(), fix_role))
        minor = [f"The reviewer suggests: {i['problem']} ({i['where']})" for i in done.data["issues"] if i["severity"] != "high"]
        self.out.notices = [n for n in self.out.notices if not n.startswith("The reviewer suggests:")] + minor[:10]
        if not serious:
            report.passed.append("independent_review" if independent else "review by the same AI that wrote it")

    def _cited(self, answer: dict) -> str:
        """The records behind the answer, so the Reviewer judges the meaning against them and not from memory."""
        parts = []
        for citation in dict.fromkeys(i["source"] for i in [*answer["claims"], *answer["figures"]] if not i["source"].startswith("file:")):
            found = source_check.look_up(self, self.folder, citation, any_record=True)
            parts.append(f"{citation}\n{found.text[:4000]}")
        return "\n\n".join(parts)[:40_000]

    # ---- afterwards
    def _collect_refusals(self) -> None:
        for refusal in self.gateway.refusals if self.gateway else []:
            if refusal.reason in ("user_lacks_permission", "record_refused", "identity_not_verified"):
                self.out.refusals.append(explain(refusal.reason, refusal.missing, f"the tool {refusal.tool}"))
        self.out.refusals = list(dict.fromkeys(self.out.refusals))

    def _remember(self) -> None:
        """One pending playbook note in each area brain on the run, or in the common brain when no area matched. A person reviews it."""
        if self.out.status == "stopped" or not self.brains:
            return
        areas = [b.name for b in self.brains if not b.always] or [b.name for b in self.brains]
        entry = {"task": self.flow["name"], "outcome": self.out.status, "user": self.user.id, "attempts": self.out.attempts,
                 "run": self.out.run_id, "prompt": self.prompt, "folder": str(self.folder), "failed_first": [h.splitlines()[0] for h in self.out.history],
                 "summary": (self.out.answer or {}).get("summary") or self.out.message,
                 "open": [f.short() for f in self.out.findings] + self.out.refusals,
                 "sources": list(dict.fromkeys(i["source"] for k in ("claims", "figures") for i in (self.out.answer or {}).get(k, [])))}
        for name in areas:
            try:
                path = playbook.save(self.config, name, entry)
                if path:
                    self.audit.write("playbook", brain=name, file=path.name, review="pending")
                    self.out.notices.append(f"A playbook note waits for review in {name}: python run.py playbook approve {name} {path.stem} --by YOUR-NAME")
            except OSError as err:
                self.out.notices.append(f"The playbook of {name} could not be saved: {err}")


# ---- small helpers

def empty(status: str, summary: str) -> dict:
    return {"status": status, "summary": summary, "claims": [], "figures": [], "issues": [], "subtasks_wanted": [], "blocked_by": None}


def explain(reason: str, missing: str | None, what: str) -> str:
    texts = {
        "user_lacks_permission": f"You do not have permission for {what}." + (f" It needs {missing}." if missing else ""),
        "record_refused": f"Some data behind {what} is not available to you.",
        "identity_not_verified": f"You need to sign in to use {what}.",
        "blocked_content": "This request contains something your policy does not allow.",
    }
    return texts.get(reason, f"Your policy does not allow {what} ({reason}).")


def changed(patch: str) -> list[str]:
    return [line.split(" b/", 1)[-1] for line in patch.splitlines() if line.startswith("diff --git ")]


def plan_problem(subtasks: list[dict], roles: list[str], limit: int) -> str | None:
    ids = [s["id"] for s in subtasks]
    if not subtasks:
        return "The plan has no subtasks."
    if len(subtasks) > limit:
        return f"The plan has {len(subtasks)} subtasks. The limit is {limit}."
    if len(set(ids)) != len(ids):
        return "Two subtasks have the same id."
    for item in subtasks:
        if not item["id"] or len(item["id"]) > 40 or not all(c.isalnum() or c in "-_" for c in item["id"]):
            return f"The id {item['id']!r} may use letters, digits, - and _ only, and at most 40 of them."
        if item["role"] not in roles:
            return f"The role {item['role']} is not available. Use one of: {', '.join(roles)}."
        unknown = set(item["depends_on"]) - set(ids)
        if unknown:
            return f"{item['id']} depends on {', '.join(sorted(unknown))}, which is not in the plan."
    done: set[str] = set()
    while len(done) < len(ids):
        ready = {s["id"] for s in subtasks if s["id"] not in done and set(s["depends_on"]) <= done}
        if not ready:
            return "Some subtasks wait for each other in a circle."
        done |= ready
    return None


def keep_together(subtasks: list[dict]) -> list[dict]:
    """Parallel work only where the parts are separate. Takes and returns a plan in order.

    - A step that only continues the step before it, for the same role and area, stays with the same agent.
    - Two subtasks that change the same file or folder do not run side by side.
    """
    plan = [{**s, "depends_on": list(dict.fromkeys(s["depends_on"])), "steps": [s["task"]]} for s in subtasks]
    for number, later in enumerate(plan):
        for earlier in plan[:number]:
            linked = needed_by(later, {s["id"]: s for s in plan})
            if earlier["id"] not in linked and any(_overlap(a, b) for a in earlier.get("touches", []) for b in later.get("touches", [])):
                later["depends_on"].append(earlier["id"])
    again = True
    while again:
        again = False
        for later in plan:
            earlier = next((s for s in plan if later["depends_on"] == [s["id"]]), None)
            if (earlier and (earlier["role"], earlier["area"], earlier["optional"]) == (later["role"], later["area"], later["optional"])
                    and sum(earlier["id"] in s["depends_on"] for s in plan) == 1):
                earlier["steps"] += later["steps"]
                earlier["touches"] = [*earlier.get("touches", []), *later.get("touches", [])]
                for other in plan:
                    other["depends_on"] = [earlier["id"] if d == later["id"] else d for d in other["depends_on"]]
                plan.remove(later)
                again = True
                break
    for item in plan:
        steps = item.pop("steps")
        if len(steps) > 1:
            item["task"] = "Do these steps in order:\n" + "\n".join(f"{n}. {step}" for n, step in enumerate(steps, 1))
    return in_order(plan)


def _overlap(one: str, two: str) -> bool:
    a, b = (p.replace("\\", "/").strip("./ ").lower() for p in (one, two))
    return bool(a and b) and (a == b or a.startswith(b + "/") or b.startswith(a + "/"))


def in_order(subtasks: list[dict]) -> list[dict]:
    """Every subtask after the ones it depends on, so patches are put together in the right order."""
    ordered, left = [], list(subtasks)
    while left:
        for item in [s for s in left if set(s["depends_on"]) <= {o["id"] for o in ordered}]:
            ordered.append(item)
            left.remove(item)
    return ordered


def needed_by(task: dict, all_tasks: dict[str, dict]) -> list[str]:
    """Everything a subtask rests on, directly or not, in plan order."""
    found, todo = set(), list(task["depends_on"])
    while todo:
        key = todo.pop()
        if key not in found:
            found.add(key)
            todo += all_tasks[key]["depends_on"]
    return [key for key in all_tasks if key in found]
