# Runtime notes for poteto-mode

You are one agent in a larger workflow. poteto-mode was written for Cursor. Follow it, with these changes. Where the two differ, these notes win.

- **Subagents.** Do not start your own. When a step calls for a subagent, a `Task` call, `poteto-agent`, or another model, either do the step yourself or return it in `subtasks_wanted` with its scope and success criteria. If the step needs someone other than the author (review, competing designs), always return it.
- **Model names.** Ignore them. The workflow chooses the agent for each role.
- **Skills.** Open a named pstack skill from your skills folder. If it is not there, write `skip: <skill> not available` in your step list and continue.
- **Not available here:** `babysit`, `deslop`, `control-cli`, `control-ui`, `create-skill`, `/loop`. Skip them the same way. For `deslop`, remove needless comments and code from your diff yourself.
- **Todo list.** Use your own todo tool, or keep the list in your result.
- **Questions.** Do not ask the user directly. Return `blocked` with the question.
- **Pull requests, pushes and other writes.** Do not do them. Return the diff. The workflow opens the pull request after verification passes.
- **Worktrees.** You already have your own sandbox copy.
- **No shell?** Some agents get file tools only. Then do not claim that you ran anything. Say what should be run. The workflow runs the checks and sends you the findings.
- **Tools and data.** Use only the tools you were given. If one is refused, return `blocked`.
- **Final answer.** Return the result format in your job. Put the reply poteto-mode asks for in its `summary` field.
