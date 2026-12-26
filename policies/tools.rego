# Layer 2: may this agent, for this user, call this tool now?
package gateway.tools

default decision := {"allow": false, "reason": "not_listed"}

decision := {"allow": false, "reason": "identity_not_verified"} if {
	not input.user.verified
} else := {"allow": false, "reason": "tool_not_in_role"} if {
	not input.tool in input.role_tools
} else := {"allow": false, "reason": "user_lacks_permission", "missing": input.requires} if {
	input.requires != null
	not input.requires in input.user.permissions
} else := {"allow": false, "reason": "write_before_verification"} if {
	input.writes
	not input.run.verified
} else := {"allow": true, "reason": "ok"} if {
	input.tool in input.role_tools
}
