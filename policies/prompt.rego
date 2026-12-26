# Layer 1: may this user ask for this work, and use this brain?
package gateway.prompt

default decision := {"allow": false, "reason": "not_listed"}

decision := {"allow": false, "reason": "identity_not_verified"} if {
	not input.user.verified
} else := {"allow": false, "reason": "blocked_content"} if {
	input.kind == "run"
	some term in data.blocked_terms
	contains(lower(input.prompt), lower(term))
} else := {"allow": false, "reason": "user_lacks_permission", "missing": input.requires} if {
	input.requires != null
	not input.requires in input.user.permissions
} else := {"allow": true, "reason": "ok"} if {
	input.kind in {"run", "brain"}
}
