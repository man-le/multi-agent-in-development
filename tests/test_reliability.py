"""The nine rules against invented answers: fixed checks, separable work, a check before the merge, evidence, independent review,
retries, the recheck before a write, reviewed playbook notes, and the gateway as the only way to company tools."""
import datetime as dt
import json
import re
from pathlib import Path

import pytest
from conftest import call, task, write

from orchestrator import brains, evidence, playbook
from orchestrator.config import Config, ConfigError
from orchestrator.engine import keep_together
from verifiers import fixed_checks

GOOD = write("new.py", "x = 1\n")


@pytest.fixture
def records(world, tmp_path):
    """Two records behind an MCP server. Returns their file."""
    file = tmp_path / "records.json"
    file.write_text(json.dumps({"A-1": {"customer": "Lotus Trading", "total": 1250.0, "date": "2026-11-03", "status": "packed", "seen": 1, "version": 3},
                                "A-2": {"customer": "Mekong Foods", "total": 480.5, "date": "2026-11-09", "status": "open", "seen": 1, "version": 1}}))
    world.edit("mcp.yaml", lambda d: d.update(servers={"records": {
        "command": "python", "args": [str(Path(__file__).with_name("records_server.py"))], "env": {"RECORDS_FILE": str(file)},
        "tools": {"list_records": {"record": "id"}}}}))
    world.only_checks("source_check")
    world.plan = [task("look", "researcher")]
    return file


def read(id="A-1", text="Order A-1 is for Lotus Trading", then=lambda: None, suffix="", **answer):
    """An agent step: read a record, then make one claim about it."""
    def step(job):
        shown = call(job, "records_list_records" if id is None else "records_get_record", **({} if id is None else {"id": id}))[2]
        then()
        source = re.search(r"\[source: (.+?)\]", shown).group(1)
        return {"claims": [{"text": text, "source": source + suffix}], "summary": text, **answer}
    return step


def ask(world, prompt="Tell me about order A-1", **options):
    return world.run(prompt, repo=False, **options)


# ---- 1. the checks are fixed

def test_a_result_without_its_checks_is_a_fail(world):
    world.edit("settings.yaml", lambda d: d.pop("verification"))            # the default
    world.edit("verifiers.yaml", lambda d: d.update(checks={}))
    world.script["coder"] = [GOOD]
    out = world.run()
    assert out.status == "failed" and "semgrep" in out.message and "tests" in out.message and not out.actions


def test_the_label_setting_returns_it_as_not_verified(world):
    world.edit("verifiers.yaml", lambda d: d.update(checks={}))
    world.script["coder"] = [GOOD]
    out = world.run()
    assert out.status == "unchecked" and "NOT VERIFIED" in (out.folder / "result.md").read_text(encoding="utf-8")


def test_a_check_that_is_switched_off_does_not_count_as_passed(world):
    world.passing_check()
    world.edit("workflows/coding.yaml", lambda d: d.update(verify=["lint", "data_exposure", "review"]))
    world.edit("verifiers.yaml", lambda d: d["checks"]["data_exposure"].update(enabled=False))
    world.script["coder"] = [GOOD]
    out = world.run()
    assert out.status == "unchecked" and "data_exposure" in out.message


def test_checks_are_fixed_before_any_agent_starts(world):
    world.script["coder"] = [GOOD]
    world.run("Fix the password reset code")
    names = [e["event"] for e in world.events]
    fixed = next(e for e in world.events if e["event"] == "checks_fixed")
    assert names.index("checks_fixed") < names.index("agent_start")
    assert fixed["risk"] == "high" and {"sonarqube", "independent_review"} <= set(fixed["checks"])


def test_risk_decides_the_list():
    flows = Config().workflows
    assert fixed_checks(flows["coding"], "Rename a button")[0] == "low"
    assert fixed_checks(flows["coding"], "Change the payment page")[0] == "high"
    assert fixed_checks(flows["financial-analysis"], "anything")[0] == "high"


def test_high_risk_cannot_have_fewer_checks(world):
    world.edit("workflows/general.yaml", lambda d: d.update(verify={"low": ["source_check"], "high": ["data_exposure"]}))
    with pytest.raises(ConfigError, match="leaves out source_check"):
        Config(world.root)


# ---- 2. parallel work only when the parts are separate

def test_step_by_step_work_goes_to_one_agent():
    plan = keep_together([task("a"), task("b", depends_on=["a"]), task("c", depends_on=["b"]), task("t", "test_writer", depends_on=["c"])])
    assert [(s["id"], s["depends_on"]) for s in plan] == [("a", []), ("t", ["a"])]
    assert "1. do a\n2. do b\n3. do c" in plan[0]["task"]


def test_separate_work_stays_parallel():
    plan = [task("a", touches=["src/a.py"]), task("b", touches=["src/b.py"]), task("sum", "analyst", depends_on=["a", "b"])]
    assert [s["depends_on"] for s in keep_together(plan)] == [[], [], ["a", "b"]]


def test_two_agents_do_not_change_the_same_file():
    assert len(keep_together([task("a", touches=["src"]), task("b", touches=["./src/b.py"])])) == 1
    plan = keep_together([task("a", touches=["x.py"]), task("t", "test_writer", touches=["x.py"])])
    assert plan[1]["depends_on"] == ["a"]


def test_one_agent_does_the_steps(world):
    world.only_checks("data_exposure")
    world.plan = [task("a"), task("b", depends_on=["a"])]
    world.script["coder"] = [GOOD]
    world.run()
    assert len(world.texts("coder")) == 1 and "2. do b" in world.texts("coder")[0]


# ---- 3 and 4. every output is compared with its records before the merge

@pytest.mark.parametrize("wrong, item", [
    ("Order A-1 is 1,520", "1,520"), ("Order A-1 is for Mekong Foods", "Mekong Foods"), ("Order A-1 is from 4 November 2026", "2026-11-04"),
    ("Order A-7 is for Lotus Trading", "A-7")])
def test_a_wrong_detail_never_reaches_the_integrator(world, records, wrong, item):
    world.plan = [task("one", "researcher"), task("two", "researcher")]
    good, bad = read(), read(text=wrong)
    world.script["researcher"] = lambda job: (bad if job.id.endswith("-one") else good)(job)
    world.script["integrator"] = [lambda job: {"claims": [{"text": "Order A-1 is for Lotus Trading", "source": re.search(r"tool:[\w-]+#A-1", job.text).group(0)}]}]
    out = ask(world)
    assert out.status == "verified" and out.attempts == 2, out.message
    assert item in out.history[0] and "Before the merge" in out.history[0]
    again = next(t for t in world.texts("researcher") if "did not pass the comparison" in t)
    assert item in again
    assert wrong not in world.texts("integrator")[0]


def test_a_correct_answer_in_other_words_passes(world, records):
    world.script["researcher"] = [read(text="Order A-1 for Lotus Trading was 1.25k on 3 November 2026")]
    out = ask(world)
    assert out.status == "verified" and out.attempts == 1, out.findings


def test_the_claim_carries_the_record_id(world, records):
    world.script["researcher"] = [read()]
    out = ask(world)
    assert out.answer["claims"][0]["source"].endswith("#A-1")


def test_a_claim_about_a_list_names_its_record(world, records):
    """The number is in the answer, but it belongs to the other record."""
    world.script["researcher"] = [read(None, "Order A-1 is 480.50", suffix="#A-1"), read(None, "Order A-1 is 1,250", suffix="#A-1")]
    out = ask(world)
    assert out.status == "verified" and out.attempts == 2 and "480.50" in out.history[0]
    world.jobs.clear()
    world.script["researcher"] = [read(None, "Order A-1 is 1,250"), read(None, "There are 2 orders", suffix="#all")]
    out = ask(world)
    assert out.status == "verified" and "does not say which one" in out.history[0]


def test_a_number_in_the_summary_needs_a_claim(world, records):
    world.script["researcher"] = [read(summary="Order A-1 is 1,250 and 340 more are waiting")]
    out = ask(world)
    assert out.status == "failed" and "340" in out.findings[0].problem


def test_a_calculated_figure_needs_a_second_source(world, records):
    figure = {"metric": "average", "period": "2026-11", "value": 865.25, "unit": "USD"}

    def analyst(job):
        source = re.search(r"\[source: (.+?)\]", call(job, "records_list_records")[2]).group(1)
        return {"summary": "The average was 865.25", "figures": [{**figure, "source": source}]}
    world.script["researcher"] = [analyst]
    out = ask(world)
    assert out.status == "unchecked" and any("no trusted server recalculated it" in s for s in out.skipped)


def test_a_past_run_is_not_a_source(world):
    world.only_checks("source_check")
    folder = world.root / "vault/Common/Playbook"
    folder.mkdir()
    (folder / "old.md").write_text("---\nuser: local\n---\nThe limit is 40.\n", encoding="utf-8")
    playbook.approve(Config(world.root), "common", "old", "kim")
    world.plan = [task("look", "researcher")]
    world.script["researcher"] = [{"claims": [{"text": "The limit is 40", "source": "note:common:Playbook/old.md"}]}]
    out = ask(world, "What is the limit?")
    assert out.status == "failed" and "not evidence" in out.findings[0].problem


def test_statuses():
    status = lambda text, error=False: evidence.read(text, error)["status"]  # noqa: E731
    assert [status("[]"), status("{}"), status("PERMISSION_DENIED: x", True), status("timeout", True), status('{"a": 1}')] == [
        "not_available", "not_available", "not_available", "error", "found"]


@pytest.mark.parametrize("claim, source, missing", [
    ("The total is 1.250,50", "1250.5", []), ("About 12.3 million", "12,345,678", []), ("A loss of 20", "-20", []), ("It fell 3%", "3.4", []),
    ("On 03/11/2026", "2026-11-03", []), ("In November 2026", "2026-11-03", []), ("Revenue was 8,601", "8600", ["8,601"]), ("Order PO-9", "PO-90", ["PO-9"]),
    ("Paid on 2026-02-30", "x", ["2026"])])
def test_comparing_text(claim, source, missing):
    found = evidence.not_in(claim, source)
    assert (found == missing) if not missing else set(missing) <= {f[:len(missing[0])] for f in found}


# ---- 5. independent verification

def test_the_same_ai_cannot_judge_a_high_risk_result(world, records):
    world.edit("workflows/general.yaml", lambda d: d.update(verify=["source_check", "independent_review"]))
    world.edit("agents.yaml", lambda d: d["roles"]["reviewer"].pop("model"))
    world.script["researcher"] = [read()]
    out = ask(world)
    assert out.status == "unchecked" and "independent_review" in out.message
    world.edit("agents.yaml", lambda d: d["roles"]["reviewer"].update(model="another"))
    assert ask(world).status == "verified"


def test_the_reviewer_is_compared_with_the_ai_whose_part_is_used(world, records):
    """The other agent's part was left out, so it does not count as the writer."""
    world.edit("workflows/general.yaml", lambda d: d.update(verify=["source_check", "independent_review"]))
    world.edit("agents.yaml", lambda d: (d["roles"]["researcher"].update(model="second"), d["roles"]["analyst"].update(model="third")))
    world.edit("workflows/general.yaml", lambda d: d["agents"].append("analyst"))
    world.plan = [task("look", "researcher"), task("more", "analyst", optional=True, depends_on=["look"])]
    world.script["researcher"] = [read()]
    world.script["analyst"] = [{"status": "error", "summary": "no"}]
    assert ask(world).status == "unchecked"             # the Reviewer is `second` too


def test_the_reviewer_comes_after_the_code_and_sees_the_records(world, records):
    world.script["researcher"] = [read(summary="It is 999"), read()]
    ask(world)
    assert len(world.texts("reviewer")) <= 1
    world.jobs.clear()
    world.script["researcher"] = [read()]
    ask(world)
    assert '"total": 1250.0' in world.texts("reviewer")[0]


# ---- 6. retries

@pytest.mark.parametrize("id, reason", [("A-9", "not available"), ("broken", "gave an error")])
def test_missing_evidence_stops_at_once(world, records, id, reason):
    world.script["researcher"] = [read(id, "Order A-9 is shipped")]
    out = ask(world)
    assert out.status == "no_evidence" and reason in out.message and len(world.texts("researcher")) == 1


def test_an_agent_can_say_there_is_no_evidence(world, records):
    world.script["researcher"] = [{"status": "no_evidence", "blocked_by": "the delivery date"}]
    out = ask(world)
    assert out.status == "no_evidence" and "the delivery date" in out.message and out.attempts <= 1


def test_the_tries_are_one_limit_for_both_checks(world, records):
    """One correction before the merge and one in verification use up a limit of three tries."""
    world.edit("workflows/general.yaml", lambda d: d.update(max_attempts=3))
    world.plan = [task("one", "researcher"), task("two", "researcher")]
    turns = iter([read(text="Order A-1 is 1,520"), read(), read()])
    world.script["researcher"] = lambda job: next(turns)(job)
    count = iter(range(100, 200))
    world.script["integrator"] = lambda job: {"summary": f"There are {next(count)} orders"}
    out = ask(world)
    assert out.status == "failed" and out.attempts == 3 and "3 tries" in out.message
    assert len(world.texts("integrator")) == 2          # combine, then one correction


# ---- 7. before a write

WRITE = {"server": "records", "tool": "set_status", "arguments": {"id": "{record_id}", "status": "shipped", "expected_version": "{version}"},
         "recheck": {"server": "records", "tool": "get_record"}}


def edit_record(file, **changes):
    data = json.loads(file.read_text())
    data["A-1"] |= changes
    file.write_text(json.dumps(data))


def shipping(world, records, change, **recheck):
    action = {**WRITE, "recheck": {**WRITE["recheck"], **recheck}}
    world.edit("workflows/general.yaml", lambda d: d.update(after_verified=[action]))
    world.script["researcher"] = [read(then=lambda: edit_record(records, **change) if change else None)]
    out = ask(world)
    assert out.status == "verified", out.message
    return out, json.loads(records.read_text())["A-1"]["status"]


def test_a_write_after_the_recheck(world, records):
    out, status = shipping(world, records, {})
    assert status == "shipped" and out.actions and not out.not_done


@pytest.mark.parametrize("change, reason", [({"version": 4}, "version 3, now 4"), ({"hidden": True}, "not available now")])
def test_no_write_when_the_record_changed(world, records, change, reason):
    out, status = shipping(world, records, change)
    assert status == "packed" and reason in out.not_done[0] and "Nothing was changed" in out.not_done[0]


def test_busy_records_can_compare_chosen_fields(world, records):
    """Someone looked at the record, which is a new version, but the fields that matter are the same."""
    out, status = shipping(world, records, {"seen": 2, "version": 3}, fields=["status", "total"])
    assert status == "shipped"
    edit_record(records, status="packed")
    out, status = shipping(world, records, {"total": 9.0}, fields=["status", "total"])
    assert status == "packed" and "total of record A-1 changed" in out.not_done[0]


def test_a_version_from_an_agent_is_never_used(world, records):
    world.edit("workflows/general.yaml", lambda d: d.update(after_verified=[{k: v for k, v in WRITE.items() if k != "recheck"}]))
    world.script["researcher"] = [read(summary="Order A-1, version 3")]
    out = ask(world)
    assert json.loads(records.read_text())["A-1"]["status"] == "packed" and "can only come from one record" in out.not_done[0]


def test_nothing_is_sent_for_an_unverified_result(world, records):
    world.edit("workflows/general.yaml", lambda d: d.update(after_verified=[WRITE], verify=["source_check", "not-there"]))
    world.script["researcher"] = [read()]
    out = ask(world)
    assert out.status == "unchecked" and "not verified" in out.not_done[0] and json.loads(records.read_text())["A-1"]["status"] == "packed"


# ---- 8. the playbook

def test_playbook_review(world):
    world.script["coder"] = [write("a.py", "a = 1\n", summary="Added the zebra filter")]
    world.run("Fix the zebra bug in the .NET code")
    config = Config(world.root)
    (_, path, state), = playbook.notes(config, "dotnet")
    assert state == "pending"

    count = iter(range(9))

    def visible():
        return [n for n in brains.load(config, "dotnet", "local", world.root / f"frozen-{next(count)}").notes if n.playbook]
    assert not visible()
    playbook.approve(config, "dotnet", path.stem, "kim", owner="team", days=30)
    head = brains.split_note(path.read_text(encoding="utf-8"))[0]
    assert head["owner"] == "team" and head["approved_by"] == "kim" and head["expires"] == (dt.date.today() + dt.timedelta(days=30)).isoformat()
    assert "sources" in head and visible()

    world.run("Fix another zebra bug in the .NET code")
    _, used = playbook.withdraw(config, "dotnet", path.stem, "kim")
    assert used == [world.out.run_id] and not visible()


@pytest.mark.parametrize("edit, state", [(lambda t: t + "\nA new line.\n", "changed"), (lambda t: re.sub(r"expires: .*", "expires: '2020-01-01'", t), "expired"),
                                         (lambda t: re.sub(r"owner: .*", "owner: null", t), "expired")])
def test_a_note_that_changed_or_expired_is_not_used(world, edit, state):
    config = Config(world.root)
    path = playbook.save(config, "dotnet", {"task": "coding", "outcome": "verified", "user": "local", "attempts": 1, "run": "r1", "prompt": "p",
                                            "folder": "f", "failed_first": [], "summary": "s", "open": [], "sources": []})
    playbook.approve(config, "dotnet", "r1", "kim")
    assert playbook.state(path.read_text(encoding="utf-8")) == "approved"
    path.write_text(edit(path.read_text(encoding="utf-8")), encoding="utf-8")
    assert playbook.state(path.read_text(encoding="utf-8")) == state
    assert not [n for n in brains.load(config, "dotnet", "local", world.root / "frozen").notes if n.playbook]


def test_only_named_people_approve(world):
    world.edit("brains/dotnet.yaml", lambda d: d["playbook"].update(approved_by=["lead"]))
    with pytest.raises(ConfigError, match="may not approve"):
        config = Config(world.root)
        playbook.save(config, "dotnet", {"task": "coding", "outcome": "verified", "user": "local", "attempts": 1, "run": "r1", "prompt": "p",
                                         "folder": "f", "failed_first": [], "summary": "s", "open": [], "sources": []})
        playbook.approve(config, "dotnet", "r1", "kim")
