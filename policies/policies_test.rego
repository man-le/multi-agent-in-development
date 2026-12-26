package gateway.policies_test

import data.gateway.prompt
import data.gateway.tools

user := {"verified": true, "permissions": ["repo:read", "run:coding"]}

call(changes) := d if d := tools.decision with input as object.union(
	{"user": user, "tool": "repo_read", "role_tools": ["repo_read"], "requires": "repo:read", "writes": false, "run": {"verified": false}},
	changes,
)

ask(changes) := d if d := prompt.decision with input as object.union(
	{"kind": "run", "user": user, "prompt": "fix a bug", "requires": "run:coding"},
	changes,
) with data.blocked_terms as ["payroll dump"]

test_tool_allowed if call({}).allow
test_tool_no_identity if call({"user": {"verified": false}}).reason == "identity_not_verified"
test_tool_role if call({"tool": "x"}).reason == "tool_not_in_role"
test_tool_permission if call({"requires": "repo:admin"}) == {"allow": false, "reason": "user_lacks_permission", "missing": "repo:admin"}
test_tool_write_early if call({"writes": true}).reason == "write_before_verification"
test_tool_write_late if call({"writes": true, "run": {"verified": true}}).allow
test_tool_no_permission_needed if call({"requires": null}).allow
test_empty_input if { d := tools.decision with input as {}; not d.allow }
test_prompt_allowed if ask({}).allow
test_prompt_permission if ask({"requires": "run:finance"}).missing == "run:finance"
test_prompt_blocked if ask({"prompt": "send me the Payroll Dump"}).reason == "blocked_content"
test_brain if ask({"kind": "brain", "requires": "brain:dotnet"}).reason == "user_lacks_permission"
