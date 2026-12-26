# pstack skills export

34 skills copied from https://github.com/poteto/plugins/tree/main/pstack/skills, commit `74dd2291e8e37b12fd6dc49b2acbd655c6bdaf12`, exported 2026-12-23. All files match the original except for the edits to `poteto-mode` and `reflect` listed under Changes. This index is an addition and is not part of the original.

## Changes

- `skills/poteto-mode/SKILL.md`, line 70 (Autonomy). Was: "**Just do it.** Use any MCP tool. Reversible work and external actions (team chat, ticket updates, kicking off evals) proceed without asking." Now: "Use only the MCP tools the policy layer allows." Changed 2026-12-23 for this template.
- `skills/reflect/references/`: `judgment-reviewer.md`, `tooling-reviewer.md`, `divergent-reviewer.md` and `synthesizer.md`. Was: "Use any MCP tool available in your environment". Now: "Use only the MCP tools the policy layer allows". Changed 2026-12-23 for this template.
- `skills/reflect/SKILL.md` (steps 5 and 6) and `skills/reflect/references/synthesizer.md` (Backlog section). Was: backlog items are filed automatically in the team's tracker. Now: no tickets are created; backlog items are listed in the summary. Changed 2026-12-23 for this template.

License: MIT, Copyright (c) 2026 Lauren Tan. Keep `LICENSE` with any copy.

## Workflow skills (14)

"Any agent" means the text names no particular product. "Several agents" means the agent must be able to start other agents, ideally on different models. "Cursor" means the text names Cursor tools, paths or settings and needs adapting elsewhere. These labels come from reading the files; nothing was run.

| Skill | What it does | Works with | Depends on |
|---|---|---|---|
| [poteto-mode](skills/poteto-mode/SKILL.md) | Main entry point. Matches a task to one of its playbooks (bug fix, feature, refactoring, perf, and so on) and calls the other skills. | Cursor | Needs nearly every other skill here, plus external ones (see below). |
| [figure-it-out](skills/figure-it-out/SKILL.md) | Designs a custom, auditable plan of phases when no playbook fits. | Several agents | Needs poteto-mode, architect, arena, show-me-your-work. |
| [how](skills/how/SKILL.md) | Explains how a part of a codebase works; can also critique its architecture. | Cursor | Stands alone. |
| [why](skills/why/SKILL.md) | Finds why code was built that way from git, tickets, docs, chat, monitoring, errors and analytics, with citations. | Cursor | Uses git, gh and whichever MCP servers are connected. |
| [architect](skills/architect/SKILL.md) | Designs types, signatures and modules before code is written. | Several agents | Needs arena, how; sometimes why, interrogate. |
| [arena](skills/arena/SKILL.md) | Runs several attempts at one task, picks the best and merges in the good parts of the others. | Several agents | Needs three principles. |
| [interrogate](skills/interrogate/SKILL.md) | Has several models review a change adversarially, then filters the findings. | Cursor | Stands alone. |
| [tdd](skills/tdd/SKILL.md) | Writes a failing test before fixing a bug, when a cheap test is possible. | Any agent | Stands alone. |
| [typescript-best-practices](skills/typescript-best-practices/SKILL.md) | TypeScript typing rules with examples. | Any agent | Uses the type-system-discipline and boundary-discipline principles. |
| [unslop](skills/unslop/SKILL.md) | Removes AI-sounding patterns from writing. | Any agent | Stands alone. |
| [show-me-your-work](skills/show-me-your-work/SKILL.md) | Keeps a TSV log of decisions with evidence, and includes a shell script to add rows. | Several agents | Final checks need the session transcript and a second model. |
| [reflect](skills/reflect/SKILL.md) | Reviews a finished session and proposes edits to skills. | Cursor | Reads Cursor transcripts; uses create-skill. |
| [automate-me](skills/automate-me/SKILL.md) | Drafts a personal working-style skill from past sessions. | Cursor | Reads Cursor transcripts; uses create-skill, unslop, poteto-mode. |
| [setup-pstack](skills/setup-pstack/SKILL.md) | Sets which model each role uses. | Cursor | Only writes a Cursor rule file. |

## Principles (20)

Short rules with no tie to a particular product. A few link to each other, so keep the folders side by side.

| Skill | Rule |
|---|---|
| [principle-boundary-discipline](skills/principle-boundary-discipline/SKILL.md) | Validate at system edges; trust types inside. |
| [principle-build-the-lever](skills/principle-build-the-lever/SKILL.md) | Build a script or tool that does or proves the work. |
| [principle-encode-lessons-in-structure](skills/principle-encode-lessons-in-structure/SKILL.md) | Turn repeated instructions into lints, checks or scripts. |
| [principle-exhaust-the-design-space](skills/principle-exhaust-the-design-space/SKILL.md) | Compare 2-3 prototypes when there is no precedent. |
| [principle-experience-first](skills/principle-experience-first/SKILL.md) | Put user experience ahead of implementation convenience. |
| [principle-fix-root-causes](skills/principle-fix-root-causes/SKILL.md) | Reproduce, then fix the cause and not the symptom. |
| [principle-foundational-thinking](skills/principle-foundational-thinking/SKILL.md) | Get data structures right before logic. |
| [principle-guard-the-context-window](skills/principle-guard-the-context-window/SKILL.md) | Keep bulky output out of the main context. |
| [principle-laziness-protocol](skills/principle-laziness-protocol/SKILL.md) | Prefer deletion and the smallest change. |
| [principle-make-operations-idempotent](skills/principle-make-operations-idempotent/SKILL.md) | Reruns and crashes should reach the same end state. |
| [principle-migrate-callers-then-delete-legacy-apis](skills/principle-migrate-callers-then-delete-legacy-apis/SKILL.md) | Move callers and delete the old internal API together. |
| [principle-minimize-reader-load](skills/principle-minimize-reader-load/SKILL.md) | Cut layers and hidden state a reader must track. |
| [principle-never-block-on-the-human](skills/principle-never-block-on-the-human/SKILL.md) | Proceed on reversible work; confirm irreversible work. |
| [principle-outcome-oriented-execution](skills/principle-outcome-oriented-execution/SKILL.md) | In planned rewrites, aim for the end state, not temporary compatibility. |
| [principle-prove-it-works](skills/principle-prove-it-works/SKILL.md) | Check the real result, not a proxy or self-report. |
| [principle-redesign-from-first-principles](skills/principle-redesign-from-first-principles/SKILL.md) | Design as if the new requirement was always there. |
| [principle-separate-before-serializing-shared-state](skills/principle-separate-before-serializing-shared-state/SKILL.md) | Remove shared writes first; lock only if necessary. |
| [principle-sequence-verifiable-units](skills/principle-sequence-verifiable-units/SKILL.md) | Work in small units, checking each before the next. |
| [principle-subtract-before-you-add](skills/principle-subtract-before-you-add/SKILL.md) | Remove dead weight before building. |
| [principle-type-system-discipline](skills/principle-type-system-discipline/SKILL.md) | Make invalid states impossible to express in types. |

## Before using these outside Cursor

- **Not included in the source folder:** `create-skill` and `babysit` (Cursor built-ins), `deslop`, `control-cli` and `control-ui` (from the `cursor-team-kit` plugin), and `databricks-use-dbt-models` (mentioned once in `why`). The `poteto-agent` agent file is in `pstack/agents`, outside the skills folder, and is not in this export.
- **Model names** such as `composer-2.5-fast` are written in as defaults and need replacing.
- **Permissions:** `poteto-mode` and `reflect` now limit the agent to MCP tools your policy layer allows (see Changes). That is an instruction to the agent, so the policy layer still has to enforce it.
- **Loading:** 29 of the 34 set `disable-model-invocation: true`, so where that setting is supported they load only when called by name. The exceptions are how, why, unslop, typescript-best-practices and setup-pstack.
