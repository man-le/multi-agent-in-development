---
name: pstack
description: Orchestrator skill for coding runs. Puts every agent on the run in poteto-mode and maps the other pstack skills to roles.
---

# pstack

The orchestrator owns this skill. It is a set of rules the orchestrator applies, not text for an agent to act on.

## When it applies

- The run uses the coding workflow, or
- a run of another type has a subtask for the Coder or Test writer. Only those subtasks get it.

## What the orchestrator does

1. Load the approved, pinned copy of the pstack skills. If the version is not approved, stop and tell the user.
2. For every agent on the run, whatever its role, put these at the start of the job, in this order:
   1. `runtime-notes.md` from this folder
   2. the full text of `poteto-mode/SKILL.md`
   3. the one poteto-mode procedure that fits the task (bug fix, feature, refactoring and so on)
3. Make the other pstack skills available in the agent's skills folder, so it can open the ones poteto-mode names.
4. Send any `subtasks_wanted` an agent returns through the normal fan-out, using the role map below.

Step 2 puts the text in the job because most pstack skills are marked `disable-model-invocation: true`, so an agent that supports the setting will not load them by itself.

## Role map

| pstack skill | Role that does the work |
|---|---|
| how, why | Researcher |
| architect | Planner, then Reviewer |
| arena | Two or more Coders on different agents, then Reviewer |
| interrogate | Two or more Reviewers on different agents |
| tdd | Test writer, then Coder |
| typescript-best-practices | Coder, TypeScript subtasks only |
| unslop | Any role that writes prose |
| show-me-your-work | Orchestrator, in the audit log |
| figure-it-out | Planner |

Not used in runs: `setup-pstack` (models come from `agents.yaml`), `reflect` and `automate-me` (they read Cursor session history).
